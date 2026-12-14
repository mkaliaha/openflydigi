# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Lossless XMUL v1.8 through v1.10 mappings, macros, zones, gyro and response curves.

Edits touch the selected activator, macro, gyro, timing, response or zone section,
or append an empty layer. Macro deletion also removes its bindings. Other
sections, metadata and reserved bytes keep their exact bytes.
"""
import struct

from . import gpa6, gpa6_gyro, gpa6_macros
from .domain import controls
from .gpa6_config import mapping_header, supports_mapping_features, unwrap_blob, wrap_blob
from .gpa6_actions import ACTIVATORS, BUTTONS, decode_target, encode_target

ONBOARD_OUTPUTS = tuple(name for name, number in BUTTONS.items() if number < 14)
MAX_TURBO_110 = 6553  # units of 10 ms
FIXED_LONG_PRESS_MS = 300
PULSE_MS = 19
_PULSES = ("pulse_press", "pulse_release", "timing_single")
CONSUMER_IDS = (*range(13), *range(100, 113))
ANGLE_MODES = ("4way", "8way", "4way_overlap")
DIRECTIONS = ("up", "down", "left", "right", "up_left", "up_right", "down_left", "down_right")
TILT_AXES = ("acc_x", "acc_y", "acc_z")
TILT_OUTPUTS = ("left_joystick", "right_joystick")
MOUSE_SOURCES = ("left_stick", "right_stick")
ZONE_CONTROLS = ("trigger_left", "trigger_right", "stick_left", "stick_right")
MOTION_MODULES = {"tilt_stick": 33, "stick_mouse": 34}
_LINEAR = bytes([0, 0, 255, 255, 0, 0, 0, 0, 0])
# Start with Flydigi's X/Z curve and firmware-default activation (255).
# A zero button count explicitly disables tilt on both measured engines.
_DEFAULT_TILT = bytes([0, 2, 0, 0, 13, 0, 135, 255, 0, 0, 0, 0, 0, 255, 0, 255, 0, 255])
_DEFAULT_MOUSE = bytes([1, 0]) + _LINEAR


def _check_zone_targets(raw, count, stride, macros):
    for index in range(count):
        zone = raw[index * stride:(index + 1) * stride]
        kind, value, low, high = zone[-4:]
        if zone[0] >= zone[1] or (stride == 7 and zone[2] >= len(DIRECTIONS)):
            raise gpa6.ProtocolError("invalid XMUL 1.10 zone interval or direction")
        if kind not in (0, 1, 2, 3, 10, 30, 40, 41, 42, 43, 44, 45, 46):
            raise gpa6.ProtocolError("unsupported XMUL 1.10 zone target")
        if (kind in (0, 10) and value > 23 and value != 255) or (kind == 2 and value > 4):
            raise gpa6.ProtocolError("invalid XMUL 1.10 zone button")
        if kind == 30 and not any(macro_id == value for macro_id, _, _ in macros):
            raise gpa6.ProtocolError("XMUL 1.10 zone references a missing macro")
        if kind == 10 and not 1 <= (high << 8 | low) <= MAX_TURBO_110:
            raise gpa6.ProtocolError("invalid XMUL 1.10 zone turbo interval")


def _v110_motion(kind, raw):
    if kind == 33:  # Tilt stick
        if (len(raw) != 18 or max(raw[:2]) > 2 or raw[2] > 1 or raw[3] > 3
                or raw[13] not in (0, 1, 2, 255)):
            raise gpa6.ProtocolError("invalid XMUL 1.10 tilt settings")
        settings = {"axis_x": TILT_AXES[raw[0]], "axis_y": TILT_AXES[raw[1]],
                    "output": TILT_OUTPUTS[raw[2]],
                    "invert_x": bool(raw[3] & 1), "invert_y": bool(raw[3] & 2)}
        if raw[13] != 255:
            keys = {value: key for key, value in gpa6_gyro.KEYS.items()}
            settings["activation_slots"] = []
            for i in range(14, 14 + 2 * raw[13], 2):
                if raw[i] > 1 or raw[i + 1] not in keys:
                    raise gpa6.ProtocolError("invalid XMUL 1.10 tilt activation")
                settings["activation_slots"].append({"activation": ("hold", "toggle")[raw[i]],
                                                     "button": keys[raw[i + 1]]})
        curve = raw[4:13]
    else:  # Stick mouse
        if len(raw) != 11 or max(raw[:2]) > 1:
            raise gpa6.ProtocolError("invalid XMUL 1.10 stick mouse settings")
        settings = {"source": MOUSE_SOURCES[raw[0]], "suspend_native_output": bool(raw[1])}
        curve = raw[2:]
    decoded = _decode_curve(curve)
    xs = [curve[0], *(x for x, _ in decoded["points"]), curve[2]]
    if xs[0] >= xs[-1] or xs != sorted(xs):
        raise gpa6.ProtocolError("invalid XMUL 1.10 motion curve")
    return {**settings, "curve": decoded}


def _layout(blob, *, zone_sections=None, macro_sections=None, modules=None):
    v110 = mapping_header(blob)["version"] == "1.10"
    data = unwrap_blob(blob, b"XMUL")
    position = 28

    def take(count):
        nonlocal position
        if position + count > len(data):
            raise gpa6.ProtocolError("truncated XMUL layer")
        value = data[position:position + count]
        position += count
        return value

    layers = []
    seen = set()
    if not 1 <= data[24] <= 4:
        raise gpa6.ProtocolError("invalid XMUL layer count")
    for index in range(data[24]):
        start = position
        header = take(8)
        layer_id, maps, macros = header[0], *struct.unpack_from("<HH", header, 2)
        if layer_id > 3 or layer_id in seen:
            raise gpa6.ProtocolError("invalid or repeated XMUL layer ID")
        if v110 and layer_id != index:
            raise gpa6.ProtocolError("XMUL 1.10 requires consecutive layer IDs starting at zero")
        seen.add(layer_id)
        entries = []
        sources = set()
        for _ in range(maps):
            entry_start = position
            entry = take(4)
            source, count = entry[:2]
            if source > 21 or source in sources or count > 5:
                raise gpa6.ProtocolError("unsupported XMUL activator entry")
            sources.add(source)
            activators = take(count * 5)  # type:u8 and four-byte target
            entries.append((source, entry_start, position, activators))
        entries_end = position
        records = []
        for _ in range(macros):
            record_start = position
            header = take(6)
            actions = take(header[4] * 7)  # action, target[4], timestamp:u16
            if v110:
                times = [struct.unpack_from("<H", actions, i)[0] for i in range(5, len(actions), 7)]
                if len(times) > 32 or times != sorted(times):
                    raise gpa6.ProtocolError("invalid XMUL 1.10 macro steps")
            records.append((header[0], record_start, position))
        if v110 and (len(records) > 16 or len({record[0] for record in records}) != len(records)):
            raise gpa6.ProtocolError("invalid XMUL 1.10 macro count or duplicate ID")
        if macro_sections is not None:
            macro_sections[layer_id] = records
        for side in controls.SIDES:
            zone_start = position
            present = take(1)[0]
            if present not in (0, 1):
                raise gpa6.ProtocolError("unsupported trigger-zone flag")
            if present:
                count = take(1)[0]
                if count > 4:
                    raise gpa6.ProtocolError("invalid trigger-zone count")
                raw = take(count * 6)
                if v110:
                    _check_zone_targets(raw, count, 6, records)
            if zone_sections is not None:
                zone_sections[(layer_id, "trigger", side)] = (zone_start, position)
        for side in controls.SIDES:
            zone_start = position
            present = take(1)[0]
            if present not in (0, 1):
                raise gpa6.ProtocolError("unsupported stick-zone flag")
            if present:
                mode, count = take(2)
                if mode > 2 or count > 8:
                    raise gpa6.ProtocolError("invalid stick-zone header")
                raw = take(8 * 7)
                if v110:
                    _check_zone_targets(raw, count, 7, records)
            if zone_sections is not None:
                zone_sections[(layer_id, "stick", side)] = (zone_start, position)
        layers.append((layer_id, start, entries_end, entries))
    # The vendor also accepts a mapping with no optional TLV tail (v1.8's
    # encoder omits it when there are no curves or other extensions).
    extensions = []
    module_keys = set()
    if position == len(data) and not v110:
        return data, layers, extensions
    # The tail uses length-prefixed TLVs. Preserve unknown types, but require
    # structural validity rather than copying truncated configuration data.
    while position < len(data):
        start = position
        kind, size = take(2)
        payload = take(size)
        extensions.append((kind, start, position))
        if kind == 255:
            if size or position != len(data):
                raise gpa6.ProtocolError("invalid XMUL end marker/trailing bytes")
            return data, layers, extensions
        if v110 and kind in (32, 33, 34, 35):
            if kind == 35 and (size != 3 or payload[0] not in seen or
                               payload[1] & 0xf0 or payload[2] & ~payload[1]):
                raise gpa6.ProtocolError("invalid XMUL 1.10 zone options")
            key = (kind, payload[0] if kind == 35 else None)
            if key in module_keys:
                raise gpa6.ProtocolError("duplicate XMUL 1.10 extension")
            module_keys.add(key)
            if kind in (33, 34):
                settings = _v110_motion(kind, payload)
                if modules is not None:
                    modules["tilt_stick" if kind == 33 else "stick_mouse"] = settings
            elif kind == 35 and modules is not None:
                modules.setdefault("zone_suspend", {})[payload[0]] = {
                    name: bool(payload[2] & (1 << bit)) for bit, name in enumerate(ZONE_CONTROLS)
                    if payload[1] & (1 << bit)}
    raise gpa6.ProtocolError("missing XMUL end marker")


def _layers(blob):
    data, layers, _ = _layout(blob)
    return data, layers


def _writable_layout(blob, protocol_version):
    header = mapping_header(blob, protocol_version=protocol_version)
    if supports_mapping_features(protocol_version) and header["version"] != "1.10":
        return upgrade_to_110(blob)
    return bytes(blob)


def mapping_for_write(blob, protocol_version):
    """Check the final Apex mapping, including edits that migrate a 1.9 slot."""
    candidate = _writable_layout(blob, protocol_version)
    if supports_mapping_features(protocol_version):
        warnings = describe(candidate).get("activation_warnings")
        if warnings:
            raise gpa6.ProtocolError("XMUL 1.10 mapping refused: " + ", ".join(warnings))
    else:
        _layout(candidate)
    return candidate


def trigger_migration_conflicts(config):
    """Identify old trigger zones the vendor's 1.10 migration refuses."""
    conflicts = set()
    if mapping_header(config.blob)["version"] == "1.10":
        return conflicts
    for side in controls.SIDES:
        layers = [layer for layer in config.layer_ids() if config.trigger_zones(side, layer=layer)]
        if layers:
            curve = config.response_curve("trigger", side)
            if (curve["start"] != (0, 0) or curve["end"] != (255, 255)
                    or any(x != y for x, y in curve["points"])):
                conflicts.update((side, layer) for layer in layers)
    return conflicts


