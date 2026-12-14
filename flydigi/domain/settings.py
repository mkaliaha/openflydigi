# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Editable controller settings. Keep the two protocols' value units distinct."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .devices import SettingsRoute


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


# Common controls use a different name or unit in the GPA6 global block.
# Store observations and pending edits under their original names throughout.
_GLOBAL_FIELDS = {
    "sleep_minutes": "sleep_time",
    "quick_switch": "quick_switch",
    "auto_calibration": "stick_center_auto_adjust",
    "mapping_switch": "local_mapping",
    "precision": "stick_resolution",
    "report_rate": "usb_report_rate_hz",
    "xbox_home": "xinput_home",
    "third_party": "allow_third_party",
}
_PRECISIONS = tuple(sorted(LEGACY_VALUES["precision"], key=lambda i: PRECISION_BITS[i] or 0))


@dataclass(frozen=True)
class SettingsControls:
    """Map controls to a selected settings route, independent of readback content."""
    route: SettingsRoute

    def field(self, name: str) -> str | None:
        if self.route is SettingsRoute.COMMAND:
            return name if name in LEGACY_VALUES else None
        return _GLOBAL_FIELDS.get(name)

    @property
    def sleep_max(self) -> int:
        return SLEEP_MAX_MINUTES if self.route is SettingsRoute.COMMAND else GLOBAL_VALUES["sleep_time"][-1]

    def choices(self, name: str) -> tuple[int, ...]:
        if self.route is SettingsRoute.COMMAND:
            # The legacy polling interval is read-only. Its default value is
            # undocumented, and only the bench CLI can opt in to changing it.
            return {"precision": _PRECISIONS, "sensitivity": SENSITIVITY_VALUES}.get(name, ())
        if name in ("precision", "report_rate"):
            return GLOBAL_VALUES[_GLOBAL_FIELDS[name]]
        return ()

    def precision_bits(self) -> tuple[int, ...]:
        if self.route is SettingsRoute.COMMAND:
            return tuple(PRECISION_BITS[i] or 0 for i in _PRECISIONS)
        return self.choices("precision")

    def rate_hz(self, value: int) -> int | None:
        return REPORT_RATE_HZ.get(value) if self.route is SettingsRoute.COMMAND else value

    def usable(self, name: str, state: Mapping[str, object], *, debounce: bool) -> bool:
        if self.route is SettingsRoute.COMMAND:
            # Turning off legacy stick debounce disables auto-calibration.
            if name == "auto_calibration" and not debounce:
                return False
            return bool(state.get(name + "_usable"))
        return self.field(name) in state

    def observed(self, raw: Mapping[str, int | bool]) -> dict[str, int | bool]:
        if self.route is SettingsRoute.COMMAND:
            return dict(raw)
        return {key: raw[key] for key in GLOBAL_VALUES}

    def transport(self, state: Mapping[str, int | bool]) -> dict[str, object] | None:
        if self.route is SettingsRoute.INDEPENDENT:
            return {"third_party": state["allow_third_party"], "control_by": ""}
        return None
