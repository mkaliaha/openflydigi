# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Validate and stage one GPA6 edit document before any controller mutation."""
from __future__ import annotations

from typing import Any, Callable, Collection, Iterator, Protocol

from ..codecs.gpa6 import blocks, edits, migration, profiles, rules, wire
from ..codecs.gpa6.feedback import HapticConfig
from ..codecs.gpa6.profile import MappingConfig
from ..domain.settings import validate_global

_MAPPING = {"add_layer", "macros", "bindings", "timing", "curves", "zones", "gyro", "tilt_stick", "stick_mouse"}
_CURVE = {"start", "end", "points"}


def _fields(name: str, obj: object, allowed: Collection[str], required: Collection[str] = (),
            *, nullable: Collection[str] = ()) -> dict[str, Any]:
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
    return obj


def _records(changes: dict[str, Any], name: str, keys: tuple[str, ...],
             options: set[str]) -> Iterator[dict[str, Any]]:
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


def _color(color: object) -> None:
    _fields("color", color, {"r", "g", "b"}, ("r", "g", "b"))


def _lighting(before: bytes, base: dict[str, Any]) -> bytes:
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
        config = _fields("lighting config", config, keys, keys)
        if mode == 1:
            _color(config["color"])
        if mode in (2, 3):
            if not isinstance(config["colors"], list):
                raise ValueError("lighting colors must be a list")
            for color in config["colors"]:
                _color(color)
    # The batch edits only the base lighting. Preserve vibration sync and
    # even an omitted trailing byte when the base is unchanged.
    original = blocks.lighting_config(before)
    candidate = blocks.encode_lighting({"base": base, "vibration": original["vibration"]})
    return before if {"mode": mode, "config": config} == original["base"] else candidate


def _mapping(profile: MappingConfig, policy: edits.EditPolicy, changes: dict[str, Any],
             zones: list[dict[str, Any]], curves: list[dict[str, Any]]) -> None:
    if "add_layer" in changes:
        if changes["add_layer"] == 0:
            raise ValueError("choose a Shift layer in 1..3")
        profile.ensure_layer(changes["add_layer"])
    if "timing" in changes:
        _fields("timing", changes["timing"], {"long_ms", "double_ms"})
        try:
            policy.set_timing(profile, **changes["timing"])
        except ValueError as exc:
            if "long_ms" in changes["timing"]:
                raise ValueError(f"{exc} Omit long_ms to preserve the stored value.") from exc
            raise
    for item in _records(changes, "macros", ("layer", "macro_id"),
                         {"steps", "macro_type", "interval", "name", "delete"}):
        if "delete" in item:
            if item["delete"] is not True or item.keys() - {"macro_id", "layer", "delete"}:
                raise ValueError("macro deletion requires delete=true and no other edits")
            profile.clear_macro(item["macro_id"], layer=item.get("layer", 0))
        else:
            if not item.keys() - {"macro_id", "layer"}:
                raise ValueError("specify at least one macro field")
            policy.set_macro(profile, **item)
    for item in _records(changes, "bindings", ("layer", "source"), {"activators"}):
        if "activators" not in item:
            raise ValueError("binding requires activators or null to restore the default")
        policy.set_activators(profile, **item)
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


class _Profile(Protocol):
    source: dict[str, Any]
    mapping: MappingConfig
    lighting: bytes


def edit_draft(result: _Profile, baseline: MappingConfig, changes: dict[str, Any], *,
               set_setting: Callable[[str, bool | int], None], set_vibration: Callable[..., None]) -> None:
    """Stage a complete document on a private copy with its own settings and motor adapters."""
    build = rules.from_info(result.source)
    _fields("edit", changes, _MAPPING | {"settings", "lighting", "vibration"},
            nullable=("tilt_stick", "stick_mouse"))
    if "settings" in changes:
        _fields("settings", changes["settings"], blocks.GLOBAL_FIELDS)
        for key, value in changes["settings"].items():
            set_setting(key, value)
    if "lighting" in changes:
        result.lighting = _lighting(result.lighting, changes["lighting"])
    if changes.keys() & _MAPPING:
        try:
            zones = list(_records(changes, "zones", ("layer", "control", "side"),
                                  {"zones", "angle_mode", "suspend_native_output"}))
            # Repair only conflicting sections before migration. The upgrade
            # still requires an identity curve on each side with retained zones.
            version = result.source["format_versions"][1]
            if (changes.keys() & {"tilt_stick", "stick_mouse"}
                    or any("suspend_native_output" in item for item in zones)):
                blocks.require_mapping_features(version)
            upgrade = blocks.supports_mapping_features(version)
            conflicts = migration.zone_migration_conflicts(result.mapping) if upgrade else ()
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
            # The readers validate the source layout. Some qualified loaders
            # also accept 1.8 data with the 1.10 authoring protocol.
            if upgrade and blocks.mapping_header(result.mapping.blob)["version"] != "1.10":
                result.mapping.blob[:] = migration.upgrade_to_110(result.mapping.blob)
            policy = edits.EditPolicy(build, edits.Mode.BATCH)
            _mapping(result.mapping, policy, changes, zones, curves)
            if zones or "curves" in changes:
                policy.validate_zones(result.mapping, previous=baseline)
        except TypeError as exc:
            raise ValueError(f"invalid mapping field type ({exc})") from exc
    if "vibration" in changes:
        _fields("vibration", changes["vibration"], {"grips", "left", "right"})
        for target, params in changes["vibration"].items():
            _fields(target, params, {"enabled", "level"})
            set_vibration(target, **params)
    migration.restore_draft_layout(result.mapping, baseline, rules=build)


def apex_feedback(config: profiles.ProfileConfig) -> HapticConfig:
    """Evaluate levels and editable actuator modes from the original capture."""
    features = config.source["features_raw"]
    return HapticConfig(config.mapping.blob, config.motors.blob, cfg_id=config.cfg_id,
                        haptic_grip=bool(features & (1 << wire.FEATURES.index("haptic_grip"))),
                        trigger_haptic=bool(features & (1 << wire.FEATURES.index("trigger_haptic"))))


def edited_apex(config: profiles.ProfileConfig, changes: dict[str, Any]) -> profiles.ProfileConfig:
    """Keep global settings bound to the selected live slot, never a portable profile."""
    if config.observed_global is None:
        raise ValueError("Editing requires a live capture with global settings")
    result = config.copy()
    global_data = bytearray(config.observed_global)

    def set_setting(name: str, value: bool | int) -> None:
        validate_global(name, value)
        _, region = blocks.global_field(name)
        global_data[region] = int(value).to_bytes(region.stop - region.start, "little")

    def set_vibration(target: str, *, enabled: bool | None = None, level: int | None = None) -> None:
        feedback = apex_feedback(result)
        feedback.set_vibration(target, enabled=enabled, level=level)
        result.mapping.blob[:] = feedback.mapping.blob
        result.motors.blob[:] = feedback.motors.blob

    edit_draft(result, config.mapping, changes, set_setting=set_setting, set_vibration=set_vibration)
    result.observed_global = bytes(global_data)
    profiles.validate(result)
    return result
