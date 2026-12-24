# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Shared, per-effect tuning for the adjustable Apex 5 renderer."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, NamedTuple


class Field(NamedTuple):
    key: str
    label: str
    minimum: int
    maximum: int
    hint: str


START = Field("start_offset", "Start offset", -255, 255, "Axis counts. Positive moves resistance deeper.")
STRENGTH = Field("strength_percent", "Strength (%)", 0, 200, "100 follows the game. Zero disables this effect.")
END = Field("end_offset", "Break offset", -255, 255, "Axis counts. Positive moves breakthrough deeper.")
RATE = Field("frequency_percent", "Rate (%)", 1, 400, "Scales the translated pulse rate, up to 255.")
PRESSURE = Field("pressure", "Pressure", 1, 255, "Apex vibration pressure, independent of pulse strength.")
RELEASE = Field("release_after_break", "Release after breakthrough", 0, 1,
                "Switch to Normal after passing the break. This can soften the kick.")
MARGIN = Field("release_margin", "Release margin", 1, 255, "Counts past the break before switching to Normal.")
GAP = Field("rearm_gap", "Re-engagement gap", 0, 255, "Counts below the break. Zero can kick on release.")

RESISTANCE = (START, STRENGTH)
BREAK = (START, END, STRENGTH, RELEASE, MARGIN, GAP)
VIBRATION = (START, STRENGTH, RATE, PRESSURE)
EFFECTS = {
    0x01: ("Simple Feedback", RESISTANCE),
    0x02: ("Simple Weapon", BREAK),
    0x06: ("Simple Vibration", VIBRATION),
    0x11: ("Limited Feedback", RESISTANCE),
    0x12: ("Limited Weapon", BREAK),
    0x21: ("Feedback", RESISTANCE),
    0x22: ("Bow", BREAK),
    0x23: ("Gallop", VIBRATION),
    0x25: ("Weapon", BREAK),
    0x26: ("Vibration", VIBRATION),
    0x27: ("Machine", VIBRATION),
}


@dataclass(frozen=True)
class Adjustment:
    start_offset: int = 0
    strength_percent: int = 100
    end_offset: int = 0
    frequency_percent: int = 100
    pressure: int = 1
    release_after_break: bool = False
    release_margin: int = 25
    rearm_gap: int = 5


Tuning = Mapping[int, Adjustment]
DEFAULTS: Tuning = MappingProxyType({kind: Adjustment(release_after_break=kind == 0x25) for kind in EFFECTS})


def parse(data: object) -> Tuning:
    """Reject the entire edit on error. Omitted entries keep their defaults."""
    if not isinstance(data, dict) or set(data) - {"version", "effects"}:
        raise ValueError("Expected a trigger tuning object with version and effects")
    if type(data.get("version")) is not int or data["version"] != 1 or not isinstance(data.get("effects"), dict):
        raise ValueError("Expected trigger tuning version 1 and an effects object")
    result = dict(DEFAULTS)
    for code, values in data["effects"].items():
        if code not in {f"{kind:02x}" for kind in EFFECTS} or not isinstance(values, dict):
            raise ValueError(f"Invalid trigger tuning for effect {code!r}")
        kind = int(code, 16)
        fields = {field.key: field for field in EFFECTS[kind][1]}
        for key, value in values.items():
            field = fields.get(key)
            if field is None:
                raise ValueError(f"Unknown control {key!r} for effect {code}")
            if field == RELEASE:
                if type(value) is not bool:
                    raise ValueError(f"{code}.{key} must be true or false")
            elif type(value) is not int or not field.minimum <= value <= field.maximum:
                raise ValueError(f"{code}.{key} must be an integer from {field.minimum} to {field.maximum}")
        result[kind] = Adjustment(**{key: values.get(key, getattr(DEFAULTS[kind], key)) for key in fields})
    return MappingProxyType(result)


def document(tuning: Tuning) -> dict:
    return {"version": 1, "effects": {
        f"{kind:02x}": {f.key: getattr(tuning[kind], f.key) for f in fields}
        for kind, (_, fields) in EFFECTS.items()}}
