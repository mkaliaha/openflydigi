# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run a validated edit on one existing handle and verify the resulting state."""
from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any, ContextManager, Protocol

from .. import gpa6_config, settings, vader5_backup
from ..application.settings import SettingCancelled, SettingChange, SettingResult
from ..domain.devices import Driver, Operation
from .access import verify_handle


class Handle(Protocol):
    def claim(self, timeout: float = ...) -> ContextManager[Any]: ...


def _check_selection(cancelled: Event | None) -> None:
    if cancelled is not None and cancelled.is_set():
        raise SettingCancelled("The selected controller changed before setting dispatch")


class LegacySettings:
    driver = Driver.LEGACY

    def __init__(self, ctrl: Handle, *, cancelled: Event | None = None, wait: float = 0.5) -> None:
        self.ctrl = ctrl
        self.wait = wait
        self.cancelled = cancelled

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[None]:
        change, = changes
        with self.ctrl.claim():
            target = verify_handle(self.ctrl, expected_uid=change.uid,
                                   driver=self.driver, operation=Operation.SETTING)
            _check_selection(self.cancelled)
            state = settings.apply(self.ctrl, change.name, change.value, self.wait)
        return SettingResult(target, changes, tuple(state.items()), None)


class ApexSettings:
    driver = Driver.APEX6

    def __init__(self, ctrl: Handle, *, cancelled: Event | None = None) -> None:
        self.ctrl = ctrl
        self.cancelled = cancelled

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[None]:
        change, = changes
        with self.ctrl.claim(timeout=0):
            target = verify_handle(self.ctrl, expected_uid=change.uid,
                                   driver=self.driver, operation=Operation.SETTING)
            _check_selection(self.cancelled)
            # The editor compares the entire global block and guards rollback
            # against concurrent changes, including on a lost A0 reply.
            state = gpa6_config.set_setting(
                self.ctrl, change.name, change.value, expected_uid=target.uid,
                before_write=lambda: _check_selection(self.cancelled))
        return SettingResult(target, changes, tuple(state.items()), None)


class VaderSettings:
    driver = Driver.VADER5

    def __init__(self, ctrl: Handle, baseline: vader5_backup.Config, *,
                 recovery_path: Path, save: bool = False,
                 cancelled: Event | None = None, dispatched: Event | None = None) -> None:
        self.ctrl = ctrl
        self.baseline = baseline.copy()
        self.recovery_path = recovery_path
        self.save = save
        self.cancelled = cancelled
        self.dispatched = dispatched

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[vader5_backup.Config]:
        wanted = self.baseline.copy()
        for change in changes:
            wanted.set_setting(change.name, change.value)
        with self.ctrl.claim(timeout=0):
            target = verify_handle(self.ctrl, expected_uid=changes[0].uid,
                                   driver=self.driver, operation=Operation.SETTING)
            result = vader5_backup.write_config(
                self.ctrl, wanted, expected_uid=target.uid, expected_slot=self.baseline.cfg_id,
                expected_config=self.baseline, recovery_path=self.recovery_path,
                save=self.save, cancelled=self.cancelled, dispatched=self.dispatched)
        changed = wanted.global_data != self.baseline.global_data
        return SettingResult(target, changes, tuple(result.settings().items()), result,
                             self.recovery_path if changed or self.save else None, self.save)