def zone_migration_conflicts(config):
    """Find old sections that need repair before the 1.10 loader can use them."""
    if mapping_header(config.blob)["version"] == "1.10":
        return set()
    conflicts = {("trigger", side, layer, "curve") for side, layer in trigger_migration_conflicts(config)}
    sections, macros = {}, {}
    data, _, _ = _layout(config.blob, zone_sections=sections, macro_sections=macros)
    for (layer, control, side), (start, end) in sections.items():
        if not data[start]:
            continue
        header, stride = (2, 6) if control == "trigger" else (3, 7)
        try:
            _check_zone_targets(data[start + header:end], data[start + header - 1], stride, macros[layer])
        except gpa6.ProtocolError:
            conflicts.add((control, side, layer, "zone"))
    return conflicts


def _legacy_extension_error(extensions):
    if any(kind in (33, 34, 35) for kind, _, _ in extensions):
        return "older XMUL contains extensions newly assigned in 1.10"
    return ""


def upgrade_to_110(blob):
    """Convert an older XMUL layout offline. Device writes must use mapping_for_write.

    The Vader 5 factory profile can be 1.8 on protocol 110. Keep the Apex
    version checks separate from the byte conversion used for firmware replay.
    """
    if mapping_header(blob)["version"] == "1.10":
        raise gpa6.ProtocolError("expected an older XMUL mapping for conversion")
    # Flydigi requires an identity response curve on a trigger with zones.
    conflicts = trigger_migration_conflicts(MappingConfig(blob))
    if conflicts:
        side, layer = min(conflicts)
        raise gpa6.ProtocolError(f"cannot migrate {side} trigger zones with a custom response curve "
                                 f"on layer {layer}. Clear the zones or reset the trigger curve first.")
    data, layers, extensions = _layout(blob)
    result = bytearray(data)
    struct.pack_into("<I", result, 4, 10)
    ids = [layer[0] for layer in layers]
    if ids != list(range(len(ids))):
        # Older editors could add Shift 3 directly. Keep each binding and
        # reference at its original ID, supplying empty intervening layers.
        tail = extensions[0][1] if extensions else len(data)
        starts = [layer[1] for layer in layers] + [tail]
        records = {layer: data[a:b] for layer, a, b in zip(ids, starts, starts[1:])}
        result[24] = max(ids) + 1
        result[28:tail] = b"".join(records.get(i, bytes([i]) + bytes(11)) for i in range(result[24]))
    if not extensions:
        result.extend(b"\xff\0")
    if error := _legacy_extension_error(extensions):
        raise gpa6.ProtocolError(error)
    if not any(kind == 32 for kind, _, _ in extensions):
        result[-2:-2] = b"\x20\x02\x00\x00"  # empty profile title and macro-name list
    _layout(result)
    return wrap_blob(result)


def repeated_activator_warning(activators, *, previous=()):
    """Vader 7.2.2.8 and Pro 9.0.8.6 misplay repeated toggles and timed actions.

    Check one source in one layer. Keep existing bindings readable and let
    the editor remove one duplicate at a time. Check target limits separately.
    """
    for kind, label in (("toggle", "Toggle"), ("timing_single", "Single press"),
                        ("timing_long", "Long press"), ("timing_double", "Double press")):
        current = [action for action in activators or () if action["type"] == kind]
        # Surviving duplicates must be an ordered subsequence. The first
        # target is significant, so replacing or swapping it is a new hazard.
        old = (action for action in previous or () if action["type"] == kind)
        if len(current) > 1 and not all(action in old for action in current):
            reason = ("Repeated toggles can leave an output held." if kind == "toggle"
                      else "Only the first output plays.")
            return f"Use only one {label} action per button in this layer. {reason}"
    return ""


def has_press_limits(info):
    """Apply playback restrictions only to the two tested firmware images."""
    return (info["device_type"], info["firmware"][0]) in ((130, 0x7228), (150, 0x9086))


def target_playback_warning(target):
    """Silent outputs in the two measured engines. Keep the wire codec lossless."""
    if isinstance(target, str):
        return ""
    if target["type"] == "btn_consumer" and target["consumer_id"] not in CONSUMER_IDS:
        return (f"Consumer key ID {target['consumer_id']} produces no output. "
                "Choose an ID from 0–12 or 100–112.")
    if target["type"] == "btn_keyboard" and not target["key_id"] and not target.get("modifier"):
        return "Keyboard usage 0 without a modifier produces no output. Choose a key or set a modifier."
    return ""


def _button_issues(activators, layer, previous=()):
    """Compare complete actions once each, so imported problems can be repaired separately."""
    repeated = repeated_activator_warning(activators, previous=previous)
    if repeated:
        yield repeated
    old = list(previous or ())
    for index, action in enumerate(activators or (), 1):
        if action in old:
            old.remove(action)
            continue
        when, target = action["type"], action["target"]
        if isinstance(target, str):
            continue
        warning = target_playback_warning(target)
        if target["type"] == "turbo_gamepad" and when in _PULSES:
            warning = ("Turbo can keep running after release. Use While held, Long press, "
                       "Double press or Toggle.")
        if target["type"] in ("layer_hold", "layer_toggle") and (layer or not target["layer_id"]):
            warning = "Shift actions only work from Base to another layer."
        elif target["type"] == "layer_toggle" and when == "pulse_release":
            warning = ("Toggle Shift re-enters Shift after release on every press. "
                       "Use While held with Toggle Shift to alternate layers.")
        if warning:
            yield f"Action {index}. {warning}"


def button_edit_error(activators, *, previous, layer=0):
    return next(_button_issues(activators, layer, previous), "")


def _pulse_warning(macro):
    """A pulse stops hold and immediate-loop macros even if the source stays down."""
    steps = macro["steps"]
    if not steps or macro["type"] not in ("press_loop_immediate", "press_hold"):
        return ""
    if steps[0]["delay"] >= PULSE_MS:
        effect = "ends before the first step can play"
    # Hold can include explicit releases. A complete tap inside the pulse
    # plays at its full length, unless another output is still held.
    elif (sum(step["delay"] for step in steps) > PULSE_MS
          or (macro["type"] == "press_hold" and
              sum(1 if step["event"] == controls.MACRO_PRESS else -1 for step in steps) > 0)):
        effect = "cuts the output short"
    else:
        return ""
    return (f"The {PULSE_MS} ms pulse {effect}. Use While held or choose Once on press "
            "to finish the sequence.")


def macro_binding_warnings(config, macro, *, layer):
    """Show affected bindings while editing the definition, even before a commit."""
    warning = _pulse_warning(macro)
    _, _, (_, _, _, entries) = _selected_layer(config.blob, layer)
    names = {value: key.upper() for key, value in BUTTONS.items()}
    definitions = None
    bindings = []
    for source, _, _, raw in entries:
        actions = _decode_activators(raw)
        uses = [a for a in actions if a["target"].get("macro_id") == macro["macro_id"]]
        if not uses:
            continue
        if warning and any(a["type"] in _PULSES for a in uses):
            bindings.append(f"{names[source]}. {warning}")
        if len(actions) > 1:
            if definitions is None:
                definitions = {m["macro_id"]: m for m in config.macros(layer=layer)}
                definitions[macro["macro_id"]] = macro
            for issue in _chord_warnings(actions, definitions, layer):
                bindings.append(f"{names[source]}. {issue}")
    return bindings


def _key_chord_warnings(targets):
    keys, consumer = set(), set()
    for target in targets:
        if target["type"] == "btn_keyboard" and target["key_id"] not in (0, 255):
            keys.add(target["key_id"])
        elif target["type"] == "btn_consumer" and target["consumer_id"] in CONSUMER_IDS:
            consumer.add(target["consumer_id"])
    if len(keys) > 3:
        yield "The controller can emit only 3 keyboard keys at a time."
    if len(consumer) > 1:
        yield "The controller can emit only one consumer key at a time."


def _output_intervals(action, definitions):
    """Half-open intervals for one activation and its first macro sequence."""
    when, target = action["type"], action["target"]
    start = FIXED_LONG_PRESS_MS if when == "timing_long" else 0
    stop = PULSE_MS if when in _PULSES else float("inf")
    if target["type"] != "macro":
        yield start, stop, target
        return
    macro = definitions.get(target["macro_id"])
    if not macro:
        # Without the definition only the simultaneous starts are known.
        yield start, start + 1, target
        return
    if not macro["steps"]:
        return
    # Once and finish-current-loop continue past a pulse. A final release
    # at tick 300 still occupies a playback slot when Long press starts.
    steps = macro["steps"]
    mode = macro["type"]
    if mode == "press_once" or (mode == "press_loop_wait" and when in _PULSES):
        stop = start + sum(step["delay"] for step in steps) + 1
    yield start, stop, target
    down = {}
    tick = start
    for step in steps:
        tick += step["delay"]
        if tick >= stop:
            break
        key = step.get("target")
        if not isinstance(key, dict) or key["type"] not in ("btn_keyboard", "btn_consumer"):
            continue
        token = (key["type"], key.get("key_id", key.get("consumer_id")), key.get("modifier", 0))
        if step["event"] == controls.MACRO_PRESS:
            down[token] = (tick, key)
        elif token in down:
            yield down.pop(token)[0], tick, key
    for pressed, key in down.values():
        yield pressed, stop, key


def _release_macro_warning(actions, definitions):
    """A button can start five macros, but only four can play at once."""
    # Each source has at most five actions. For an overlap all five must
    # refer to distinct, nonempty definitions. Check the first sequence
    # only, without assuming a particular physical hold duration.
    starts = {a["target"]["macro_id"]: a["type"] for a in actions if a["target"]["type"] == "macro"}
    if len(starts) != 5 or not {"pulse_release", "timing_single"}.intersection(starts.values()):
        return ""
    deadlines = []
    for macro_id, when in starts.items():
        macro = definitions.get(macro_id)
        if not macro or not macro["steps"]:
            return ""
        if when in ("pulse_release", "timing_single"):
            continue
        if when not in ("simple", "pulse_press"):
            return ""
        if macro["type"] in ("press_once", "press_loop_wait"):
            # The final step still occupies a playback slot at this tick.
            deadlines.append(sum(step["delay"] for step in macro["steps"]))
        elif when == "pulse_press" and macro["type"] in ("press_loop_immediate", "press_hold"):
            deadlines.append(PULSE_MS - 1)
        else:
            return ""  # Hold and immediate loops stop before the release action.
    last_tick = min(deadlines, default=0)
    if last_tick <= 0:
        return ""
    return (f"Releasing after {last_tick} ms or less can skip a release action. "
            "Only 4 macros can play at the same time.")


