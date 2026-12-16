# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Lossless XMUL v1.8 through v1.10 mappings, macros, zones, gyro and response curves.

Edits touch the selected activator, macro, gyro, timing, response or zone section,
or append an empty layer. Macro deletion also removes its bindings. Other
sections, metadata and reserved bytes keep their exact bytes.
"""
import struct

from ...domain import controls
from . import curves, gyro, layout
from . import macros as macro_codec
from .actions import ACTIVATORS, BUTTONS, decode_activators, decode_target, encode_target, preserve_reserved
from .blocks import unwrap_blob
from .layout import (
    ANGLE_MODES, DIRECTIONS, MOTION_MODULES, MOUSE_SOURCES, TILT_AXES, TILT_OUTPUTS, ZONE_CONTROLS,
)
from .rules import APEX
from .wire import ProtocolError


_LINEAR = bytes([0, 0, 255, 255, 0, 0, 0, 0, 0])
# Start with Flydigi's X/Z curve and firmware-default activation (255).
# A zero button count explicitly disables tilt on both measured engines.
_DEFAULT_TILT = bytes([0, 2, 0, 0, 13, 0, 135, 255, 0, 0, 0, 0, 0, 255, 0, 255, 0, 255])
_DEFAULT_MOUSE = bytes([1, 0]) + _LINEAR


def remap(blob, source, target, *, layer=0):
    if source not in BUTTONS or target not in (*BUTTONS, "default"):
        raise ValueError("unknown source or target button")
    config = MappingConfig(blob)
    config.set_activators(source, None if target == "default" else
                          [{"type": "simple", "target": target}], layer=layer)
    return bytes(config.blob)


def _encode_layer_target(parsed: layout.Layout, layer, target):
    raw = encode_target(target)
    if raw[0] in (20, 21) and raw[1] not in [item.number for item in parsed.layers]:
        raise ValueError("target mapping layer does not exist; create it first")
    if raw[0] == 30:
        macro_ids = [record.kind for record in parsed.macros[layer]]
        if macro_ids.count(raw[1]) != 1:
            raise ValueError("target macro must exist uniquely in the selected layer")
    return raw


def timing(blob, *, long_ms=None, double_ms=None):
    data = layout.parse(blob).data
    result = bytearray(data)
    for offset, value in ((12, long_ms), (14, double_ms)):
        if value is not None:
            if type(value) is not int or not 1 <= value <= 65535:
                raise ValueError("press timings must be integers in 1..65535 ms")
            struct.pack_into("<H", result, offset, value)
    return layout.pack(result)


class MappingConfig:
    """An editable XMUL profile, with the legacy profile's UI-facing methods.

    ``blob``, ``cfg_id`` and ``copy()`` follow codecs.legacy.MappingConfig. The stick
    facade uses its percentages, preset IDs and 0..127 relative control points;
    trigger travel uses 0..255. ``response_curve``/``set_response_curve`` expose
    exact absolute 0..255 coordinates for richer Apex 6 editors. Activators use
    the shared GPA6 action model; their setters touch only the chosen entry.
    Zone setters touch only the selected control, side and layer's zone section.
    Macro methods share the existing delay/event conventions with GPA6 IDs,
    layers and playback modes. Response setters touch only the selected TLV.
    All setters are atomic.
    """

    def __init__(self, blob, cfg_id=None):
        layout.parse(blob)
        self.blob = bytearray(blob)
        self.cfg_id = cfg_id

    def copy(self):
        return MappingConfig(self.blob, self.cfg_id)

    def layer_ids(self):
        return [layer.number for layer in layout.parse(self.blob).layers]

    def mapping_features(self):
        return layout.parse(self.blob).modules()

    def _module_record(self, kind, layer=None):
        parsed = layout.parse(self.blob)
        data, layers, extensions = parsed.data, parsed.layers, parsed.extensions
        if data[4] != 10:
            raise ProtocolError("these mappings require XMUL 1.10")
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
            self.blob[:] = layout.pack(result)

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
            raw[offset:offset + 9] = curves.patch_curve(raw[offset:offset + 9], **curve)
        if "activation_slots" in changes:
            slots = changes["activation_slots"]
            if slots is not None and (not isinstance(slots, (tuple, list)) or len(slots) > 2):
                raise ValueError("tilt accepts up to two activation buttons")
            raw[13:] = bytes([255 if slots is None else len(slots), 0, 255, 0, 255])
            for index, slot in enumerate(slots or ()):
                if (not isinstance(slot, dict) or slot.keys() != {"button", "activation"}
                        or slot["activation"] not in ("hold", "toggle") or slot["button"] not in gyro.KEYS):
                    raise ValueError("tilt activation requires a controller button and hold or toggle")
                pos = 14 + index * 2
                raw[pos:pos + 2] = bytes([int(slot["activation"] == "toggle"), gyro.KEYS[slot["button"]]])
        self._store_module(record, kind, raw)

    def set_zone_suspend(self, control, side, value, *, layer=0):
        """Set the per-layer native-output override. None restores the default."""
        curves.kind(control, side)
        curves.integer(layer, 3, "layer")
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
        parsed = layout.parse(self.blob)
        data, extensions = parsed.data, parsed.extensions
        matches = [(a, b) for kind, a, b in extensions if kind == 5]
        if len(matches) > 1:
            raise ProtocolError("ambiguous duplicate gyro extension")
        raw = data[matches[0][0] + 2:matches[0][1]] if matches else gyro.DEFAULT
        gyro.offsets(raw)
        return raw, matches

    def _store_motion(self, raw):
        old, matches = self._motion_record()
        if raw == old:
            return
        gyro.offsets(raw)
        parsed = layout.parse(self.blob)
        data, extensions = parsed.data, parsed.extensions
        if matches:
            start, stop = matches[0]
        else:
            start = stop = next((a for kind, a, _ in extensions
                                 if kind in (6, 7, 8, 9, 32, 255)), len(data))
        replacement = bytes([5, 24]) + raw + (b"" if extensions else b"\xff\0")
        self.blob[:] = layout.pack(data[:start] + replacement + data[stop:])

    def motion(self):
        """Shared target/enable-type IDs and key names, with GPA6 gyro fields.

        Four GPA6 activation slots are reported; the web exposes the first
        two. Mixed activation types return enable_type=None. Legacy sensitivity,
        dead_zone and use_mode have no equivalent here and are not fabricated.
        This configuration is profile-wide, not a Shift-layer setting.
        """
        raw, matches = self._motion_record()
        return {**gyro.decode(raw), "present": bool(matches)}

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
        curve, flags = gyro.offsets(raw)
        if target is not None:
            target = gyro.target_id(target)
            if target != raw[flags + 1] and target != controls.MOTION_OFF:
                if "tilt_stick" in self.mapping_features():
                    raise ValueError("Turn off tilt to stick before choosing a gyro target.")
                end = (255, 51) if target == controls.MOTION_MOUSE else (145, 255)
                result[curve:curve + 11] = curves.patch_curve(raw[curve:curve + 11], start=(0, 0), end=end, points=[])
                roll = target == controls.MOTION_RIGHT_STICK and raw[flags + 10] == 3
                result[flags + 10:flags + 12] = bytes([3 if roll else 1, 2])
            result[flags + 1] = target
        if keys is not None:
            if isinstance(keys, (str, int)):
                keys = (keys, None)
            if not isinstance(keys, (tuple, list)) or len(keys) != 2:
                raise ValueError("gyro keys require a primary and optional secondary key")
            first, second = map(gyro.key_id, keys)
            if first == 255:
                raise ValueError("a primary gyro activation key is required")
            if result[flags + 3] == 255:
                result[flags + 2] = 0
            result[flags + 3] = first
            if second != 255:
                result[flags + 4] = result[flags + 2]
            result[flags + 5] = second
        if enable_type is not None:
            activation = gyro.activation_id(enable_type)
            for p in range(flags + 2, flags + 10, 2):
                if result[p + 1] != 255:
                    result[p] = activation
        for bit, value in ((1, invert_x), (2, invert_y)):
            if value is not None:
                if type(value) is not bool:
                    raise ValueError("gyro inversion flags must be boolean")
                result[flags] = (result[flags] & ~bit) | (bit if value else 0)
        if mouse_window_radius is not None:
            result[flags + 12] = curves.integer(mouse_window_radius, 255, "mouse window radius")
        self._store_motion(result)

    def motion_curve(self):
        """GPA6 absolute 0..255 curve, using the shared response-curve shape."""
        raw, _ = self._motion_record()
        curve, _ = gyro.offsets(raw)
        return curves.decode_curve(raw[curve:curve + 11])

    def set_motion_curve(self, *, start=None, end=None, points=None):
        """Edit GPA6 curve endpoints/midpoints; points=[] clears midpoints."""
        raw, _ = self._motion_record()
        if start is None and end is None and points is None:
            return
        curve, _ = gyro.offsets(raw)
        result = bytearray(raw)
        result[curve:curve + 11] = curves.patch_curve(raw[curve:curve + 11], start=start, end=end, points=points)
        self._store_motion(result)

    @property
    def macro_limits(self):
        """GPA6 limits: slots per layer, steps per macro, millisecond timing."""
        return macro_codec.LIMITS

    def _macro_layout(self, layer):
        parsed = layout.parse(self.blob)
        selected = parsed.layer(layer)
        records = parsed.macros[layer]
        ids = [item[0] for item in records]
        if len(ids) != len(set(ids)):
            raise ProtocolError("duplicate macro IDs in selected layer")
        return parsed.data, selected, records, parsed.extensions

    def macros(self, *, layer=0):
        """Definitions in storage order, using delay/event/key-or-target steps.

        Unlike legacy macros, these are identified by macro_id, not a source
        button. Bind definitions with set_activators or a zone target. GPA6
        playback modes are strings; legacy numeric playback modes do not apply.
        """
        data, _, records, extensions = self._macro_layout(layer)
        _, _, names = macro_codec.names(data, extensions)
        labels = {(a, b): raw.decode("utf-8", errors="replace") for a, b, raw in names}
        return [macro_codec.decode_record(data[start:end], labels.get((layer, macro_id)))
                for macro_id, start, end in records]

    def macro(self, macro_id, *, layer=0):
        curves.integer(macro_id, 255, "macro ID")
        return next((item for item in self.macros(layer=layer) if item["macro_id"] == macro_id), None)

    def set_macro(self, macro_id, steps=None, macro_type=None, interval=None, name=None, *, layer=0,
                  rules=APEX, copy_of=None):
        """Create/update one definition atomically; None preserves each field.

        New definitions default to press_once, zero interval and no steps.
        Empty steps clear the body; an empty name clears its v1.9 label.
        copy_of duplicates a timeline in this layer, including reserved bytes.
        Mode, interval and name can be overridden on the copy.
        Existing bindings and every unselected macro remain byte-exact.
        """
        curves.integer(macro_id, 255, "macro ID")
        data, selected, records, _ = self._macro_layout(layer)
        old = next((item for item in records if item[0] == macro_id), None)
        if old is None and len(records) >= self.macro_limits.slots:
            raise ValueError(f"all {self.macro_limits.slots} macro slots in this layer are taken")
        if macro_type is not None and macro_type not in macro_codec.MODES:
            raise ValueError("unsupported GPA6 macro playback mode")
        if interval is not None:
            curves.integer(interval, self.macro_limits.interval_max, "macro interval")
        source = old
        if copy_of is not None:
            curves.integer(copy_of, 255, "source macro ID")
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
            previous = macro_codec.decode_record(raw) if raw else None
            mode = macro_type if macro_type is not None else previous["type"] if previous else "press_once"
            gap = interval if interval is not None else previous["interval"] if previous else 0
            body = steps if steps is not None else previous["steps"] if previous else []
            encode = macro_codec.encode_stored_record if rules.measured and source else macro_codec.encode_record
            replacement = encode(macro_id, body, mode, gap, previous=raw, rules=rules)
        else:
            replacement = bytearray(raw)
            if copy_of is not None:
                # Space Station can end a recording at the step limit with
                # unmatched events. A copy keeps that stored timeline intact.
                macro_codec.validate_stored_record(original)
                replacement[0] = macro_id
            if interval is not None:
                struct.pack_into("<H", replacement, 2, interval)
        start, end = old[1:] if old else ((records[-1][2] if records else selected[2]),) * 2
        result = bytearray(data[:start] + replacement + data[end:])
        if old is None:
            struct.pack_into("<H", result, selected[1] + 4, len(records) + 1)
        if name is not None:
            result = macro_codec.patch_name(result, layout.parse(result).extensions, layer, macro_id, name)
        if result != data:
            self.blob[:] = layout.pack(result)

    def clear_macro(self, macro_id, *, layer=0):
        """Delete a definition and its same-layer button/zone references.

        Remove only matching activators/zones; retain unrelated actions and
        reserved bytes. Nested macro references are refused rather than broken.
        """
        curves.integer(macro_id, 255, "macro ID")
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
        zones = layout.parse(data).zones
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
        result = macro_codec.patch_name(result, layout.parse(result).extensions, layer, macro_id, "")
        self.blob[:] = layout.pack(result)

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
            ids.append(curves.integer(macro["macro_id"], 255, "macro ID"))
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
            self.blob[:] = layout.pack(result)

    def ensure_layer(self, layer):
        """Append an empty layer if absent, preserving all existing sections."""
        curves.integer(layer, 3, "layer")
        parsed = layout.parse(self.blob)
        data, layers, extensions = parsed.data, parsed.layers, parsed.extensions
        if layer in [item[0] for item in layers]:
            return
        position = extensions[0][1] if extensions else len(data)
        # Eight-byte header, then four absent zone sections; no maps or macros.
        new_ids = range(len(layers), layer + 1) if data[4] == 10 else (layer,)
        headers = b"".join(bytes([layer_id]) + bytes(11) for layer_id in new_ids)
        result = bytearray(data[:position] + headers + data[position:])
        result[24] += len(new_ids)
        self.blob[:] = layout.pack(result)

    def button_overrides(self, *, layer=0):
        """Decode one layer in one pass, including explicit empty overrides."""
        names = {value: key for key, value in BUTTONS.items()}
        return {names[entry.source]: decode_activators(entry.actions)
                for entry in layout.parse(self.blob).layer(layer).entries}

    def activators(self, source, *, layer=0):
        """Explicit activators, or None when the source has no override.

        An empty list represents a present entry with no actions. Unknown types
        remain inspectable; replacing that source is an explicit operation.
        """
        if source not in BUTTONS:
            raise ValueError("unknown source button")
        entries = layout.parse(self.blob).layer(layer).entries
        entry = next((entry for entry in entries if entry[0] == BUTTONS[source]), None)
        return decode_activators(entry[3]) if entry else None

    def set_activators(self, source, activators, *, layer=0):
        """Atomically replace up to five actions; None removes the override.

        Target dictionaries use the shared GPA6 action model. Layer
        and macro references must already exist. No other mapping is rewritten.
        """
        if source not in BUTTONS:
            raise ValueError("unknown source button")
        if activators is not None and (not isinstance(activators, (list, tuple)) or len(activators) > 5):
            raise ValueError("a button supports at most five activators")
        parsed = layout.parse(self.blob)
        data, selected = parsed.data, parsed.layer(layer)
        _, header, end, entries = selected
        source_id = BUTTONS[source]
        old = next((entry for entry in entries if entry[0] == source_id), None)
        records = bytearray()
        for action in activators or ():
            if (not isinstance(action, dict) or set(action) != {"type", "target"}
                    or action["type"] not in ACTIVATORS):
                raise ValueError("an activator requires a supported type and target")
            target = _encode_layer_target(parsed, layer, action["target"])
            records.extend(bytes([ACTIVATORS.index(action["type"])]) + target)
        if activators is None:
            replacement = b""
        else:
            reserved = data[old[1] + 2:old[1] + 4] if old else b"\0\0"
            targets = preserve_reserved(records, old.actions if old else b"", prefix=1)
            replacement = bytes([source_id, len(activators)]) + reserved + targets
        start, stop = (old[1], old[2]) if old else (end, end)
        if data[start:stop] == replacement:
            return
        result = bytearray(data[:start] + replacement + data[stop:])
        struct.pack_into("<H", result, header + 2, len(entries) - bool(old) + (activators is not None))
        self.blob[:] = layout.pack(result)

    def _zone_section(self, control, side, layer):
        if control not in ("trigger", "stick") or side not in controls.SIDES:
            raise ValueError("zone control must be trigger/stick and side left/right")
        parsed = layout.parse(self.blob)
        parsed.layer(layer)
        start, stop = parsed.zones[(layer, control, side)]
        return parsed, start, stop

    def trigger_zones(self, side, *, layer=0):
        """Explicit travel zones in raw 0..255 units; [] when absent."""
        parsed, start, stop = self._zone_section("trigger", side, layer)
        data = parsed.data
        raw = data[start:stop]
        return [] if not raw[0] else [
            {"start": raw[i], "stop": raw[i + 1], "target": decode_target(raw[i + 2:i + 6])}
            for i in range(2, len(raw), 6)]

    def stick_zones(self, side, *, layer=0):
        """Angle mode and active radius/direction zones, or None when absent.

        Unused records remain in the blob and are never exposed as active zones.
        Unknown directions and targets can be inspected without rewriting them.
        """
        parsed, start, stop = self._zone_section("stick", side, layer)
        data = parsed.data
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
        parsed, start, stop = self._zone_section(control, side, layer)
        data = parsed.data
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
                    low = curves.integer(zone["start"], 255, "zone start")
                    high = curves.integer(zone["stop"], 255, "zone stop")
                    if low > high:
                        raise ValueError("zone start must not exceed stop")
                    prefix = bytes([low, high])
                    if stick:
                        if zone["dir"] not in DIRECTIONS:
                            raise ValueError("unknown stick zone direction")
                        prefix += bytes([DIRECTIONS.index(zone["dir"])])
                    offset = header_size + index * stride
                    target = _encode_layer_target(parsed, layer, zone["target"])
                    replacement[offset:offset + stride] = prefix + target
                if raw[0]:
                    active = slice(header_size, header_size + len(zones) * stride)
                    old_end = header_size + raw[header_size - 1] * stride
                    replacement[active] = preserve_reserved(
                        replacement[active], raw[header_size:old_end], prefix=stride - 4)
        if data[start:stop] == replacement:
            return
        result = data[:start] + replacement + data[stop:]
        self.blob[:] = layout.pack(result)

    def _response(self, control, side):
        kind = curves.kind(control, side)
        parsed = layout.parse(self.blob)
        data, extensions = parsed.data, parsed.extensions
        matches = [(start, stop) for key, start, stop in extensions if key == kind]
        if len(matches) > 1:
            raise ProtocolError("ambiguous duplicate response extension")
        if matches:
            start, stop = matches[0]
            raw = data[start + 2:stop]
            if len(raw) != (12 if control == "stick" else 11):
                raise ProtocolError("unsupported response extension length")
        else:
            # Same absent-extension defaults as the vendor editor. An ordinary
            # read or an empty setter does not materialize these defaults.
            raw = bytes([0, 0, 255, 255, 0, 0, 0, 0, 0, 0, 0])
            if control == "stick":
                raw += b"\x04"
        curves.decode_curve(raw)
        return raw, bool(matches)

    def _store_response(self, control, side, raw):
        old, present = self._response(control, side)
        if raw == old:
            return
        kind = curves.kind(control, side)
        parsed = layout.parse(self.blob)
        data, extensions = parsed.data, parsed.extensions
        if present:
            _, start, stop = next(item for item in extensions if item[0] == kind)
        else:
            start = stop = next((offset for key, offset, _ in extensions
                                if key > kind and key in (*range(1, 10), 32, 255)), len(data))
        replacement = bytes([kind, len(raw)]) + raw
        if not extensions:
            replacement += b"\xff\0"
        self.blob[:] = layout.pack(data[:start] + replacement + data[stop:])

    def _vibration_record(self, control, side):
        if control not in ("grip", "trigger") or side not in controls.SIDES:
            raise ValueError("vibration control must be grip/trigger and side left/right")
        kind = (8 if control == "grip" else 6) + controls.SIDES.index(side)
        parsed = layout.parse(self.blob)
        data, records = parsed.data, parsed.extensions
        matches = [(start, stop) for key, start, stop in records if key == kind]
        if len(matches) > 1:
            raise ProtocolError("ambiguous duplicate vibration extension")
        raw = (data[matches[0][0] + 2:matches[0][1]] if matches else
               bytes([1 if control == "grip" else 0, 0, 0, 255, 255, 0, 0, 0, 0, 0, 0, 0]))
        if len(raw) != 12:
            raise ProtocolError("unsupported vibration extension length")
        curves.decode_curve(raw[1:])
        return kind, raw, matches

    def vibration_curve(self, control, side):
        """GPA6 vibration data; trigger enable lives separately in motor RAM.

        This is a codec view, not an additional freeform configuration control.
        The public haptics editor offers only the vendor's five strength levels.
        """
        _, raw, matches = self._vibration_record(control, side)
        return {"curve": curves.decode_curve(raw[1:]), "present": bool(matches),
                **({"enabled": bool(raw[0] & 1)} if control == "grip" else {})}

    def reset_vibration_curve(self, control, side, original):
        """Undo one strength edit, including an originally absent extension."""
        kind, _, matches = self._vibration_record(control, side)
        if matches:
            _, raw, stored = original._vibration_record(control, side)
            data = unwrap_blob(self.blob, b"XMUL")
            start, stop = matches[0]
            record = bytes([kind, len(raw)]) + raw if stored else b""
            self.blob[:] = layout.pack(data[:start] + record + data[stop:])

    def _set_vibration_curve(self, control, side, *, enabled=None, explicit=False, **curve):
        kind, raw, matches = self._vibration_record(control, side)
        result = bytearray(raw[:1]) + curves.patch_curve(raw[1:], **curve)
        if enabled is not None:
            if control != "grip" or type(enabled) is not bool:
                raise ValueError("only grip curves carry a boolean enable flag")
            result[0] = (result[0] & ~1) | int(enabled)
        if result == raw and (matches or not explicit):
            return
        parsed = layout.parse(self.blob)
        data, records = parsed.data, parsed.extensions
        if matches:
            start, stop = matches[0]
        else:
            start = stop = next((start for key, start, _ in records
                                if key > kind and key in (*range(1, 10), 32, 255)), len(data))
        replacement = bytes([kind, 12]) + result + (b"" if records else b"\xff\0")
        self.blob[:] = layout.pack(data[:start] + replacement + data[stop:])

    def response_curve(self, control, side):
        raw, _ = self._response(control, side)
        return curves.decode_curve(raw)

    def set_response_curve(self, control, side, *, start=None, end=None, points=None):
        """Edit exact endpoints and zero, one or two absolute 0..255 midpoints.

        None preserves a field; points=[] explicitly clears active midpoints.
        Equal inputs within a wider window represent a step. Both measured
        engines bypass a collapsed window. Output need not be monotonic.
        """
        raw, _ = self._response(control, side)
        if start is not None or end is not None or points is not None:
            self._store_response(control, side, curves.patch_curve(raw, start=start, end=end, points=points))

    def stick(self, side):
        raw, present = self._response("stick", side)
        curve = curves.decode_curve(raw)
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
                "bank": curves.preview_bank(curve), "bank_is_preview": True,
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
        curve = curves.decode_curve(raw)
        start, end, points = curve["start"], curve["end"], curve["points"]
        if curve_type is not None:
            curves.integer(curve_type, controls.CURVE_CUSTOM, "curve preset")
            if curve_type != controls.CURVE_CUSTOM:
                start, end = (0, 0), (255, 255)
                points = ([] if curve_type == controls.CURVE_DEFAULT else
                          [tuple(round(v * 255 / 127) for v in p)
                           for p in controls.STICK_PRESETS[curve_type]])
        old_start, old_end = start, end
        if center is not None:
            curves.integer(center, 100, "center")
        if edge is not None:
            end = (255 - round(curves.integer(edge, 100, "edge") * 255 / 100), end[1])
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
                    x, y = curves.point(value, 127)
                    points[index] = (start[0] + round(x * span / 127), round(y * 255 / 127))
        if (start, end, points) != (curve["start"], curve["end"], curve["points"]):
            result = curves.patch_curve(result, start=start, end=end, points=points)
        self._store_response("stick", side, result)

    def trigger_curve(self, side):
        raw, present = self._response("trigger", side)
        curve = curves.decode_curve(raw)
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
        curve = curves.decode_curve(raw)
        low = curve["start"][0] if zero is None else curves.integer(zero, 255, "zero")
        high = curve["end"][0] if end is None else curves.integer(end, 255, "end")
        low, high = sorted((low, high))
        if (low, high) == (curve["start"][0], curve["end"][0]):
            return
        self._store_response("trigger", side, curves.patch_curve(raw,
            start=(low, 0 if mirror_points else curve["start"][1]),
            end=(high, 255 if mirror_points else curve["end"][1]),
            points=[] if mirror_points else None))
