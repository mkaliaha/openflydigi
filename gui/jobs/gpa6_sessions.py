# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Worker-owned native handle adapters. No dispatch or fallback here."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
from typing import Callable

from flydigi import vader5_live
from flydigi.domain.devices import Driver
from flydigi.domain.native import RestoreScope, Snapshot
from flydigi.domain.vader5 import Config
from flydigi.drivers import apex_profiles, feedback, native_live, restore, vader5
from flydigi.drivers.settings import ApexSettings, VaderSettings
from flydigi.storage import apex6 as apex_packages, vader5 as vader_packages, vader5_library

from .gpa6 import Effect, Mutation, Publish, Record, Restore, Session, Setting, Vibration


@dataclass(frozen=True)
class ApexSession(Session):
    """A cached handle uses the queue's selection check, except for A0."""
    driver = Driver.APEX6
    pad_type = apex_profiles.Apex6
    independent_settings = True
    pad: apex_profiles.Apex6

    def require_lifetime(self, op: Mutation) -> None:
        if isinstance(op, Setting):
            if self.cancelled is None or self.dispatched is None or self.check_cancelled is not None:
                raise ValueError("Apex settings require the target's retirement and dispatch signals")
        elif self.check_cancelled is None or self.cancelled is not None or (isinstance(op, Restore) and self.dispatched is not None):
            raise ValueError("Expected the selected Apex handle's cancellation check")

    def settings(self, op: Setting, publish: Publish) -> ApexSettings:
        return ApexSettings(self.pad.ctrl, baseline=op.baseline, cancelled=self.cancelled, dispatched=self.dispatched,
                            publish_recovery=publish)

    def restore(self, op: Restore, publish: Publish) -> Snapshot:
        return restore.apex(self.pad.ctrl, op.review, load=apex_packages.load_package,
                            publish_recovery=publish, check_cancelled=self.check_cancelled)

    def record(self, op: Record, stop: Event, ready: Callable[[], None]) -> Effect:
        if op.seconds is None:
            raise ValueError("Missing Apex recording duration")
        target = native_live.Target(self.pad.uid, op.slot)
        return Effect(native_live.record_apex(self.pad.ctrl, target, stop=stop, seconds=op.seconds, ready=ready))

    def vibrate(self, op: Vibration, stop: Event) -> None:
        with feedback.ProfileVibrationTest(self.pad.ctrl, expected_uid=self.pad.uid,
                                           expected_slot=op.slot, stop=stop) as test:
            native_live.refresh_rumble(test.tick, stop, 10)


@dataclass(frozen=True)
class VaderSession(Session):
    """Each request signals its first dispatch so its owner can wait for settlement."""
    driver = Driver.VADER5
    pad_type = vader5.Gpa6Vader5
    pad: vader5.Gpa6Vader5

    def require_lifetime(self, op: Mutation) -> None:
        if self.cancelled is None or self.dispatched is None or self.check_cancelled is not None:
            raise ValueError("Expected the Vader request's cancellation and dispatch signals")

    def settings(self, op: Setting, publish: Publish) -> VaderSettings:
        if op.baseline is None:
            raise ValueError("Vader settings require a reviewed profile")
        return VaderSettings(self.pad.ctrl, Config.thaw(op.baseline), publish_recovery=publish,
                             save=op.save, cancelled=self.cancelled, dispatched=self.dispatched)

    def restore(self, op: Restore, publish: Publish) -> Snapshot:
        load = (vader5_library.load_package if op.review.package.scope is RestoreScope.VADER_PROFILE
                else vader_packages.load_package)
        return restore.vader(self.pad.ctrl, op.review, load=load, publish_recovery=publish,
                             cancelled=self.cancelled, dispatched=self.dispatched)

    def record(self, op: Record, stop: Event, ready: Callable[[], None]) -> Effect:
        # Keep the restricted reader and its default capture duration.
        duration = {} if op.seconds is None else {"seconds": op.seconds}
        return Effect(vader5_live.record(self.pad.ctrl, expected_uid=self.pad.uid, expected_slot=op.slot,
                                         stop=stop, ready=ready, **duration))

    def vibrate(self, op: Vibration, stop: Event) -> None:
        vader5_live.test_vibration(self.pad.ctrl, expected_uid=self.pad.uid, expected_slot=op.slot, stop=stop)