def _shift_chord_warning(actions):
    """Entering Shift immediately interrupts other Base actions on that button."""
    shifts, outputs = set(), []
    for action in actions:
        target = action["target"]
        if target["type"] in ("layer_hold", "layer_toggle"):
            if target["layer_id"] and action["type"] in ("simple", "pulse_press", "toggle"):
                shifts.add(target["type"])
        elif target.get("id") != "none":
            outputs.append(action["type"])
    if not shifts or not outputs:
        return ""
    if "layer_toggle" in shifts and "toggle" in outputs:
        return ("Toggle Shift can leave another Toggle on this button active after two presses. "
                "Use separate buttons.")
    return ("Switching to Shift immediately can skip or cut short other actions on this button. "
            "For tap and hold, pair Single press with Long press → Hold Shift.")


def _chord_warnings(activators, definitions, layer):
    """Check one source at output starts. Releases at the same tick take effect first."""
    if not activators or len(activators) < 2:
        return []
    actions = [dict(a, target=dict(type="btn_gamepad", id=a["target"])) if isinstance(a["target"], str) else a
               for a in activators]
    # Double and Long are alternatives. A latched output can overlap
    # both the initial press and the separate release phase.
    warnings = []
    if not layer and (warning := _shift_chord_warning(actions)):
        warnings.append(warning)
    for phase in (("simple", "pulse_press", "timing_double", "toggle"),
                  ("simple", "pulse_press", "timing_long", "toggle"),
                  ("pulse_release", "timing_single", "toggle")):
        intervals = [interval for a in actions if a["type"] in phase
                     for interval in _output_intervals(a, definitions)]
        for tick in sorted({start for start, _, _ in intervals}):
            active = [t for start, stop, t in intervals if start <= tick < stop]
            warnings.extend(_key_chord_warnings(active))
            for kind, field, limit, label in (("turbo_gamepad", "button_id", 2, "Turbo buttons"),
                                              ("macro", "macro_id", 4, "macros")):
                if len({t[field] for t in active if t["type"] == kind}) > limit:
                    warnings.append(f"Only {limit} {label} can play at the same time.")
    if warning := _release_macro_warning(actions, definitions):
        warnings.append(warning)
    return list(dict.fromkeys(warnings))


def button_playback_warnings(activators, *, layer=0, macros=()):
    """Include advisory limits for a single source, without banning working chords."""
    warnings = list(_button_issues(activators, layer))
    definitions = {m["macro_id"]: m for m in macros}
    for action in activators or ():
        target = action["target"]
        if isinstance(target, str):
            continue
        when = action["type"]
        if target["type"] == "layer_hold" and not layer and target["layer_id"]:
            if when in ("toggle", "pulse_press"):
                warnings.append("Hold Shift follows the physical hold. Use While held with Toggle Shift to alternate layers.")
            elif when in ("pulse_release", "timing_single"):
                warnings.append("Hold Shift alternates layers after release. Use While held for a temporary change.")
        if target["type"] == "layer_toggle" and not layer and target["layer_id"]:
            if when == "toggle":
                warnings.append("Toggle with Toggle Shift can skip a press. Use While held with Toggle Shift "
                                "to alternate layers on every press.")
            elif when == "timing_single":
                warnings.append("Single press can re-enter Shift after release on every tap. "
                                "Use While held with Toggle Shift to alternate layers on every press.")
            elif when in ("timing_long", "timing_double"):
                gesture = "Long press" if when == "timing_long" else "Double press"
                warnings.append(f"Repeating {gesture} can re-enter the same Shift layer. Tap once briefly to "
                                "return to Base or use While held with Toggle Shift to alternate layers.")
        if when in _PULSES and target["type"] == "macro":
            macro = definitions.get(target["macro_id"])
            if macro and (warning := _pulse_warning(macro)):
                warnings.append(f"Macro {macro['macro_id']}. {warning}")
    warnings.extend(_chord_warnings(activators, definitions, layer))
    return list(dict.fromkeys(warnings))


def macro_playback_warnings(steps, *, mode=None):
    """Inspect an existing timeline or a draft, including a new recording."""
    warnings, down, released = [], {}, {}
    repeated = False
    when = 0
    for index, step in enumerate(steps, 1):
        when += step["delay"]
        try:
            raw = encode_target(gpa6_macros.step_target(step))
        except ValueError:
            continue  # Opaque steps have their own validation and remain readable.
        target = decode_target(raw)
        warning = target_playback_warning(target)
        if warning and step["event"] == controls.MACRO_PRESS:
            warnings.append(f"Step {index}. {warning}")
        # A trigger release carries a different value. A stick returns to
        # centre on either a Release event or a centred Press.
        kind = target["type"]
        stick = kind in gpa6_macros.STICKS
        trigger = kind in ("simulate_linear_left", "simulate_linear_right")
        key = kind if stick or trigger else raw
        if trigger:
            if step["event"] == controls.MACRO_PRESS and not target["linear_value"]:
                warnings.append(f"Step {index}. A zero trigger press produces no movement at rest. "
                                "Choose a nonzero trigger position to pull it.")
            elif step["event"] == controls.MACRO_RELEASE and target["linear_value"]:
                warnings.append(f"Step {index}. Release ignores the trigger position and restores physical input.")
        if gpa6_macros.nonzero_release(step["event"], target):
            warnings.append(f"Step {index}. {gpa6_macros.STICK_RELEASE_WARNING}")
        if gpa6_macros.is_press(step["event"], target):
            if key in down and not stick:
                repeated = True
            if released.get(key) == when:
                warnings.append(f"Step {index}. Release and the next press occur at the same time. "
                                "Add a delay before the next press to play two distinct taps.")
            down.setdefault(key, (when, target))
        elif key in down:
            released[key] = when
            if down.pop(key)[0] == when:
                warnings.append(f"Step {index}. Press and release occur at the same time. "
                                "Add a delay before release so the tap can play.")
        # Firmware emits the state after all events at this timestamp.
        if index == len(steps) or steps[index]["delay"]:
            warnings.extend(_key_chord_warnings(t for _, t in down.values()))
    if len(steps) == gpa6_macros.LIMITS.steps and mode in gpa6_macros.MODES:
        if mode == "press_hold" and repeated:
            warnings.append("Hold combines repeated presses into one hold. Add releases between taps.")
        elif mode != "press_hold" and down:
            warnings.append("The recording ends without all releases. Presses at the final timestamp can be skipped. "
                            "Shorten the sequence to make room for releases.")
    return list(dict.fromkeys(warnings))


def _collapsed_window(curve):
    # Both measured engines bypass the entire response in this case.
    # Equal points within a wider window still produce a step.
    return curve and curve["start"][0] == curve["end"][0]


def trigger_zone_limits(curve, *, vader):
    """Return rising start bounds and the highest safe stop below rest."""
    if not curve or _collapsed_window(curve):
        return 6, 250, -1
    # At equal x coordinates the last node wins, including at rest.
    # Before a nonzero first x, Vader holds the first output. Pro
    # releases at a physical zero even with a raised response.
    nodes = [curve["start"], *curve["points"], curve["end"]]
    rest = next((y for x, y in reversed(nodes) if x == 0), nodes[0][1]) if vader else 0
    # Release needs strictly more than 20 native units beyond the edge.
    # A rest coordinate of 255 expands to 1023, just past 250 * 4 + 20.
    return rest + 6, max(y for _, y in nodes) - 5, 250 if rest == 255 else rest - 6


def _trigger_samples(curve, vader):
    """Sample a noncollapsed response from physical rest to full travel."""
    # Both engines compare 10-bit values. The Vader's 8-bit samples and
    # both images' curve nodes expand 255 to full travel, not 1020.
    def native(value):
        return 1023 if value == 255 else value * 4

    nodes = [(native(x), native(y)) for x, y in (curve["start"], *curve["points"], curve["end"])]
    index = 0
    for sample in range(256 if vader else 1024):
        pos = native(sample) if vader else sample
        # The Pro tests the dead zone before selecting a segment, even
        # when several points share the first input coordinate.
        if not vader and pos <= nodes[0][0]:
            yield 0
            continue
        while index + 1 < len(nodes) and pos >= nodes[index + 1][0]:
            index += 1
        x, y = nodes[index]
        if pos > x and index + 1 < len(nodes):
            end, out = nodes[index + 1]
            # Firmware stores a signed 16.16 slope truncated towards zero
            # before applying the input distance (Vader 0x0802d6ac).
            slope = (abs(out - y) << 16) // (end - x)
            y += ((pos - x) * (slope if out >= y else -slope)) >> 16
        yield y


def _trigger_pull_warning(samples, low, high):
    """Advise on two complete sweeps with this zone alone, never block an edit."""
    # The firmware keeps one filtered position per trigger. An inactive
    # trigger skips outputs below 24 (Vader 0x0802d066, Pro 0x0802990a).
    # In particular, resting at zero need not rearm the rising edge.
    position = 0
    active = False
    for pull in range(2):
        hit = False
        for direction in (range(1, len(samples)), range(len(samples) - 2, -1, -1)):
            for i in direction:
                y = samples[i]
                if not active and (i == 0 or y < 24):
                    continue
                # Hysteresis follows movement outside a 20-unit band
                # (Vader 0x0802d104, Pro 0x080299a8).
                if y > position + 20:
                    position = y - 20
                elif y < position - 20:
                    position = y + 20
                active = low <= position <= high
                if active:
                    if pull:
                        return ""
                    hit = True
        if not hit:
            if pull:
                return ("This zone may stop triggering after a full pull. "
                        "Widen the zone or reduce the jump in the curve.")
            return ("A gradual squeeze and release may skip this zone even when a quick pull works. "
                    "Widen the zone or reduce the jump in the curve.")


def _trigger_zone_warning(curve, zone, *, vader, advice, descending=False):
    """Separate possible entry from repeatable playback on a full pull."""
    low, high = zone["start"] * 4, zone["stop"] * 4
    margin = 5 * 4
    crossed = reverse_entry = False
    samples = _trigger_samples(curve, vader)
    if advice:
        samples = list(samples)
    for i, y in enumerate(samples):
        if not i:
            continue
        rising = low + margin <= y <= high + margin
        falling = y > margin and low - margin <= y <= high - margin
        if descending:
            direct, reverse, beyond = falling, rising, margin < y < low - margin
        else:
            direct, reverse, beyond = rising, falling, y > high + margin
        crossed = crossed or beyond
        reverse_entry = reverse_entry or reverse
        if direct or (crossed and reverse_entry):
            return _trigger_pull_warning(samples, low, high) if advice else ""
    if descending:
        # A first pull after loading may enter from zero, but subsequent
        # pulls start above the zone and need a repeatable entry.
        return ("This zone cannot activate reliably. The trigger curve skips its range. "
                "Widen the zone or reduce the jump in the curve.")
    return ("This zone never activates. The trigger curve skips its range. "
            "Widen the zone or reduce the jump in the curve.")


