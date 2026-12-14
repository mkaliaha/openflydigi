# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 four-byte action targets shared by activators, macros and zones.

Names follow the native target model; gamepad IDs also accept our button names.
This is a wire codec, not a claim that every target works in every USB mode.
"""

from . import targets


BUTTONS = {name: i for i, name in enumerate((
    "a", "b", "x", "y", "lb", "rb", "back", "start", "ls", "rs",
    "up", "down", "left", "right", "c", "z", "m1", "m2", "m3", "m4", "m5", "m6"))}
ONBOARD_OUTPUTS = tuple(name for name, number in BUTTONS.items() if number < 14)
MAX_TURBO_110 = 6553  # units of 10 ms
ACTIVATORS = ("simple", "timing_single", "timing_long", "timing_double",
              "pulse_press", "pulse_release", "toggle")


def encode_target(target, *, previous=None):
    """Encode a typed target or gamepad-name shorthand; retain reserved bytes.

    ``none`` is an explicit disabled gamepad target, unlike removing an override.
    Previous bytes only contribute reserved fields when their target kind matches.
    """
    if isinstance(target, str):
        target = {"type": "btn_gamepad", "id": target}
    if not isinstance(target, dict) or not isinstance(target.get("type"), str) or target["type"] not in targets.CATALOG:
        raise ValueError("unsupported action target type")
    spec = targets.CATALOG[target["type"]]
    kind, fields = spec.kind, spec.fields
    if set(target) - {"type", *(field[0] for field in fields)}:
        raise ValueError("unknown action target field")
    raw = bytearray(previous) if previous is not None and len(previous) == 4 and previous[0] == kind else bytearray(4)
    raw[0] = kind
    for index, (name, minimum, maximum) in enumerate(fields, 1):
        value = target.get(name, 0 if name == "modifier" else None)
        if name in ("id", "button_id"):
            if isinstance(value, str):
                value = 255 if value == "none" else BUTTONS.get(value)
            if type(value) is not int or value not in (*BUTTONS.values(), 255):
                raise ValueError("gamepad action requires a button name/ID or none")
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")
        raw[index] = value & 255
        if name == "turbo_interval_10ms":
            raw[3] = value >> 8
    return bytes(raw)


def decode_target(raw):
    """Describe known targets; retain unknown targets as read-only raw bytes."""
    if len(raw) != 4:
        raise ValueError("an action target must contain four bytes")
    found = next(((name, spec.fields) for name, spec in targets.CATALOG.items() if spec.kind == raw[0]), None)
    if found is None:
        return {"type": "unknown", "hex": bytes(raw).hex()}
    name, fields = found
    result = {"type": name}
    names = {value: key for key, value in BUTTONS.items()}
    for index, (field, minimum, _) in enumerate(fields, 1):
        value = raw[index]
        if field == "turbo_interval_10ms":
            value |= raw[3] << 8
        elif minimum < 0 and value >= 128:
            value -= 256
        elif field in ("id", "button_id"):
            value = "none" if value == 255 else names.get(value, value)
        result[field] = value
    return result


def decode_activators(raw):
    return [{"type": ACTIVATORS[raw[i]] if raw[i] < len(ACTIVATORS) else raw[i],
             "target": decode_target(raw[i + 1:i + 5])} for i in range(0, len(raw), 5)]


def preserve_reserved(records, previous, *, prefix, suffix=0):
    """Match surviving actions before inheriting reserved bytes on in-place edits.

    The prefix is a gesture, zone or macro event. A macro's trailing timestamp
    may change when an earlier step is removed. Match each occurrence once,
    preferring unchanged positions for indistinguishable duplicates.
    """
    if not previous or not records:
        return bytes(records)
    stride = prefix + 4 + suffix

    def decoded(raw):
        return {offset: (raw[offset - prefix:offset], decode_target(raw[offset:offset + 4]))
                for offset in range(prefix, len(raw), stride)}

    old, new = decoded(previous), decoded(records)
    matches = {}
    for offset, row in new.items():
        if old.get(offset) == row:
            matches[offset] = offset
            del old[offset]
    for offset, row in new.items():
        if offset in matches:
            continue
        moved = next((pos for pos, entry in old.items() if entry == row), None)
        if moved is not None:
            matches[offset] = moved
            del old[moved]

    result = bytearray(records)
    for offset, (_, target) in new.items():
        if offset in matches:
            start = matches[offset]
            result[offset:offset + 4] = previous[start:start + 4]
        elif offset in old:
            result[offset:offset + 4] = encode_target(target, previous=previous[offset:offset + 4])
    return bytes(result)
