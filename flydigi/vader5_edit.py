# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Stage a set of Vader 5 Pro GPA6 edits on an independent, validated copy."""
import json

from . import gpa6_backup, gpa6_config, gpa6_profile, vader5_backup

_MAPPING = {"add_layer", "macros", "bindings", "timing", "curves", "zones", "gyro", "tilt_stick", "stick_mouse"}
_CURVE = {"start", "end", "points"}


def load_changes(path):
    with open(path, "rb") as stream:
        raw = stream.read(gpa6_backup.MAX_PACKAGE_SIZE + 1)
    if len(raw) > gpa6_backup.MAX_PACKAGE_SIZE:
        raise ValueError("Vader 5 Pro edit file is too large")
    try:
        return json.loads(raw, object_pairs_hook=gpa6_backup._unique_object)
    except RecursionError as exc:
        raise ValueError("Vader 5 Pro edit file is too deeply nested") from exc


def _fields(name, obj, allowed, required=(), *, nullable=()):
    if not isinstance(obj, dict) or not obj:
        raise ValueError(f"{name} requires a nonempty object")
    for key, value in obj.items():
        if key not in allowed:
            raise ValueError(f"unknown {name} field {key!r}")
        if value is None and key not in nullable:
            raise ValueError(f"{name} field {key!r} cannot be null")
    for key in required:
        if key not in obj:
            raise ValueError(f"missing {name} field {key!r}")


def _records(changes, name, keys, options):
    """Reject duplicate destinations instead of silently overwriting earlier edits."""
    if name not in changes:
        return
    records = changes[name]
    if not isinstance(records, list) or not records:
        raise ValueError(f"{name} requires a nonempty list")
    seen = set()
    for item in records:
        _fields(name, item, set(keys) | options, set(keys) - {"layer"},
                nullable=("activators", "suspend_native_output"))
        dest = tuple(item.get(key, 0) for key in keys)
        if dest in seen:
            raise ValueError(f"duplicate {name} edit for {dest}")
        seen.add(dest)
        yield item


def _color(color):
    _fields("color", color, {"r", "g", "b"}, ("r", "g", "b"))


def _lighting(before, base):
    _fields("lighting", base, {"mode", "config"}, ("mode",), nullable=("config",))
    mode, config = base["mode"], base.get("config")
    if type(mode) is not int or mode not in range(6):
        raise ValueError("lighting mode must be 0..5")
    if mode == 0:
        if config is not None:
            raise ValueError("lighting mode 0 takes no configuration")
    else:
        keys = {"brightness", "color"} if mode == 1 else {"brightness", "speed"}
        if mode in (2, 3):
            keys.add("colors")
        _fields("lighting config", config, keys, keys)
        if mode == 1:
            _color(config["color"])
        if mode in (2, 3):
            if not isinstance(config["colors"], list):
                raise ValueError("lighting colors must be a list")
            for color in config["colors"]:
                _color(color)
    # The Vader editor does not offer a vibration-sync switch. Retain the
    # original bit, and even an omitted trailing byte on an unchanged base.
    original = gpa6_config.lighting_config(before)
    candidate = gpa6_config.encode_lighting({"base": base, "vibration": original["vibration"]})
    return before if {"mode": mode, "config": config} == original["base"] else candidate


def _mapping(profile, changes, zones, curves):
    if "add_layer" in changes:
        if changes["add_layer"] == 0:
            raise ValueError("choose a Shift layer in 1..3")
        profile.ensure_layer(changes["add_layer"])
    if "timing" in changes:
        _fields("timing", changes["timing"], {"long_ms", "double_ms"})
        if "long_ms" in changes["timing"]:
            raise ValueError(f"Vader firmware 7.2.2.8 fixes long press at {gpa6_profile.FIXED_LONG_PRESS_MS} ms. "
                             "Omit long_ms to preserve the stored value.")
        profile.blob[:] = gpa6_profile.timing(profile.blob, **changes["timing"])
    for item in _records(changes, "macros", ("layer", "macro_id"),
                         {"steps", "macro_type", "interval", "name", "delete"}):
        if "delete" in item:
            if item["delete"] is not True or item.keys() - {"macro_id", "layer", "delete"}:
                raise ValueError("macro deletion requires delete=true and no other edits")
            profile.clear_macro(item["macro_id"], layer=item.get("layer", 0))
        else:
            if not item.keys() - {"macro_id", "layer"}:
                raise ValueError("specify at least one macro field")
            profile.set_macro(**item, press_limits=True)
    for item in _records(changes, "bindings", ("layer", "source"), {"activators"}):
        if "activators" not in item:
            raise ValueError("binding requires activators or null to restore the default")
        layer, source = item.get("layer", 0), item["source"]
        previous = profile.activators(source, layer=layer)
        profile.set_activators(**item)
        warning = gpa6_profile.button_edit_error(profile.activators(source, layer=layer),
                                                 previous=previous, layer=layer)
        if warning:
            raise ValueError(f"Layer {layer} {source.upper()}. {warning}")
    for item in curves:
        profile.set_response_curve(**item)
    for item in zones:
        args = dict(item)
        control = args.pop("control")
        if "suspend_native_output" in args:
            profile.set_zone_suspend(control, args["side"], args.pop("suspend_native_output"),
                                     layer=args.get("layer", 0))
            if not args.keys() & {"zones", "angle_mode"}:
                continue
        if control == "trigger" and "zones" in args and "angle_mode" not in args:
            profile.set_trigger_zones(**args)
        elif control == "stick" and args.keys() & {"zones", "angle_mode"}:
            profile.set_stick_zones(**args)
        else:
            raise ValueError("specify trigger or stick zones, or an angle_mode for stick zones")
    # Remove tilt first when moving from tilt to gyro in a single edit.
    if "tilt_stick" in changes and changes["tilt_stick"] is None:
        profile.set_motion_mapping("tilt_stick", None)
    if "gyro" in changes:
        _fields("gyro", changes["gyro"], {"target", "enable_type", "keys", "invert_x", "invert_y",
                                          "mouse_window_radius", "curve"})
        args = dict(changes["gyro"])
        curve = args.pop("curve", None)
        profile.set_motion(**args)
        if curve is not None:
            _fields("gyro curve", curve, _CURVE)
            profile.set_motion_curve(**curve)
    if changes.get("tilt_stick") is not None:
        profile.set_motion_mapping("tilt_stick", changes["tilt_stick"])
    if "stick_mouse" in changes:
        profile.set_motion_mapping("stick_mouse", changes["stick_mouse"])