def zone_playback_warning(control, zone, angle_mode=None, *, curve=None, vader=False, advice=True):
    """These zones load successfully but misplay on Vader 7.2.2.8 and Pro 9.0.8.6."""
    if _collapsed_window(curve):
        curve = None
    if zone["start"] > 250:
        return "This zone never activates. Set the zone start to 250 or less."
    if control == "stick" and zone["dir"] in DIRECTIONS[4:] and angle_mode != "8way":
        return "Diagonal zones require 8 directions (8way). Change the direction mode first."
    if control == "trigger":
        minimum, maximum, stop = trigger_zone_limits(curve, vader=vader)
        if zone["stop"] <= stop:
            return _trigger_zone_warning(curve, zone, vader=vader, advice=advice, descending=True)
        if zone["start"] < 6:
            return "The output can stay held after release. Set the trigger zone start to 6–250."
        if not curve:
            return ""
        if minimum > maximum and stop <= 6:
            return ("The trigger curve leaves no room to press and release this output. "
                    "Lower the output at rest or raise the peak before setting the range.")
        if zone["start"] < minimum:
            suggestion = (f"raise the zone start to {minimum} or higher" if minimum <= maximum
                          else f"end the zone at {stop} or less for a descending response")
            return ("The output can stay held after release. Lower the trigger response at rest "
                    f"to {zone['start'] - 6} or less, or {suggestion}.")
        if zone["start"] > maximum:
            return ("This zone never activates. Raise the trigger curve output to at least "
                    f"{zone['start'] + 5} or lower the zone start to {maximum} or less.")
        return _trigger_zone_warning(curve, zone, vader=vader, advice=advice)
    if control == "stick" and curve and advice and zone["dir"] in DIRECTIONS[:4]:
        nodes = [curve["start"], *curve["points"], curve["end"]]
        peak = max(y for _, y in nodes)
        if zone["start"] and peak < min(255, zone["start"] + 6):
            # Oblique travel may still activate a cardinal zone.
            return "This curve may only reach the zone at an angle. Raise the output or lower the zone start."
    return ""


def _zone_playback_issues(config, *, vader, advice):
    for layer in config.layer_ids():
        for side in controls.SIDES:
            stick = config.stick_zones(side, layer=layer)
            for control, zones in (("trigger", config.trigger_zones(side, layer=layer)),
                                   ("stick", stick["zones"] if stick else [])):
                if not zones:
                    continue
                try:
                    curve = config.response_curve(control, side)
                except gpa6.ProtocolError:
                    curve = None  # An opaque curve must not prevent diagnostics or zone removal.
                for zone in zones:
                    warning = zone_playback_warning(control, zone, stick["angle_mode"] if control == "stick" else None,
                                                    curve=curve, vader=vader, advice=advice)
                    for issue in (warning, target_playback_warning(zone["target"])):
                        if issue:
                            yield layer, side, control, zone, issue


def _zone_issue_key(layer, side, control, zone, warning):
    # A silent target may be kept during a range repair and replaced
    # separately. A held output must match the entire existing zone.
    target = zone["target"]
    record = target if warning == target_playback_warning(target) else zone
    return layer, side, control, record, warning


def zone_playback_warnings(config, *, previous=None, vader=False):
    """Report all suspect zones, or only new ones while editing a stored profile."""
    issues = list(_zone_playback_issues(config, vader=vader, advice=previous is None))
    old = []
    if issues and previous is not None:
        old = [_zone_issue_key(*issue) for issue in _zone_playback_issues(previous, vader=vader, advice=False)]
    warnings = []
    for layer, side, control, zone, warning in issues:
        if old:
            key = _zone_issue_key(layer, side, control, zone, warning)
            if key in old:
                old.remove(key)  # Match each stored problem only once.
                continue
        location = f"Layer {layer} {side} {control}"
        if "dir" in zone:
            location += f" {zone['dir']}"
        warnings.append(f"{location} {zone['start']}–{zone['stop']}. {warning}")
    return warnings


def describe(blob, *, protocol_version=None, allow_disable=True, press_limits=False, vader=False,
             count_conflicts=False):
    modules = {}
    data, layers, extensions = _layout(blob, modules=modules)
    result = mapping_header(data, protocol_version=protocol_version)
    result.update(modules)
    names = {value: key for key, value in BUTTONS.items()}
    result["decoded_scope"] = "button activators, macros, zones, gyro, tilt, stick mouse, timing and stick/trigger response"
    result["layers"] = []
    config = MappingConfig(blob)
    for layer_id, _, _, entries in layers:
        mappings = {}
        for source, _, _, activators in entries:
            if len(activators) == 5 and activators[0:2] == b"\0\0" and activators[3:] == b"\0\0":
                mappings[names[source]] = names.get(activators[2], f"button:{activators[2]}")
            else:
                mappings[names[source]] = {"activators_hex": activators.hex(),
                                           "activators": _decode_activators(activators)}
        try:
            macros = config.macros(layer=layer_id)
        except gpa6.ProtocolError as exc:
            macros = {"decode_error": str(exc)}
        result["layers"].append({"id": layer_id, "overrides": mappings,
            "macros": macros,
            "trigger_zones": {side: config.trigger_zones(side, layer=layer_id) for side in controls.SIDES},
            "stick_zones": {side: config.stick_zones(side, layer=layer_id) for side in controls.SIDES}})
    result["response"] = {}
    for control in ("stick", "trigger"):
        result["response"][control] = {}
        for side in controls.SIDES:
            try:
                value = config.stick(side) if control == "stick" else config.trigger_curve(side)
            except gpa6.ProtocolError as exc:
                value = {"decode_error": str(exc)}
            result["response"][control][side] = value
    try:
        result["motion"] = {**config.motion(), "curve": config.motion_curve()}
    except gpa6.ProtocolError as exc:
        result["motion"] = {"decode_error": str(exc)}
    if result["version"] == "1.10":
        warnings = _activation_warnings(layers, result["layers"], allow_disable)
        if warnings:
            result["activation_warnings"] = warnings if count_conflicts else list(dict.fromkeys(warnings))
    elif vader and (error := _legacy_extension_error(extensions)):
        # A4 refuses these even if the body is otherwise well-formed.
        result["activation_warnings"] = [error]
    if press_limits:
        result["effective_long_press_ms"] = FIXED_LONG_PRESS_MS
        warnings = zone_playback_warnings(config, vader=vader)
        if modules.get("tilt_stick", {}).get("activation_slots") == []:
            warnings.append("Tilt cannot activate with an empty button list. Choose a button or use firmware default.")
        for layer in result["layers"]:
            macros = layer["macros"] if isinstance(layer["macros"], list) else ()
            for source, binding in layer["overrides"].items():
                if isinstance(binding, dict):
                    for warning in button_playback_warnings(binding["activators"], layer=layer["id"], macros=macros):
                        warnings.append(f"Layer {layer['id']} {source.upper()}. {warning}")
            for macro in macros:
                for warning in macro_playback_warnings(macro["steps"], mode=macro["type"]):
                    warnings.append(f"Layer {layer['id']} macro {macro['macro_id']}. {warning}")
        if warnings:
            result["playback_warnings"] = warnings
    return result


def _activation_warnings(layout, decoded, allow_disable):
    """Both 1.10 loaders can reject a mapping after successful A4 and A3.

    Keep these cases inspectable. Only Apex accepts gamepad 255, and even
    there it fails as a turbo target. Extra controls remain valid sources.
    """
    warnings = []
    layers = {number for number, *_ in layout}
    sources = {value: key for key, value in BUTTONS.items()}

    def check(location, target):
        if target["type"] in ("btn_gamepad", "turbo_gamepad"):
            output = target.get("id", target.get("button_id"))
            if output not in ONBOARD_OUTPUTS and not (
                    allow_disable and output == "none" and target["type"] == "btn_gamepad"):
                warnings.append(f"{location} uses unsupported onboard output {output}")
            if target["type"] == "turbo_gamepad" and not 1 <= target["turbo_interval_10ms"] <= MAX_TURBO_110:
                warnings.append(f"{location} has an invalid turbo interval")
        elif target["type"] == "btn_keyboard" and target["key_id"] == 255 and not target["modifier"]:
            warnings.append(f"{location} uses keyboard usage 255 without a modifier")
        elif target["type"] == "btn_mouse" and target["mouse_id"] > 7:
            warnings.append(f"{location} uses unsupported mouse button {target['mouse_id']}")
        elif target["type"] in ("layer_hold", "layer_toggle") and target["layer_id"] not in layers:
            warnings.append(f"{location} references a missing layer")
        elif target["type"] == "macro" and target["macro_id"] not in macro_ids:
            warnings.append(f"{location} references a missing macro")
        elif target["type"] == "unknown":
            warnings.append(f"{location} uses an unknown action target")

    for (number, _, _, entries), layer in zip(layout, decoded):
        macros = layer["macros"]
        macro_ids = {macro["macro_id"] for macro in macros} if isinstance(macros, list) else set()
        for source, _, _, raw in entries:
            location = f"Layer {number} {sources[source]}"
            if not raw:
                warnings.append(f"{location} has an empty override")
            for action in _decode_activators(raw):
                if action["type"] not in ACTIVATORS:
                    warnings.append(f"{location} has an unknown activator")
                check(location, action["target"])
        if isinstance(macros, list):
            for macro in macros:
                for step in macro["steps"]:
                    target = gpa6_macros.step_target(step) if type(step["event"]) is int else {"type": "unknown"}
                    if isinstance(target, str):
                        target = {"type": "btn_gamepad", "id": target}
                    check(f"Layer {number} macro {macro['macro_id']}", target)
        else:
            warnings.append(f"Layer {number} has unreadable macros")
        for side, zones in layer["trigger_zones"].items():
            for zone in zones:
                check(f"Layer {number} {side} trigger", zone["target"])
        for side, stick in layer["stick_zones"].items():
            for zone in stick["zones"] if stick else ():
                check(f"Layer {number} {side} stick", zone["target"])
    return warnings


def mapping_feature_config(blob, protocol_version, cfg_id=None):
    """Stage an edit using the connected controller's advertised mapping protocol."""
    if not supports_mapping_features(protocol_version):
        raise gpa6.ProtocolError("these mappings require Apex 6 mapping protocol 110")
    return MappingConfig(_writable_layout(blob, protocol_version), cfg_id)


def remap(blob, source, target, *, layer=0):
    if source not in BUTTONS or target not in (*BUTTONS, "default"):
        raise ValueError("unknown source or target button")
    config = MappingConfig(blob)
    config.set_activators(source, None if target == "default" else
                          [{"type": "simple", "target": target}], layer=layer)
    return bytes(config.blob)


