# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run a validated edit on one existing handle and verify the resulting state."""
from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Callable, Generic, TypeVar

from .. import gpa6, identity, settings
from ..application.settings import SettingCancelled, SettingChange, SettingResult
from ..domain.devices import Driver, Operation
from ..domain.gpa6_profile import Snapshot
from ..domain.settings import GlobalRecovery
from ..codecs.gpa6.blocks import global_config
from ..codecs.gpa6.profiles import Gpa6Config
from . import apex_profiles
from .gpa6_pad import Gpa6Pad
from .access import Handle, verify_handle


def _check_selection(cancelled: Event | None) -> None:
    if cancelled is not None and cancelled.is_set():
        raise SettingCancelled("The selected controller changed before setting dispatch")


def read_settings(ctrl: Handle, *, driver: Driver, expected_uid: str) -> dict:
    """Read a standalone settings page and reject a peer swap during the read.

    The restricted GPA6 reader projects settings from its complete profile review.
    It cannot use this endpoint, even on a handle with the same report framing.
    """
    if driver not in (Driver.LEGACY, Driver.APEX6):
        raise identity.WrongDevice("Unsupported controller settings target.")
    dialect = "gpa6" if driver is Driver.APEX6 else "legacy"
    if getattr(ctrl, "dialect", "legacy") != dialect:
        raise identity.WrongDevice("The selected controller protocol changed.")
    with ctrl.claim(timeout=0):
        verify_handle(ctrl, expected_uid=expected_uid, driver=driver, operation=Operation.INSPECT)
        if driver is Driver.APEX6:
            protocol = gpa6.Protocol(ctrl)
            slot, data = protocol.read_bank(1)
            state = global_config(data, protocol.versions()[0], slot=slot)
        else:
            state = settings.read_status(ctrl)
        if identity.read_uid(ctrl) != expected_uid:
            raise identity.WrongDevice("Selected controller UID changed while reading settings")
        return state


class LegacySettings:
    driver = Driver.LEGACY

    def __init__(self, ctrl: Handle, *, cancelled: Event | None = None, wait: float = 0.5) -> None:
        self.ctrl = ctrl
        self.wait = wait
        self.cancelled = cancelled

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[None]:
        change, = changes
        if getattr(self.ctrl, "dialect", "legacy") != "legacy":
            raise identity.WrongDevice("Expected a legacy controller")
        with self.ctrl.claim():
            target = verify_handle(self.ctrl, expected_uid=change.uid,
                                   driver=self.driver, operation=Operation.SETTING)
            settings.require_model_support(target.observation.code or "", change.name)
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


C = TypeVar("C", bound=Gpa6Config)


class ProfileSettings(Generic[C]):
    """The same full recovery and A0 transaction for every GPA6 controller."""

    supports_batch = True

    def __init__(self, pad: Gpa6Pad[C], *, baseline: Snapshot | None = None,
                 publish_recovery: Callable[[C], Path], save: bool = False,
                 expected_slot: int | None = None, cancelled: Event | None = None,
                 dispatched: Event | None = None) -> None:
        self.pad = pad
        self.driver = pad.driver
        self.baseline = baseline
        self.publish_recovery = publish_recovery
        self.expected_slot = expected_slot
        self.save = save
        self.cancelled = cancelled
        self.dispatched = dispatched

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[C]:
        published: Path | None = None

        def publish(before: C) -> None:
            nonlocal published
            published = self.publish_recovery(before)

        with self.pad.ctrl.claim(timeout=0):
            target = verify_handle(self.pad.ctrl, expected_uid=changes[0].uid,
                                   driver=self.driver, operation=Operation.SETTING)
            _check_selection(self.cancelled)
            result = self.pad.write_settings(changes, baseline=self.baseline, expected_slot=self.expected_slot,
                                             publish_recovery=publish, save=self.save,
                                             cancelled=self.cancelled, dispatched=self.dispatched)
        verified = result.freeze()
        data = verified.block(1)
        fields = global_config(data, verified.source()["format_versions"][0], slot=verified.slot)
        return SettingResult(target, changes, tuple(fields.items()), result, published, self.save, data)
