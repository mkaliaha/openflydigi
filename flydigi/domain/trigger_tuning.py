# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Feedback timing and per-effect tuning for the adjustable Apex 5 renderer."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Iterator, Mapping, NamedTuple


class Field(NamedTuple):
    key: str
    label: str
    minimum: int
    maximum: int
    hint: str


START = Field("start_offset", "Start offset", -255, 255, "Axis counts. Positive moves resistance deeper.")
STRENGTH = Field("strength_percent", "Strength (%)", 0, 200,
                 "100% uses the translated strength. Zero disables this effect.")
END = Field("end_offset", "Break offset", -255, 255, "Axis counts. Positive moves breakthrough deeper.")
RATE = Field("frequency_percent", "Rate (%)", 1, 400, "Scales the translated pulse rate, up to 255.")
PRESSURE = Field("pressure", "Pressure", 1, 255, "Apex vibration pressure, independent of pulse strength.")
RELEASE = Field("release_after_break", "Release after breakthrough", 0, 1,
                "Switch to Normal after passing the break. This can soften the kick.")
MARGIN = Field("release_margin", "Release margin", 1, 255, "Counts past the break before switching to Normal.")
GAP = Field("rearm_gap", "Re-engagement gap", 0, 255, "Counts below the break. Zero can kick on release.")

DELAYS = (
    Field("l2_delay_ms", "L2 delay (ms)", 0, 100, ""),
    Field("r2_delay_ms", "R2 delay (ms)", 0, 100, ""),
)
DELAY_KEYS = frozenset(f.key for f in DELAYS)

RESISTANCE = (START, STRENGTH)
BREAK = (START, END, STRENGTH, RELEASE, MARGIN, GAP)
VIBRATION = (START, STRENGTH, RATE, PRESSURE)
BANDED_VIBRATION = (0x23, 0x27)  # Gallop and Machine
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


@dataclass(frozen=True)
class Tuning(Mapping[int, Adjustment]):
    """Keep effect lookup independent of the two renderer-wide delays."""

    effects: Mapping[int, Adjustment]
    l2_delay_ms: int = 0
    r2_delay_ms: int = 0

    def __getitem__(self, kind: int) -> Adjustment:
        return self.effects[kind]

    def __iter__(self) -> Iterator[int]:
        return iter(self.effects)

    def __len__(self) -> int:
        return len(self.effects)


DEFAULTS = Tuning(MappingProxyType({
    kind: Adjustment(strength_percent=10 if kind in BANDED_VIBRATION else 100,
                     release_after_break=kind == 0x25)
    for kind in EFFECTS
}))


def _validate(field: Field, value: object, name: str) -> None:
    if field == RELEASE:
        if type(value) is not bool:
            raise ValueError(f"{name} must be true or false")
    elif type(value) is not int or not field.minimum <= value <= field.maximum:
        raise ValueError(f"{name} must be an integer from {field.minimum} to {field.maximum}")


def parse(data: object) -> Tuning:
    """Reject the entire edit on error. Omitted entries keep their defaults."""
    if not isinstance(data, dict) or set(data) - {"version", "effects"} - DELAY_KEYS:
        raise ValueError("Expected trigger tuning with version, effects and optional trigger delays")
    if type(data.get("version")) is not int or data["version"] != 1 or not isinstance(data.get("effects"), dict):
        raise ValueError("Expected trigger tuning version 1 and an effects object")
    delays = {key: data.get(key, 0) for key in DELAY_KEYS}
    for delay in DELAYS:
        _validate(delay, delays[delay.key], delay.key)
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
            _validate(field, value, f"{code}.{key}")
        result[kind] = Adjustment(**{key: values.get(key, getattr(DEFAULTS[kind], key)) for key in fields})
    return Tuning(MappingProxyType(result), **delays)


def document(tuning: Tuning) -> dict:
    # Keep zero-delay files readable by clients predating the timing controls.
    delays = {f.key: getattr(tuning, f.key) for f in DELAYS if getattr(tuning, f.key) != 0}
    return {"version": 1, **delays, "effects": {
        f"{kind:02x}": {f.key: getattr(tuning[kind], f.key) for f in fields}
        for kind, (_, fields) in EFFECTS.items()}}