def _decode_activators(raw):
    return [{"type": ACTIVATORS[raw[i]] if raw[i] < len(ACTIVATORS) else raw[i],
             "target": decode_target(raw[i + 1:i + 5])} for i in range(0, len(raw), 5)]


def _selected_layer(blob, layer):
    _integer(layer, 3, "layer")
    data, layers = _layers(blob)
    found = next((item for item in layers if item[0] == layer), None)
    if found is None:
        raise ValueError("selected mapping layer does not exist")
    return data, layers, found


def _encode_layer_target(data, layers, selected, target, *, previous=None):
    raw = encode_target(target, previous=previous)
    if raw[0] in (20, 21) and raw[1] not in [item[0] for item in layers]:
        raise ValueError("target mapping layer does not exist; create it first")
    if raw[0] == 30:
        _, header, position, _ = selected
        macro_ids = []
        for _ in range(struct.unpack_from("<H", data, header + 4)[0]):
            macro_ids.append(data[position])
            position += 6 + data[position + 4] * 7
        if macro_ids.count(raw[1]) != 1:
            raise ValueError("target macro must exist uniquely in the selected layer")
    return raw


def timing(blob, *, long_ms=None, double_ms=None):
    data, _ = _layers(blob)
    result = bytearray(data)
    for offset, value in ((12, long_ms), (14, double_ms)):
        if value is not None:
            if type(value) is not int or not 1 <= value <= 65535:
                raise ValueError("press timings must be integers in 1..65535 ms")
            struct.pack_into("<H", result, offset, value)
    return wrap_blob(result)


def _integer(value, maximum, name):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be an integer in 0..{maximum}")
    return value


def _point(value, maximum=255):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError("a curve point requires two coordinates")
    return tuple(_integer(v, maximum, "curve coordinate") for v in value)


def _kind(control, side):
    if control not in ("stick", "trigger") or side not in controls.SIDES:
        raise ValueError("response control must be stick/trigger and side left/right")
    return (1 if control == "stick" else 3) + controls.SIDES.index(side)


def _decode_curve(raw):
    if raw[4] > 2:
        raise gpa6.ProtocolError("unsupported response midpoint count")
    return {"start": tuple(raw[:2]), "end": tuple(raw[2:4]),
            "points": [tuple(raw[i:i + 2]) for i in range(5, 5 + raw[4] * 2, 2)]}


def _patch_curve(raw, *, start=None, end=None, points=None):
    result = bytearray(raw)
    if start is not None:
        result[:2] = _point(start)
    if end is not None:
        result[2:4] = _point(end)
    if points is not None:
        if not isinstance(points, (tuple, list)):
            raise ValueError("curve midpoints must be a sequence of coordinate pairs")
        points = list(points)
        if len(points) > 2:
            raise ValueError("a response curve supports at most two midpoints")
        result[4] = len(points)
        for index, point in enumerate(points):
            result[5 + index * 2:7 + index * 2] = _point(point)
        # Unused slots and reserved bytes belong to the original profile.
    curve = _decode_curve(result)
    nodes = [curve["start"], *curve["points"], curve["end"]]
    if any(a[0] > b[0] for a, b in zip(nodes, nodes[1:])):
        raise ValueError("response points must be ordered within the input window")
    return result


def _inactive_slots(blob):
    """Index unused slots by section and exact active bytes, even if sections move."""
    zones, slots = {}, {}
    data, _, extensions = _layout(blob, zone_sections=zones)
    v110 = mapping_header(data)["version"] == "1.10"
    for key, (start, stop) in zones.items():
        if key[1] == "stick" and data[start]:
            used = start + 3 + data[start + 2] * 7
            slots[key, bytes(data[start:used])] = slice(used, stop)
    for kind, start, stop in extensions:
        start += 2
        if kind == 5:
            try:
                start += gpa6_gyro.offsets(data[start:stop])[0]
            except gpa6.ProtocolError:
                continue  # Apex can retain an unrecognized, read-only gyro record.
        elif v110 and kind in (33, 34):
            start += 4 if kind == 33 else 2
        elif kind not in (1, 2, 3, 4) or stop - start != (12 if kind <= 2 else 11):
            continue
        used = start + 5 + data[start + 4] * 2
        # The two reserved bytes in a full curve are outside its midpoint slots.
        slots[kind, bytes(data[start:used])] = slice(used, start + 9)
    return data, slots


def _preview_bank(curve):
    """Nine interpolated display samples in the legacy UI's 50..150 scale.

    XMUL stores the points themselves, never this bank. This is a preview of
    their polyline, not a measurement of the firmware's response.
    """
    nodes = [curve["start"], *curve["points"], curve["end"]]
    if any(a[0] > b[0] for a, b in zip(nodes, nodes[1:])):
        return []
    values = []
    for index in range(controls.BANK_POINTS):
        x = 255 * index / (controls.BANK_POINTS - 1)
        y = nodes[0][1]
        for (x0, y0), (x1, y1) in zip(nodes, nodes[1:]):
            if x < x0:
                break
            if x >= x1:
                y = y1
            else:
                y = y0 + (y1 - y0) * (x - x0) / (x1 - x0)
                break
        values.append(50 + int(y * 100 / 255))
    return values


