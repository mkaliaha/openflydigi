# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Parse each XMUL section once, retaining exact byte ranges and opaque records."""
from __future__ import annotations

from dataclasses import dataclass
import struct
from types import MappingProxyType
from typing import Mapping, NamedTuple

from ...domain import controls
from . import curves, gyro, targets
from .actions import MAX_TURBO_110
from .blocks import mapping_header, unwrap_blob, wrap_blob
from .wire import ProtocolError


ANGLE_MODES = ("4way", "8way", "4way_overlap")
DIRECTIONS = ("up", "down", "left", "right", "up_left", "up_right", "down_left", "down_right")
TILT_AXES = ("acc_x", "acc_y", "acc_z")
TILT_OUTPUTS = ("left_joystick", "right_joystick")
MOUSE_SOURCES = ("left_stick", "right_stick")
ZONE_CONTROLS = ("trigger_left", "trigger_right", "stick_left", "stick_right")
MOTION_MODULES = {"tilt_stick": 33, "stick_mouse": 34}


class Binding(NamedTuple):
    source: int
    start: int
    stop: int
    actions: bytes


class Layer(NamedTuple):
    number: int
    start: int
    bindings_end: int
    entries: tuple[Binding, ...]


class Record(NamedTuple):
    kind: int
    start: int
    stop: int


@dataclass(frozen=True)
class Layout:
    """Offsets refer to the unwrapped XMUL payload, never the outer CRC."""
    data: bytes
    layers: tuple[Layer, ...]
    extensions: tuple[Record, ...]
    macros: Mapping[int, tuple[Record, ...]]
    zones: Mapping[tuple[int, str, str], tuple[int, int]]

    def layer(self, number: int) -> Layer:
        curves.integer(number, 3, "layer")
        for layer in self.layers:
            if layer.number == number:
                return layer
        raise ValueError("selected mapping layer does not exist")

    def modules(self):
        """Decode presentation fields into an independent draft."""
        modules = {}
        if self.data[4] != 10:
            return modules
        for kind, start, stop in self.extensions:
            payload = self.data[start + 2:stop]
            if kind in (33, 34):
                modules["tilt_stick" if kind == 33 else "stick_mouse"] = _v110_motion(kind, payload)
            elif kind == 35:
                modules.setdefault("zone_suspend", {})[payload[0]] = {
                    name: bool(payload[2] & (1 << bit)) for bit, name in enumerate(ZONE_CONTROLS)
                    if payload[1] & (1 << bit)}
        return modules


def check_zone_targets(raw, count, stride, macros):
    for index in range(count):
        zone = raw[index * stride:(index + 1) * stride]
        kind, value, low, high = zone[-4:]
        if zone[0] >= zone[1] or (stride == 7 and zone[2] >= len(DIRECTIONS)):
            raise ProtocolError("invalid XMUL 1.10 zone interval or direction")
        if not any(spec.kind == kind and spec.v110_zone for spec in targets.CATALOG.values()):
            raise ProtocolError("unsupported XMUL 1.10 zone target")
        if (kind in (0, 10) and value > 23 and value != 255) or (kind == 2 and value > 4):
            raise ProtocolError("invalid XMUL 1.10 zone button")
        if kind == 30 and not any(macro_id == value for macro_id, _, _ in macros):
            raise ProtocolError("XMUL 1.10 zone references a missing macro")
        if kind == 10 and not 1 <= (high << 8 | low) <= MAX_TURBO_110:
            raise ProtocolError("invalid XMUL 1.10 zone turbo interval")


def _v110_motion(kind, raw):
    if kind == 33:  # Tilt stick
        if (len(raw) != 18 or max(raw[:2]) > 2 or raw[2] > 1 or raw[3] > 3
                or raw[13] not in (0, 1, 2, 255)):
            raise ProtocolError("invalid XMUL 1.10 tilt settings")
        settings = {"axis_x": TILT_AXES[raw[0]], "axis_y": TILT_AXES[raw[1]],
                    "output": TILT_OUTPUTS[raw[2]],
                    "invert_x": bool(raw[3] & 1), "invert_y": bool(raw[3] & 2)}
        if raw[13] != 255:
            keys = {value: key for key, value in gyro.KEYS.items()}
            settings["activation_slots"] = []
            for i in range(14, 14 + 2 * raw[13], 2):
                if raw[i] > 1 or raw[i + 1] not in keys:
                    raise ProtocolError("invalid XMUL 1.10 tilt activation")
                settings["activation_slots"].append({"activation": ("hold", "toggle")[raw[i]],
                                                     "button": keys[raw[i + 1]]})
        curve = raw[4:13]
    else:  # Stick mouse
        if len(raw) != 11 or max(raw[:2]) > 1:
            raise ProtocolError("invalid XMUL 1.10 stick mouse settings")
        settings = {"source": MOUSE_SOURCES[raw[0]], "suspend_native_output": bool(raw[1])}
        curve = raw[2:]
    decoded = curves.decode_curve(curve)
    xs = [curve[0], *(x for x, _ in decoded["points"]), curve[2]]
    if xs[0] >= xs[-1] or xs != sorted(xs):
        raise ProtocolError("invalid XMUL 1.10 motion curve")
    return {**settings, "curve": decoded}


