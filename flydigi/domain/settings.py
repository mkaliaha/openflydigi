# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Editable controller settings. Keep the two protocols' value units distinct."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GlobalRecovery:
    """Immutable pre-change RAM 1 and the identity that supplied it."""
    uid: str
    device_type: int
    features_raw: int
    firmware: tuple[int, ...]
    formats: tuple[int, ...]
    setting: str
    data: bytes


# The one list. Order is the wire's -- sub-id N is bit N-1 -- so the reply
# decoder and the sub-command map are the same thing seen from two ends.
#
# `always_on` is the SDK's `OffScreen` bit under what it was measured to do:
# set, the stored picture stays up; clear, the panel goes dark. See
# `flydigi/screen.py:set_always_on` for why the SDK's name reads inverted.
FEATURES = (
    "quick_switch",
    "xbox_home",
    "motion_debounce",
    "mapping_switch",
    "stick_debounce",
    "auto_calibration",
    "stick_rebound",
    "status_bar_always_on",
    "always_on",
    "audio",
)

SUB_IDS = {name: index + 1 for index, name in enumerate(FEATURES)}

# Sleep time is a byte of minutes. Zero is Flydigi's "never", and the ceiling is
# what their own picker offers rather than what the byte holds.
SLEEP_NEVER = 0
SLEEP_MAX_MINUTES = 60

# `JoystickPrecision` is in **declaration order**, not by bit depth: 9-bit and
# 11-bit were added after 8/10/12, and 14/16 later still. So a pad reporting 2
# is at 10-bit, and any mapping that assumes the value climbs with resolution is
# wrong. Index 0 is the enum's `None`.
PRECISION_BITS = (None, 8, 10, 12, 9, 11, 14, 16)

# `JoystickSensitivity`, which is a *centre* sensitivity -- how hard the stick
# has to move off centre before it counts. Seven wire values; Space Station
# collapses them into three choices and we do not, because the pad distinguishes
# them and hiding four of them would only make the read-back unrepresentable.
SENSITIVITY_NAMES = {
    14: "Highest",
    15: "High",
    16: "Middle-high",
    17: "Middle",
    18: "Low-middle",
    19: "Low",
    20: "Lowest",
}
SENSITIVITY_VALUES = tuple(sorted(SENSITIVITY_NAMES))

# Flydigi's map, inverted -- theirs is Hz to wire value. **0 is not in it**, and
# 0 is what this pad reports. Both USB input endpoints declare a 1 ms interval
# on a full-speed device, where 1 ms is the shortest frame there is, so the pad
# is already at the ceiling and 0 reads as "default" rather than "unset". That
# is an inference from the descriptors, not a measurement, which is why
# `set_report_rate` says what it says.
REPORT_RATE_HZ = {1: 1000, 2: 500, 4: 250, 8: 125}
REPORT_RATE_DEFAULT = 0


# Type checks matter because True equals 1 and False equals 0 in Python.
_SWITCH = (False, True)
LEGACY_VALUES: dict[str, tuple[int, ...]] = {
    **{name: _SWITCH for name in FEATURES},
    "sleep_minutes": tuple(range(SLEEP_MAX_MINUTES + 1)),
    "precision": tuple(i for i, bits in enumerate(PRECISION_BITS) if bits),
    "sensitivity": SENSITIVITY_VALUES,
    "report_rate": tuple(REPORT_RATE_HZ),
}
GLOBAL_VALUES: dict[str, tuple[int, ...]] = {
    "sleep_time": tuple(range(256)),
    "quick_switch": _SWITCH,
    "stick_center_auto_adjust": _SWITCH,
    "local_mapping": _SWITCH,
    "usb_report_rate_hz": (125, 250, 500, 1000),
    "stick_resolution": (8, 9, 10, 11, 12),
    "allow_third_party": _SWITCH,
    "xinput_home": _SWITCH,
}


def _validate(name: str, value: object, catalog: dict[str, tuple[int, ...]]) -> None:
    if name not in catalog:
        raise ValueError(f"unsupported setting {name!r}")
    allowed = catalog[name]
    if type(value) is not type(allowed[0]) or value not in allowed:
        raise ValueError(f"invalid value for {name}")


def validate_legacy(name: str, value: object) -> None:
    _validate(name, value, LEGACY_VALUES)


def validate_global(name: str, value: object) -> None:
    _validate(name, value, GLOBAL_VALUES)