class MappingConfig:
    """An editable XMUL profile, with the legacy profile's UI-facing methods.

    ``blob``, ``cfg_id`` and ``copy()`` follow codecs.legacy.MappingConfig. The stick
    facade uses its percentages, preset IDs and 0..127 relative control points;
    trigger travel uses 0..255. ``response_curve``/``set_response_curve`` expose
    exact absolute 0..255 coordinates for richer Apex 6 editors. Activators use
    the shared native action model; their setters touch only the chosen entry.
    Zone setters touch only the selected control, side and layer's zone section.
    Macro methods share the existing delay/event conventions with native IDs,
    layers and playback modes. Response setters touch only the selected TLV.
    All setters are atomic.
    Submit native wire data through gpa6_config.edit_ram.
    """

    def __init__(self, blob, cfg_id=None):
        _layout(blob)
        self.blob = bytearray(blob)
        self.cfg_id = cfg_id

    def copy(self):
        return MappingConfig(self.blob, self.cfg_id)

    def restore_draft_layout(self, baseline, *, vader=False):
        """Recover unused slots and undo a migration when the draft returns to baseline."""
        expected = baseline.blob
        if self.blob == expected:
            return
        if mapping_header(self.blob)["version"] == "1.10" and mapping_header(expected)["version"] != "1.10":
            try:
                expected = upgrade_to_110(expected)
            except gpa6.ProtocolError:
                # A repaired draft can be writable even though its baseline cannot migrate.
                return
        original, old_slots = _inactive_slots(expected)
        data, slots = _inactive_slots(self.blob)
        result = bytearray(data)
        # Low-level setters retain unused bytes. Only the draft can tell
        # which midpoints or zones were temporarily added and removed.
        for key, region in slots.items():
            if key in old_slots:
                result[region] = original[old_slots[key]]
        if result != data:
            self.blob[:] = wrap_blob(result)
        if vader and len(self.blob) > len(expected):
            # On Vader, Off then On can materialize a missing full-strength grip.
            explicit = MappingConfig(expected)
            for side in controls.SIDES:
                if self.vibration_curve("grip", side)["present"]:
                    explicit._set_vibration_curve("grip", side, explicit=True)
            expected = explicit.blob
        if self.blob == expected:
            self.blob[:] = baseline.blob

    def layer_ids(self):
        return [layer[0] for layer in _layers(self.blob)[1]]

    def mapping_features(self):
        modules = {}
        _layout(self.blob, modules=modules)
        return modules

    def _module_record(self, kind, layer=None):
        data, layers, extensions = _layout(self.blob)
        if data[4] != 10:
            raise gpa6.ProtocolError("these mappings require XMUL 1.10")
        if layer is not None and layer not in [item[0] for item in layers]:
            raise ValueError("selected mapping layer does not exist")
        for typ, start, end in extensions:
            if typ == kind and (layer is None or data[start + 2] == layer):
                return data, start, end
        # Insert before the next known module or the end marker. Leave
        # opaque records and their relative order intact.
        start = next(start for typ, start, _ in extensions
                     if typ in (33, 34, 35, 255) and (typ > kind or
                         (typ == 35 and kind == 35 and data[start + 2] > layer)))
        return data, start, start

    def _store_module(self, record, kind, payload):
        data, start, end = record
        replacement = b"" if payload is None else bytes([kind, len(payload)]) + payload
        if data[start:end] != replacement:
            result = data[:start] + replacement + data[end:]
            _layout(result)
            self.blob[:] = wrap_blob(result)

    def set_motion_mapping(self, feature, changes, *, restore_from=None):
        """Patch a tilt or mouse module. An empty dict enables it, None removes it.

        When re-enabling, restore just this module from an earlier draft,
        including unused curve and activation slots.
        """
        if feature not in MOTION_MODULES:
            raise ValueError("unknown motion mapping")
        kind = MOTION_MODULES[feature]
        record = self._module_record(kind)
        if changes is None:
            self._store_module(record, kind, None)
            return
        tilt = feature == "tilt_stick"
        enums = ({"axis_x": (0, TILT_AXES), "axis_y": (1, TILT_AXES), "output": (2, TILT_OUTPUTS)}
                 if tilt else {"source": (0, MOUSE_SOURCES)})
        flags = {"invert_x": (3, 1), "invert_y": (3, 2)} if tilt else {"suspend_native_output": (1, 1)}
        fields = set(enums) | set(flags) | {"curve"}
        if tilt:
            fields.add("activation_slots")
        if not isinstance(changes, dict) or changes.keys() - fields:
            raise ValueError(f"unknown {feature} settings")
        data, start, end = record
        if tilt and start == end and self.motion()["target"] != controls.MOTION_OFF:
            raise ValueError("Turn off the existing gyro mapping before enabling tilt to stick.")
        if start == end and restore_from is not None:
            data, start, end = restore_from._module_record(kind)
        raw = bytearray(data[start + 2:end] if start != end else (_DEFAULT_TILT if tilt else _DEFAULT_MOUSE))
        for name, (offset, choices) in enums.items():
            if name in changes:
                if changes[name] not in choices:
                    raise ValueError(f"{name} must be one of {', '.join(choices)}")
                raw[offset] = choices.index(changes[name])
        for name, (offset, mask) in flags.items():
            if name in changes:
                if type(changes[name]) is not bool:
                    raise ValueError(f"{name} requires a boolean")
                raw[offset] = (raw[offset] & ~mask) | (mask if changes[name] else 0)
        if "curve" in changes:
            curve = changes["curve"]
            if not isinstance(curve, dict) or curve.keys() - {"start", "end", "points"}:
                raise ValueError("curve expects start, end and/or points")
            offset = 4 if tilt else 2
            raw[offset:offset + 9] = _patch_curve(raw[offset:offset + 9], **curve)
        if "activation_slots" in changes:
            slots = changes["activation_slots"]
            if slots is not None and (not isinstance(slots, (tuple, list)) or len(slots) > 2):
                raise ValueError("tilt accepts up to two activation buttons")
            raw[13:] = bytes([255 if slots is None else len(slots), 0, 255, 0, 255])
            for index, slot in enumerate(slots or ()):
                if (not isinstance(slot, dict) or slot.keys() != {"button", "activation"}
                        or slot["activation"] not in ("hold", "toggle") or slot["button"] not in gpa6_gyro.KEYS):
                    raise ValueError("tilt activation requires a controller button and hold or toggle")
                pos = 14 + index * 2
                raw[pos:pos + 2] = bytes([int(slot["activation"] == "toggle"), gpa6_gyro.KEYS[slot["button"]]])
        self._store_module(record, kind, raw)

    def set_zone_suspend(self, control, side, value, *, layer=0):
        """Set the per-layer native-output override. None restores the default."""
        _kind(control, side)
        _integer(layer, 3, "layer")
        if value is not None and type(value) is not bool:
            raise ValueError("zone suppression expects True, False or None")
        record = self._module_record(35, layer)
        data, start, end = record
        raw = bytearray(data[start + 2:end] if start != end else (layer, 0, 0))
        mask = 1 << ZONE_CONTROLS.index(f"{control}_{side}")
        raw[1] = (raw[1] & ~mask) | (mask if value is not None else 0)
        raw[2] = (raw[2] & ~mask) | (mask if value else 0)
        self._store_module(record, 35, raw if raw[1] else None)

    def _motion_record(self):
        data, _, extensions = _layout(self.blob)
        matches = [(a, b) for kind, a, b in extensions if kind == 5]
        if len(matches) > 1:
            raise gpa6.ProtocolError("ambiguous duplicate gyro extension")
        raw = data[matches[0][0] + 2:matches[0][1]] if matches else gpa6_gyro.DEFAULT
        gpa6_gyro.offsets(raw)
        return raw, matches

    def _store_motion(self, raw):
        old, matches = self._motion_record()
        if raw == old:
            return
        gpa6_gyro.offsets(raw)
        data, _, extensions = _layout(self.blob)
        if matches:
            start, stop = matches[0]
        else:
            start = stop = next((a for kind, a, _ in extensions
                                 if kind in (6, 7, 8, 9, 32, 255)), len(data))
        replacement = bytes([5, 24]) + raw + (b"" if extensions else b"\xff\0")
        self.blob[:] = wrap_blob(data[:start] + replacement + data[stop:])

    def motion(self):
        """Shared target/enable-type IDs and key names, with native gyro fields.

        Four native activation slots are reported; the web exposes the first
        two. Mixed activation types return enable_type=None. Legacy sensitivity,
        dead_zone and use_mode have no equivalent here and are not fabricated.
        This configuration is profile-wide, not a Shift-layer setting.
        """
        raw, matches = self._motion_record()
        return {**gpa6_gyro.decode(raw), "present": bool(matches)}

    def set_motion(self, target=None, enable_type=None, keys=None, *,
                   invert_x=None, invert_y=None, mouse_window_radius=None):
        """Edit the web gyro controls atomically; None preserves a field.

        Target changes use the web's first-use curve defaults (stick end 145,255;
        mouse end 255,51). Same target/off keeps the curve and axes. Switching
        to the right stick retains horizontal Roll (imu_z) when configured.
        The browser's separate per-target curve cache is not stored on the pad.
        keys is a primary key or a (primary, optional secondary) pair; slots 3/4
        survive. enable_type applies to every active slot, matching the web.
        """
        raw, _ = self._motion_record()
        result = bytearray(raw)
        curve, flags = gpa6_gyro.offsets(raw)
        if target is not None:
            target = gpa6_gyro.target_id(target)
            if target != raw[flags + 1] and target != controls.MOTION_OFF:
                if "tilt_stick" in self.mapping_features():
                    raise ValueError("Turn off tilt to stick before choosing a gyro target.")
                end = (255, 51) if target == controls.MOTION_MOUSE else (145, 255)
                result[curve:curve + 11] = _patch_curve(raw[curve:curve + 11], start=(0, 0), end=end, points=[])
                roll = target == controls.MOTION_RIGHT_STICK and raw[flags + 10] == 3
                result[flags + 10:flags + 12] = bytes([3 if roll else 1, 2])
            result[flags + 1] = target
        if keys is not None:
            if isinstance(keys, (str, int)):
                keys = (keys, None)
            if not isinstance(keys, (tuple, list)) or len(keys) != 2:
                raise ValueError("gyro keys require a primary and optional secondary key")
            first, second = map(gpa6_gyro.key_id, keys)
            if first == 255:
                raise ValueError("a primary gyro activation key is required")
            if result[flags + 3] == 255:
                result[flags + 2] = 0
            result[flags + 3] = first
            if second != 255:
                result[flags + 4] = result[flags + 2]
            result[flags + 5] = second
        if enable_type is not None:
            activation = gpa6_gyro.activation_id(enable_type)
            for p in range(flags + 2, flags + 10, 2):
                if result[p + 1] != 255:
                    result[p] = activation
        for bit, value in ((1, invert_x), (2, invert_y)):
            if value is not None:
                if type(value) is not bool:
                    raise ValueError("gyro inversion flags must be boolean")
                result[flags] = (result[flags] & ~bit) | (bit if value else 0)
        if mouse_window_radius is not None:
            result[flags + 12] = _integer(mouse_window_radius, 255, "mouse window radius")
        self._store_motion(result)

    def motion_curve(self):
        """Native absolute 0..255 curve, using the shared response-curve shape."""
        raw, _ = self._motion_record()
        curve, _ = gpa6_gyro.offsets(raw)
        return _decode_curve(raw[curve:curve + 11])

    def set_motion_curve(self, *, start=None, end=None, points=None):
        """Edit native curve endpoints/midpoints; points=[] clears midpoints."""
        raw, _ = self._motion_record()
        if start is None and end is None and points is None:
            return
        curve, _ = gpa6_gyro.offsets(raw)
        result = bytearray(raw)
        result[curve:curve + 11] = _patch_curve(raw[curve:curve + 11], start=start, end=end, points=points)
        self._store_motion(result)

    @property
    def macro_limits(self):
        """Native limits: slots per layer, steps per macro, millisecond timing."""
        return gpa6_macros.LIMITS

    def _macro_layout(self, layer):
        _integer(layer, 3, "layer")
        sections = {}
        data, layers, extensions = _layout(self.blob, macro_sections=sections)
        selected = next((item for item in layers if item[0] == layer), None)
        if selected is None:
            raise ValueError("selected mapping layer does not exist")
        records = sections[layer]
        ids = [item[0] for item in records]
        if len(ids) != len(set(ids)):
            raise gpa6.ProtocolError("duplicate macro IDs in selected layer")
        return data, selected, records, extensions

    def macros(self, *, layer=0):
        """Definitions in storage order, using delay/event/key-or-target steps.

        Unlike legacy macros, these are identified by macro_id, not a source
        button. Bind definitions with set_activators or a zone target. Native
        playback modes are strings; legacy numeric playback modes do not apply.
        """
        data, _, records, extensions = self._macro_layout(layer)
        _, _, names = gpa6_macros.names(data, extensions)
        labels = {(a, b): raw.decode("utf-8", errors="replace") for a, b, raw in names}
        return [gpa6_macros.decode_record(data[start:end], labels.get((layer, macro_id)))
                for macro_id, start, end in records]

    def macro(self, macro_id, *, layer=0):
        _integer(macro_id, 255, "macro ID")
        return next((item for item in self.macros(layer=layer) if item["macro_id"] == macro_id), None)

    def set_macro(self, macro_id, steps=None, macro_type=None, interval=None, name=None, *, layer=0,
                  press_limits=False, copy_of=None):
        """Create/update one definition atomically; None preserves each field.

        New definitions default to press_once, zero interval and no steps.
        Empty steps clear the body; an empty name clears its v1.9 label.
        copy_of duplicates a timeline in this layer, including reserved bytes.
        Mode, interval and name can be overridden on the copy.
        Existing bindings and every unselected macro remain byte-exact.
        """
        _integer(macro_id, 255, "macro ID")
        data, selected, records, _ = self._macro_layout(layer)
        old = next((item for item in records if item[0] == macro_id), None)
        if old is None and len(records) >= self.macro_limits.slots:
            raise ValueError(f"all {self.macro_limits.slots} macro slots in this layer are taken")
        if macro_type is not None and macro_type not in gpa6_macros.MODES:
            raise ValueError("unsupported native macro playback mode")
        if interval is not None:
            _integer(interval, self.macro_limits.interval_max, "macro interval")
        source = old
        if copy_of is not None:
            _integer(copy_of, 255, "source macro ID")
            if old:
                raise ValueError("copy destination macro already exists")
            if steps is not None:
                raise ValueError("cannot replace steps while copying a macro")
            source = next((item for item in records if item[0] == copy_of), None)
            if source is None:
                raise ValueError("source macro does not exist in this layer")
            original = self.macro(copy_of, layer=layer)
            if name is None:
                name = original["name"]
            if macro_type == original["type"]:
                macro_type = None
        raw = data[source[1]:source[2]] if source else None
        if source is None or steps is not None or macro_type is not None:
            previous = gpa6_macros.decode_record(raw) if raw else None
            mode = macro_type if macro_type is not None else previous["type"] if previous else "press_once"
            gap = interval if interval is not None else previous["interval"] if previous else 0
            body = steps if steps is not None else previous["steps"] if previous else []
            encode = gpa6_macros.encode_stored_record if press_limits and source else gpa6_macros.encode_record
            replacement = encode(macro_id, body, mode, gap, previous=raw, press_limits=press_limits)
        else:
            replacement = bytearray(raw)
            if copy_of is not None:
                # Space Station can end a recording at the step limit with
                # unmatched events. A copy keeps that stored timeline intact.
                gpa6_macros.validate_stored_record(original)
                replacement[0] = macro_id
            if interval is not None:
                struct.pack_into("<H", replacement, 2, interval)
        start, end = old[1:] if old else ((records[-1][2] if records else selected[2]),) * 2
        result = bytearray(data[:start] + replacement + data[end:])
        if old is None:
            struct.pack_into("<H", result, selected[1] + 4, len(records) + 1)
        if name is not None:
            result = gpa6_macros.patch_name(result, _layout(result)[2], layer, macro_id, name)
        _layout(result)
        if result != data:
            self.blob[:] = wrap_blob(result)

    def clear_macro(self, macro_id, *, layer=0):
        """Delete a definition and its same-layer button/zone references.

        Remove only matching activators/zones; retain unrelated actions and
        reserved bytes. Nested macro references are refused rather than broken.
        """
        _integer(macro_id, 255, "macro ID")
        data, selected, records, _ = self._macro_layout(layer)
        old = next((item for item in records if item[0] == macro_id), None)
        if old is None:
            return
        def references(raw):
            return raw[:2] == bytes([30, macro_id])
        for other_id, start, end in records:
            if other_id != macro_id and any(references(data[p + 1:p + 5]) for p in range(start + 6, end, 7)):
                raise ValueError("macro is referenced by another macro; edit that definition first")
        edits = [(old[1], old[2], b"")]
        removed_entries = 0
        for _, start, end, actions in selected[3]:
            kept = [actions[p:p + 5] for p in range(0, len(actions), 5) if not references(actions[p + 1:p + 5])]
            if len(kept) == len(actions) // 5:
                continue
            if kept:
                replacement = bytes([data[start], len(kept)]) + data[start + 2:start + 4] + b"".join(kept)
            else:
                replacement = b""
                removed_entries += 1
            edits.append((start, end, replacement))
        zones = {}
        _layout(data, zone_sections=zones)
        for (zone_layer, kind, _), (start, end) in zones.items():
            if zone_layer != layer or not data[start]:
                continue
            prefix, size, target_at = (2, 6, 2) if kind == "trigger" else (3, 7, 3)
            count = data[start + prefix - 1]
            active = [data[p:p + size] for p in range(start + prefix, start + prefix + count * size, size)]
            kept = [record for record in active if not references(record[target_at:target_at + 4])]
            if len(kept) == count:
                continue
            if not kept:
                replacement = b"\0"
            else:
                replacement = bytearray(data[start:end])
                replacement[prefix - 1] = len(kept)
                replacement[prefix:prefix + len(kept) * size] = b"".join(kept)
                if kind == "trigger":
                    del replacement[prefix + len(kept) * size:]
            edits.append((start, end, replacement))
        result = bytearray(data)
        for start, end, replacement in sorted(edits, reverse=True):
            result[start:end] = replacement
        struct.pack_into("<H", result, selected[1] + 2, len(selected[3]) - removed_entries)
        struct.pack_into("<H", result, selected[1] + 4, len(records) - 1)
        result = gpa6_macros.patch_name(result, _layout(result)[2], layer, macro_id, "")
        self.blob[:] = wrap_blob(result)

    def set_macros(self, macros, *, layer=0):
        """Replace a layer's definition list atomically using shared macro fields.

        Removing a definition also removes its bindings, as in clear_macro.
        Other layers, mappings, zones and extensions remain intact.
        """
        if not isinstance(macros, (list, tuple)) or len(macros) > self.macro_limits.slots:
            raise ValueError(f"a layer supports at most {self.macro_limits.slots} macros")
        ids = []
        for macro in macros:
            if (not isinstance(macro, dict) or "macro_id" not in macro
                    or set(macro) - {"macro_id", "steps", "type", "interval", "name"}):
                raise ValueError("invalid macro definition fields")
            ids.append(_integer(macro["macro_id"], 255, "macro ID"))
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate macro IDs")
        candidate = self.copy()
        for item in self.macros(layer=layer):
            if item["macro_id"] not in ids:
                candidate.clear_macro(item["macro_id"], layer=layer)
        for item in macros:
            previous = candidate.macro(item["macro_id"], layer=layer)
            # List-based UI edits often resubmit the decoded record. Only
            # changed fields should be rebuilt, especially opaque body/name data.
            changes = {key: value for key, value in item.items() if key != "macro_id"
                       and (previous is None or value != previous[key])}
            candidate.set_macro(item["macro_id"], changes.get("steps"), changes.get("type"),
                                changes.get("interval"), changes.get("name"), layer=layer)
        data, selected, records, _ = candidate._macro_layout(layer)
        by_id = {macro_id: data[start:end] for macro_id, start, end in records}
        start = selected[2]
        end = records[-1][2] if records else start
        result = data[:start] + b"".join(by_id[macro_id] for macro_id in ids) + data[end:]
        if result != unwrap_blob(self.blob, b"XMUL"):
            self.blob[:] = wrap_blob(result)

    def ensure_layer(self, layer):
        """Append an empty layer if absent, preserving all existing sections."""
        _integer(layer, 3, "layer")
        data, layers, extensions = _layout(self.blob)
        if layer in [item[0] for item in layers]:
            return
        position = extensions[0][1] if extensions else len(data)
        # Eight-byte header, then four absent zone sections; no maps or macros.
        new_ids = range(len(layers), layer + 1) if data[4] == 10 else (layer,)
        headers = b"".join(bytes([layer_id]) + bytes(11) for layer_id in new_ids)
        result = bytearray(data[:position] + headers + data[position:])
        result[24] += len(new_ids)
        _layout(result)
        self.blob[:] = wrap_blob(result)

    def activators(self, source, *, layer=0):
        """Explicit activators, or None when the source has no override.

        An empty list represents a present entry with no actions. Unknown types
        remain inspectable; replacing that source is an explicit operation.
        """
        if source not in BUTTONS:
            raise ValueError("unknown source button")
        _, _, (_, _, _, entries) = _selected_layer(self.blob, layer)
        entry = next((entry for entry in entries if entry[0] == BUTTONS[source]), None)
        return _decode_activators(entry[3]) if entry else None

    def set_activators(self, source, activators, *, layer=0):
        """Atomically replace up to five actions; None removes the override.

        Target dictionaries use gpa6_actions' shared native action model. Layer
        and macro references must already exist. No other mapping is rewritten.
        """
        if source not in BUTTONS:
            raise ValueError("unknown source button")
        if activators is not None and (not isinstance(activators, (list, tuple)) or len(activators) > 5):
            raise ValueError("a button supports at most five activators")
        data, layers, selected = _selected_layer(self.blob, layer)
        _, header, end, entries = selected
        source_id = BUTTONS[source]
        old = next((entry for entry in entries if entry[0] == source_id), None)
        records = bytearray()
        for index, action in enumerate(activators or ()):
            if (not isinstance(action, dict) or set(action) != {"type", "target"}
                    or action["type"] not in ACTIVATORS):
                raise ValueError("an activator requires a supported type and target")
            previous = old[3][index * 5 + 1:index * 5 + 5] if old else None
            target = _encode_layer_target(data, layers, selected, action["target"], previous=previous)
            records.extend(bytes([ACTIVATORS.index(action["type"])]) + target)
        if activators is None:
            replacement = b""
        else:
            reserved = data[old[1] + 2:old[1] + 4] if old else b"\0\0"
            replacement = bytes([source_id, len(activators)]) + reserved + records
        start, stop = (old[1], old[2]) if old else (end, end)
        if data[start:stop] == replacement:
            return
        result = bytearray(data[:start] + replacement + data[stop:])
        struct.pack_into("<H", result, header + 2, len(entries) - bool(old) + (activators is not None))
        _layout(result)
        self.blob[:] = wrap_blob(result)

    def _zone_section(self, control, side, layer):
        if control not in ("trigger", "stick") or side not in controls.SIDES:
            raise ValueError("zone control must be trigger/stick and side left/right")
        _integer(layer, 3, "layer")
        sections = {}
        data, layers, _ = _layout(self.blob, zone_sections=sections)
        selected = next((item for item in layers if item[0] == layer), None)
        if selected is None:
            raise ValueError("selected mapping layer does not exist")
        start, stop = sections[(layer, control, side)]
        return data, layers, selected, start, stop

    def trigger_zones(self, side, *, layer=0):
        """Explicit travel zones in native 0..255 units; [] when absent."""
        data, _, _, start, stop = self._zone_section("trigger", side, layer)
        raw = data[start:stop]
        return [] if not raw[0] else [
            {"start": raw[i], "stop": raw[i + 1], "target": decode_target(raw[i + 2:i + 6])}
            for i in range(2, len(raw), 6)]

    def stick_zones(self, side, *, layer=0):
        """Angle mode and active radius/direction zones, or None when absent.

        Unused records remain in the blob and are never exposed as active zones.
        Unknown directions and targets can be inspected without rewriting them.
        """
        data, _, _, start, stop = self._zone_section("stick", side, layer)
        raw = data[start:stop]
        if not raw[0]:
            return None
        return {"angle_mode": ANGLE_MODES[raw[1]], "zones": [
            {"start": raw[i], "stop": raw[i + 1],
             "dir": DIRECTIONS[raw[i + 2]] if raw[i + 2] < len(DIRECTIONS) else raw[i + 2],
             "target": decode_target(raw[i + 3:i + 7])}
            for i in range(3, 3 + raw[2] * 7, 7)]}

    def set_trigger_zones(self, side, zones, *, layer=0):
        """Replace up to four travel zones. [] removes the selected section."""
        self._set_zones("trigger", side, zones, layer=layer)

    def set_stick_zones(self, side, zones=None, *, angle_mode=None, layer=0):
        """Replace up to eight zones and/or change their shared angle mode.

        None preserves zones; [] removes the section. An omitted angle mode
        preserves it, or defaults to 4way for a new section. A mode-only edit
        needs an existing section and preserves every zone/target/padding byte.
        """
        self._set_zones("stick", side, zones, angle_mode=angle_mode, layer=layer)

    def _set_zones(self, control, side, zones, *, angle_mode=None, layer=0):
        data, layers, selected, start, stop = self._zone_section(control, side, layer)
        raw = data[start:stop]
        stick = control == "stick"
        if angle_mode is not None and angle_mode not in ANGLE_MODES:
            raise ValueError("unknown stick angle mode")
        if zones is None:
            if not stick:
                raise ValueError("trigger zones must be a sequence; use [] to clear")
            if angle_mode is None:
                return
            if not raw[0]:
                raise ValueError("create stick zones before changing their angle mode")
            replacement = bytearray(raw)
            replacement[1] = ANGLE_MODES.index(angle_mode)
        else:
            maximum = 8 if stick else 4
            if not isinstance(zones, (list, tuple)) or len(zones) > maximum:
                raise ValueError(f"{control} zones must be a sequence of at most {maximum} entries")
            if not zones:
                if angle_mode is not None:
                    raise ValueError("cannot set angle mode while clearing stick zones")
                replacement = b"\0"
            else:
                header_size, stride = (3, 7) if stick else (2, 6)
                if stick:
                    replacement = bytearray(raw if raw[0] else bytes(3 + 8 * 7))
                    mode = ANGLE_MODES.index(angle_mode) if angle_mode is not None else (raw[1] if raw[0] else 0)
                    replacement[:3] = bytes([1, mode, len(zones)])
                else:
                    replacement = bytearray([1, len(zones)]) + bytearray(len(zones) * 6)
                for index, zone in enumerate(zones):
                    fields = {"start", "stop", "target", "dir"} if stick else {"start", "stop", "target"}
                    if not isinstance(zone, dict) or set(zone) != fields:
                        raise ValueError("zone requires start, stop, target" + (" and dir" if stick else ""))
                    low = _integer(zone["start"], 255, "zone start")
                    high = _integer(zone["stop"], 255, "zone stop")
                    if low > high:
                        raise ValueError("zone start must not exceed stop")
                    prefix = bytes([low, high])
                    if stick:
                        if zone["dir"] not in DIRECTIONS:
                            raise ValueError("unknown stick zone direction")
                        prefix += bytes([DIRECTIONS.index(zone["dir"])])
                    offset = header_size + index * stride
                    previous = raw[offset + len(prefix):offset + stride] if raw[0] else None
                    target = _encode_layer_target(data, layers, selected, zone["target"], previous=previous)
                    replacement[offset:offset + stride] = prefix + target
        if data[start:stop] == replacement:
            return
        result = data[:start] + replacement + data[stop:]
        _layout(result)
        self.blob[:] = wrap_blob(result)

    def _response(self, control, side):
        kind = _kind(control, side)
        data, _, extensions = _layout(self.blob)
        matches = [(start, stop) for key, start, stop in extensions if key == kind]
        if len(matches) > 1:
            raise gpa6.ProtocolError("ambiguous duplicate response extension")
        if matches:
            start, stop = matches[0]
            raw = data[start + 2:stop]
            if len(raw) != (12 if control == "stick" else 11):
                raise gpa6.ProtocolError("unsupported response extension length")
        else:
            # Same absent-extension defaults as the vendor editor. An ordinary
            # read or an empty setter does not materialize these defaults.
            raw = bytes([0, 0, 255, 255, 0, 0, 0, 0, 0, 0, 0])
            if control == "stick":
                raw += b"\x04"
        _decode_curve(raw)
        return raw, bool(matches)

    def _store_response(self, control, side, raw):
        old, present = self._response(control, side)
        if raw == old:
            return
        kind = _kind(control, side)
        data, _, extensions = _layout(self.blob)
        if present:
            _, start, stop = next(item for item in extensions if item[0] == kind)
        else:
            start = stop = next((offset for key, offset, _ in extensions
                                if key > kind and key in (*range(1, 10), 32, 255)), len(data))
        replacement = bytes([kind, len(raw)]) + raw
        if not extensions:
            replacement += b"\xff\0"
        self.blob[:] = wrap_blob(data[:start] + replacement + data[stop:])

    def _vibration_record(self, control, side):
        if control not in ("grip", "trigger") or side not in controls.SIDES:
            raise ValueError("vibration control must be grip/trigger and side left/right")
        kind = (8 if control == "grip" else 6) + controls.SIDES.index(side)
        data, _, records = _layout(self.blob)
        matches = [(start, stop) for key, start, stop in records if key == kind]
        if len(matches) > 1:
            raise gpa6.ProtocolError("ambiguous duplicate vibration extension")
        raw = (data[matches[0][0] + 2:matches[0][1]] if matches else
               bytes([1 if control == "grip" else 0, 0, 0, 255, 255, 0, 0, 0, 0, 0, 0, 0]))
        if len(raw) != 12:
            raise gpa6.ProtocolError("unsupported vibration extension length")
        _decode_curve(raw[1:])
        return kind, raw, matches

    def vibration_curve(self, control, side):
        """Native vibration data; trigger enable lives separately in motor RAM.

        This is a codec view, not an additional freeform configuration control.
        The public haptics editor offers only the vendor's five strength levels.
        """
        _, raw, matches = self._vibration_record(control, side)
        return {"curve": _decode_curve(raw[1:]), "present": bool(matches),
                **({"enabled": bool(raw[0] & 1)} if control == "grip" else {})}

    def reset_vibration_curve(self, control, side, original):
        """Undo one strength edit, including an originally absent extension."""
        kind, _, matches = self._vibration_record(control, side)
        if matches:
            _, raw, stored = original._vibration_record(control, side)
            data = unwrap_blob(self.blob, b"XMUL")
            start, stop = matches[0]
            record = bytes([kind, len(raw)]) + raw if stored else b""
            self.blob[:] = wrap_blob(data[:start] + record + data[stop:])

    def _set_vibration_curve(self, control, side, *, enabled=None, explicit=False, **curve):
        kind, raw, matches = self._vibration_record(control, side)
        result = bytearray(raw[:1]) + _patch_curve(raw[1:], **curve)
        if enabled is not None:
            if control != "grip" or type(enabled) is not bool:
                raise ValueError("only grip curves carry a boolean enable flag")
            result[0] = (result[0] & ~1) | int(enabled)
        if result == raw and (matches or not explicit):
            return
        data, _, records = _layout(self.blob)
        if matches:
            start, stop = matches[0]
        else:
            start = stop = next((start for key, start, _ in records
                                if key > kind and key in (*range(1, 10), 32, 255)), len(data))
        replacement = bytes([kind, 12]) + result + (b"" if records else b"\xff\0")
        self.blob[:] = wrap_blob(data[:start] + replacement + data[stop:])

    def response_curve(self, control, side):
        raw, _ = self._response(control, side)
        return _decode_curve(raw)

    def set_response_curve(self, control, side, *, start=None, end=None, points=None):
        """Edit exact endpoints and zero, one or two absolute 0..255 midpoints.

        None preserves a field; points=[] explicitly clears active midpoints.
        Equal inputs within a wider window represent a step. Both measured
        engines bypass a collapsed window. Output need not be monotonic.
        """
        raw, _ = self._response(control, side)
        if start is not None or end is not None or points is not None:
            self._store_response(control, side, _patch_curve(raw, start=start, end=end, points=points))

    def stick(self, side):
        raw, present = self._response("stick", side)
        curve = _decode_curve(raw)
        start, end, points = curve["start"], curve["end"], curve["points"]
        span = end[0] - start[0]
        relative = [(round((x - start[0]) * 127 / span) if span > 0 else 0,
                     round(y * 127 / 255)) for x, y in points]
        kind = controls.CURVE_CUSTOM
        if start == (0, 0) and end == (255, 255):
            if all(x == y for x, y in points):
                kind = controls.CURVE_DEFAULT
            else:
                for preset, nodes in controls.STICK_PRESETS.items():
                    if nodes is not None and list(nodes) == relative:
                        kind = preset
                        break
        return {"type": kind, "center": round(start[0] * 100 / 255),
                "edge": round((255 - end[0]) * 100 / 255), "is_stick": True,
                "point1": relative[0] if relative else (63, 63),
                "point2": relative[1] if len(relative) > 1 else (127, 127),
                "end": 127, "circular": bool(raw[11] & 4),
                "invert_x": bool(raw[11] & 1), "invert_y": bool(raw[11] & 2),
                "bank": _preview_bank(curve), "bank_is_preview": True,
                "curve": curve, "present": present}

    def set_stick(self, side, curve_type=None, center=None, edge=None,
                  point1=None, point2=None, circular=None, *, invert_x=None, invert_y=None):
        raw, _ = self._response("stick", side)
        result = bytearray(raw)
        for mask, value in ((1, invert_x), (2, invert_y), (4, circular)):
            if value is not None:
                if type(value) is not bool:
                    raise ValueError("stick flags must be boolean")
                result[11] = (result[11] | mask) if value else (result[11] & ~mask)
        curve = _decode_curve(raw)
        start, end, points = curve["start"], curve["end"], curve["points"]
        if curve_type is not None:
            _integer(curve_type, controls.CURVE_CUSTOM, "curve preset")
            if curve_type != controls.CURVE_CUSTOM:
                start, end = (0, 0), (255, 255)
                points = ([] if curve_type == controls.CURVE_DEFAULT else
                          [tuple(round(v * 255 / 127) for v in p)
                           for p in controls.STICK_PRESETS[curve_type]])
        old_start, old_end = start, end
        if center is not None:
            _integer(center, 100, "center")
        if edge is not None:
            end = (255 - round(_integer(edge, 100, "edge") * 255 / 100), end[1])
        if center is not None and edge is not None and center + edge > 100:
            raise ValueError("center and edge cannot use more than 100 percent of travel")
        if center is not None:
            start = (min(round(center * 255 / 100), end[0]), start[1])
        if edge is not None:
            end = (max(end[0], start[0]), end[1])
        span = end[0] - start[0]
        old_span = old_end[0] - old_start[0]
        if (start, end) != (old_start, old_end):
            points = [(start[0] + round((x - old_start[0]) * span / old_span)
                       if old_span > 0 else start[0], y) for x, y in points]
        if point1 is not None or point2 is not None:
            while len(points) < 2:
                x, y = controls.STICK_PRESETS[controls.CURVE_DEFAULT][len(points)]
                points.append((start[0] + round(x * span / 127), round(y * 255 / 127)))
            for index, value in enumerate((point1, point2)):
                if value is not None:
                    x, y = _point(value, 127)
                    points[index] = (start[0] + round(x * span / 127), round(y * 255 / 127))
        if (start, end, points) != (curve["start"], curve["end"], curve["points"]):
            result = _patch_curve(result, start=start, end=end, points=points)
        self._store_response("stick", side, result)

    def trigger_curve(self, side):
        raw, present = self._response("trigger", side)
        curve = _decode_curve(raw)
        points = curve["points"]
        linear = curve["start"] == (0, 0) and curve["end"] == (255, 255) and all(x == y for x, y in points)
        return {"type": controls.CURVE_DEFAULT if linear else controls.CURVE_CUSTOM,
                "zero": curve["start"][0], "end": curve["end"][0],
                "point1": points[0] if points else curve["start"],
                "point2": points[1] if len(points) > 1 else curve["end"],
                "curve": curve, "present": present}

    def set_trigger_curve(self, side, zero=None, end=None, mirror_points=True):
        """Move the 0..255 travel window, using the legacy setter convention.

        The default produces a linear window. mirror_points=False preserves
        the native output endpoints/midpoints (and refuses stranded points).
        Use set_response_curve for an explicit nonlinear response.
        """
        raw, _ = self._response("trigger", side)
        if type(mirror_points) is not bool:
            raise ValueError("mirror_points must be boolean")
        if zero is None and end is None:
            return
        curve = _decode_curve(raw)
        low = curve["start"][0] if zero is None else _integer(zero, 255, "zero")
        high = curve["end"][0] if end is None else _integer(end, 255, "end")
        low, high = sorted((low, high))
        if (low, high) == (curve["start"][0], curve["end"][0]):
            return
        self._store_response("trigger", side, _patch_curve(raw,
            start=(low, 0 if mirror_points else curve["start"][1]),
            end=(high, 255 if mirror_points else curve["end"][1]),
            points=[] if mirror_points else None))