def parse(blob: bytes | bytearray) -> Layout:
    zone_sections: dict[tuple[int, str, str], tuple[int, int]] = {}
    macro_sections: dict[int, tuple[Record, ...]] = {}
    v110 = mapping_header(blob)["version"] == "1.10"
    data = bytes(unwrap_blob(blob, b"XMUL"))
    position = 28

    def take(count):
        nonlocal position
        if position + count > len(data):
            raise ProtocolError("truncated XMUL layer")
        value = data[position:position + count]
        position += count
        return value

    layers = []
    seen = set()
    if not 1 <= data[24] <= 4:
        raise ProtocolError("invalid XMUL layer count")
    for index in range(data[24]):
        start = position
        header = take(8)
        layer_id, maps, macros = header[0], *struct.unpack_from("<HH", header, 2)
        if layer_id > 3 or layer_id in seen:
            raise ProtocolError("invalid or repeated XMUL layer ID")
        if v110 and layer_id != index:
            raise ProtocolError("XMUL 1.10 requires consecutive layer IDs starting at zero")
        seen.add(layer_id)
        entries = []
        sources = set()
        for _ in range(maps):
            entry_start = position
            entry = take(4)
            source, count = entry[:2]
            if source > 21 or source in sources or count > 5:
                raise ProtocolError("unsupported XMUL activator entry")
            sources.add(source)
            activators = take(count * 5)  # type:u8 and four-byte target
            entries.append(Binding(source, entry_start, position, activators))
        entries_end = position
        records = []
        for _ in range(macros):
            record_start = position
            header = take(6)
            actions = take(header[4] * 7)  # action, target[4], timestamp:u16
            if v110:
                times = [struct.unpack_from("<H", actions, i)[0] for i in range(5, len(actions), 7)]
                if len(times) > 32 or times != sorted(times):
                    raise ProtocolError("invalid XMUL 1.10 macro steps")
            records.append(Record(header[0], record_start, position))
        if v110 and (len(records) > 16 or len({record[0] for record in records}) != len(records)):
            raise ProtocolError("invalid XMUL 1.10 macro count or duplicate ID")
        macro_sections[layer_id] = tuple(records)
        for side in controls.SIDES:
            zone_start = position
            present = take(1)[0]
            if present not in (0, 1):
                raise ProtocolError("unsupported trigger-zone flag")
            if present:
                count = take(1)[0]
                if count > 4:
                    raise ProtocolError("invalid trigger-zone count")
                raw = take(count * 6)
                if v110:
                    check_zone_targets(raw, count, 6, records)
            zone_sections[(layer_id, "trigger", side)] = (zone_start, position)
        for side in controls.SIDES:
            zone_start = position
            present = take(1)[0]
            if present not in (0, 1):
                raise ProtocolError("unsupported stick-zone flag")
            if present:
                mode, count = take(2)
                if mode > 2 or count > 8:
                    raise ProtocolError("invalid stick-zone header")
                raw = take(8 * 7)
                if v110:
                    check_zone_targets(raw, count, 7, records)
            zone_sections[(layer_id, "stick", side)] = (zone_start, position)
        layers.append(Layer(layer_id, start, entries_end, tuple(entries)))
    # The vendor also accepts a mapping with no optional TLV tail (v1.8's
    # encoder omits it when there are no curves or other extensions).
    extensions: list[Record] = []
    module_keys = set()

    def finish() -> Layout:
        return Layout(data, tuple(layers), tuple(extensions),
                      MappingProxyType(macro_sections), MappingProxyType(zone_sections))

    if position == len(data) and not v110:
        return finish()
    # The tail uses length-prefixed TLVs. Preserve unknown types, but require
    # structural validity rather than copying truncated configuration data.
    while position < len(data):
        start = position
        kind, size = take(2)
        payload = take(size)
        extensions.append(Record(kind, start, position))
        if kind == 255:
            if size or position != len(data):
                raise ProtocolError("invalid XMUL end marker/trailing bytes")
            return finish()
        if v110 and kind in (32, 33, 34, 35):
            if kind == 35 and (size != 3 or payload[0] not in seen or
                               payload[1] & 0xf0 or payload[2] & ~payload[1]):
                raise ProtocolError("invalid XMUL 1.10 zone options")
            key = (kind, payload[0] if kind == 35 else None)
            if key in module_keys:
                raise ProtocolError("duplicate XMUL 1.10 extension")
            module_keys.add(key)
            if kind in (33, 34):
                _v110_motion(kind, payload)
    raise ProtocolError("missing XMUL end marker")


def pack(data: bytes | bytearray) -> bytes:
    """Validate a complete candidate before publishing any part of an edit."""
    return wrap_blob(parse(data).data)


def legacy_extension_error(extensions):
    if any(kind in (33, 34, 35) for kind, _, _ in extensions):
        return "older XMUL contains extensions newly assigned in 1.10"
    return ""
