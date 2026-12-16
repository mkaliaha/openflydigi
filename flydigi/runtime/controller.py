# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Route work on a selection-scoped controller without probing it again."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
from typing import Any, Callable

from .. import device, identity, registry
from ..domain.devices import Driver, ResolvedTarget, selected_driver, valid_uid
from ..drivers import bus, gpa6_capture
from ..drivers.apex_profiles import Apex6
from ..drivers.legacy_sessions import LegacyProfiles


def matches_uid(selector: str, uid: str) -> bool:
    return bool(uid) and selector == f"uid:{uid}"


def require_selection(selector: str, *, current: str | None = None) -> str:
    kind, _, uid = selector.partition(":")
    if (current is not None and selector != current or kind != "uid"
            or not (valid_uid(uid, Driver.LEGACY) or valid_uid(uid, Driver.APEX6))):
        raise ValueError("The selected controller changed.")
    return uid


@dataclass(frozen=True)
class Binding:
    ctrl: Any
    driver: Driver
    code: str
    uid: str
    gpa6: gpa6_capture.Connection | None = None

    def __post_init__(self) -> None:
        expected = (Driver.VADER5 if self.code == "f5" and getattr(self.ctrl, "dialect", "") == "gpa6"
                    else selected_driver(self.code))
        if self.driver is not expected or not valid_uid(self.uid, self.driver):
            raise identity.WrongDevice("Invalid selected controller identity")
        self.check(self.ctrl, self.code, self.uid)

    def check(self, ctrl: Any, code: str | None, uid: str | None) -> None:
        expected = "legacy" if self.driver is Driver.LEGACY else "gpa6"
        if (self.ctrl is not ctrl or self.code != code or self.uid != uid
                or getattr(ctrl, "dialect", "legacy") != expected):
            raise identity.WrongDevice("Controller identity and protocol do not match")

    def legacy(self) -> Any:
        if self.driver is not Driver.LEGACY:
            raise identity.WrongDevice("This editor requires a legacy controller")
        return self.ctrl

    def editor_handle(self, driver: Driver, uid: str, path: str = "") -> Any:
        if (driver not in (Driver.APEX6, Driver.VADER5) or self.driver is not driver
                or self.uid != uid or (path and self.ctrl.path != path)):
            raise identity.WrongDevice("Controller or interface changed. Reload before editing.")
        return self.ctrl

    def check_peer(self, pad: Apex6, uid: str | None = None) -> None:
        if self.ctrl is not pad.ctrl or self.uid != pad.uid or (uid is not None and uid != pad.uid):
            raise identity.WrongDevice("Selected Apex 6 UUID changed.")

    def screen_uid(self, selector: str, driver: Driver) -> str:
        if self.driver is not driver or not matches_uid(selector, self.uid):
            raise identity.WrongDevice("The selected controller changed before screen upload.")
        return self.uid


def open_selected(selector: str, *, skip_busy: bool, selected: ResolvedTarget | None = None) -> Binding:
    try:
        uid = require_selection(selector)
    except ValueError as exc:
        raise device.DeviceNotFound("No controller selected") from exc
    if selected is not None and selected.driver in (Driver.APEX6, Driver.VADER5):
        if selected.uid != uid:
            raise identity.WrongDevice("Selected controller changed before opening")
        ctrl = bus.open_gpa6_pad(selected.observation.path)
        try:
            with ctrl.claim(timeout=0 if skip_busy else device.CLAIM_TIMEOUT):
                connection = gpa6_capture.Connection(ctrl, selected.driver, uid)
            verified = connection.target
            return Binding(ctrl, verified.driver, verified.observation.code or "", verified.uid, connection)
        except BaseException:
            ctrl.close()
            raise
    ctrl, target = registry.open_identified_pad(
        selector, *identity.SUPPORTED, "k6", expected_uid=uid, skip_busy=skip_busy)
    try:
        if target.uid != uid or target.observation.code is None:
            raise identity.WrongDevice("Selected controller identity changed while opening")
        return Binding(ctrl, target.driver, target.observation.code, target.uid)
    except BaseException:
        ctrl.close()
        raise


@dataclass(frozen=True)
class GameBinding:
    name: str
    left: str
    right: str
    mode: int
    left_filter: int
    right_filter: int
    left_scale: int
    right_scale: int

    @classmethod
    def capture(cls, game: dict[str, Any]) -> GameBinding:
        return cls(game.get("enGameName") or game.get("gameName") or "game",
                   game.get("vibParams") or "", game.get("vibParamsRight") or "",
                   game.get("vibType") or 0, game.get("vibFilter") or 0,
                   game.get("vibFilterRight") or 0, game.get("pwmScal") or 0,
                   game.get("pwmScalRight") or 0)

    def fields(self) -> dict[str, Any]:
        return dict(vibParams=self.left, vibParamsRight=self.right, vibType=self.mode,
                    vibFilter=self.left_filter, vibFilterRight=self.right_filter,
                    pwmScal=self.left_scale, pwmScalRight=self.right_scale)


def record(connect: Callable[[], Binding], current: str, selector: str, slot: int,
           seconds: float, stop: Event, stopping: Event,
           ready: Callable[[], None]) -> list[dict[str, Any]] | None:
    if not selector or selector != current:
        raise identity.WrongDevice("The selected controller changed before recording.")
    if stop.is_set() or stopping.is_set():
        return None
    uid = require_selection(selector)
    binding = connect()
    if binding.driver is not Driver.LEGACY or binding.uid != uid:
        raise identity.WrongDevice("Reload the selected controller before recording.")
    return LegacyProfiles(binding.legacy(), uid).record(
        slot, seconds, stopped=lambda: stop.is_set() or stopping.is_set(), ready=ready)
