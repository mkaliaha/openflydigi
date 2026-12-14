# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run a validated edit on one existing handle and verify the resulting state."""
from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Callable

from .. import settings
from ..application.settings import SettingCancelled, SettingChange, SettingResult
from ..domain.devices import Driver, Operation
from ..domain.native import Snapshot
from ..domain.settings import GlobalRecovery
from ..domain.vader5 import Config
from . import apex_profiles, vader5
from .access import Handle, verify_handle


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

    def __init__(self, ctrl: Handle, *, cancelled: Event | None = None,
                 dispatched: Event | None = None,
                 baseline: Snapshot | None = None,
                 publish_recovery: Callable[[GlobalRecovery], Path] | None = None) -> None:
        self.ctrl = ctrl
        self.cancelled = cancelled
        self.dispatched = dispatched
        self.baseline = baseline
        self.publish_recovery = publish_recovery

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[None]:
        change, = changes
        published: Path | None = None

        def publish(before: GlobalRecovery) -> None:
            nonlocal published
            if self.publish_recovery is not None:
                published = self.publish_recovery(before)

        with self.ctrl.claim(timeout=0):
            target = verify_handle(self.ctrl, expected_uid=change.uid,
                                   driver=self.driver, operation=Operation.SETTING)
            _check_selection(self.cancelled)
            # The editor compares the entire global block and guards rollback
            # against concurrent changes, including on a lost A0 reply.
            state, observed = apex_profiles.write_global(
                self.ctrl, change.name, change.value, expected_uid=target.uid,
                check_cancelled=lambda: _check_selection(self.cancelled), dispatched=self.dispatched,
                publish_recovery=publish, baseline=self.baseline)
        return SettingResult(target, changes, tuple(state.items()), None, published, global_data=observed)


class VaderSettings:
    driver = Driver.VADER5

    def __init__(self, ctrl: Handle, baseline: Config, *,
                 publish_recovery: Callable[[Config], Path], save: bool = False,
                 cancelled: Event | None = None, dispatched: Event | None = None) -> None:
        self.ctrl = ctrl
        self.baseline = baseline.copy()
        self.publish_recovery = publish_recovery
        self.save = save
        self.cancelled = cancelled
        self.dispatched = dispatched

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[Config]:
        wanted = self.baseline.copy()
        for change in changes:
            wanted.set_setting(change.name, change.value)
        published: Path | None = None

        def publish(before: Config) -> None:
            nonlocal published
            published = self.publish_recovery(before)

        with self.ctrl.claim(timeout=0):
            target = verify_handle(self.ctrl, expected_uid=changes[0].uid,
                                   driver=self.driver, operation=Operation.SETTING)
            result = vader5.write_config(
                self.ctrl, wanted, expected_uid=target.uid, expected_slot=self.baseline.cfg_id,
                expected_config=self.baseline, publish_recovery=publish,
                save=self.save, cancelled=self.cancelled, dispatched=self.dispatched)
        return SettingResult(target, changes, tuple(result.settings().items()), result, published, self.save)