def adjust_strength(config, baseline, target, level):
    """Scale from the confirmed curves, independent of the path taken by the slider."""
    original = baseline.vibration(target)
    result = config.copy()
    if target == "grips":
        for side in original["sides"]:
            result.mapping.reset_vibration_curve("grip", side, baseline.mapping)
        # Moving the paired slider enables both grips, even on a return to
        # the starting level. Keep their distinct curves at that level.
        if level == original["level"]:
            result.set_vibration(target, enabled=True)
        else:
            result.set_vibration(target, level=level)
    else:
        result.mapping.reset_vibration_curve("trigger", target, baseline.mapping)
        curve = original["curve"]
        # An all-zero curve displays as 1. Explicitly choosing 1 repairs it.
        if level != original["level"] or not any(y for _, y in (curve["start"], *curve["points"], curve["end"])):
            result.set_vibration(target, level=level)
    keep_original_layout(result, baseline)
    vader5_backup.check_compatible(config, result)
    return result


def keep_original_layout(result, baseline):
    """Undo a migration when the entire mapping has returned to its original contents."""
    result.mapping.restore_draft_layout(baseline.mapping, vader=True)


def edited(config, changes):
    """Prepare every domain before any device I/O. See docs/reference/vader5-cli.md."""
    _fields("edit", changes, _MAPPING | {"settings", "lighting", "vibration"},
            nullable=("tilt_stick", "stick_mouse"))
    result = config.copy()
    if "settings" in changes:
        _fields("settings", changes["settings"], gpa6_config.GLOBAL_FIELDS)
        for key, value in changes["settings"].items():
            result.set_setting(key, value)
    if "lighting" in changes:
        result.lighting = _lighting(result.lighting, changes["lighting"])
    if changes.keys() & _MAPPING:
        try:
            zones = list(_records(changes, "zones", ("layer", "control", "side"),
                                  {"zones", "angle_mode", "suspend_native_output"}))
            # Repair only conflicting sections before migration. The upgrade
            # still requires an identity curve on each side with retained zones.
            conflicts = gpa6_profile.zone_migration_conflicts(result.mapping)
            sections = {(control, side, layer) for control, side, layer, _ in conflicts}
            for item in zones:
                control, side, layer = item["control"], item["side"], item.get("layer", 0)
                if item.get("zones") == [] and (control, side, layer) in sections:
                    clear = result.mapping.set_trigger_zones if control == "trigger" else result.mapping.set_stick_zones
                    clear(side, [], layer=layer)
            resets = {side for _, side, _, reason in conflicts if reason == "curve"}
            curves = []
            for item in _records(changes, "curves", ("control", "side"), _CURVE):
                if not item.keys() & _CURVE:
                    raise ValueError("response curve requires start, end or points")
                if item["control"] == "trigger" and item["side"] in resets:
                    result.mapping.set_response_curve(**item)
                else:
                    curves.append(item)
            result.upgrade_mapping()
            _mapping(result.mapping, changes, zones, curves)
            if zones or "curves" in changes:
                warnings = gpa6_profile.zone_playback_warnings(result.mapping, previous=config.mapping, vader=True)
                if warnings:
                    raise ValueError(warnings[0])
        except TypeError as exc:
            raise ValueError(f"invalid mapping field type ({exc})") from exc
    if "vibration" in changes:
        _fields("vibration", changes["vibration"], {"grips", "left", "right"})
        for target, params in changes["vibration"].items():
            _fields(target, params, {"enabled", "level"})
            result.set_vibration(target, **params)
    keep_original_layout(result, config)
    vader5_backup.check_compatible(config, result)
    return result
