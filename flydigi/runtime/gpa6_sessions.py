# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bind reviewed GPA6 operations to the original connection and its lifetime."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
from typing import Callable

from flydigi import identity, registry, vader5_live
from flydigi.domain.devices import Driver, valid_uid
from flydigi.domain.native import Snapshot
from flydigi.drivers import apex_profiles, feedback, native_live, restore, vader5
from flydigi.storage.catalog import Catalog, reviewed_loader

from . import gpa6_jobs as jobs
from .gpa6_jobs import (EditorWrite, Effect, NativeRequest, Publish, Record, Restore, Result,
                        Session, Setting, Switch, Vibration)


@dataclass(frozen=True)
class ApexSession(Session):
    """A cached handle uses the queue's selection check, except for A0."""
    driver = Driver.APEX6
    pad_type = apex_profiles.Apex6
    pad: apex_profiles.Apex6

    def restore(self, op: Restore, publish: Publish) -> Snapshot:
        return restore.apex(self.pad.ctrl, op.review, load=reviewed_loader(op.review.package),
                            publish_recovery=publish, check_cancelled=self.check, dispatched=self.dispatched)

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

    def restore(self, op: Restore, publish: Publish) -> Snapshot:
        return restore.vader(self.pad.ctrl, op.review, load=reviewed_loader(op.review.package), publish_recovery=publish,
                             check_cancelled=self.check, dispatched=self.dispatched)

    def record(self, op: Record, stop: Event, ready: Callable[[], None]) -> Effect:
        # Keep the restricted reader and its default capture duration.
        duration = {} if op.seconds is None else {"seconds": op.seconds}
        return Effect(vader5_live.record(self.pad.ctrl, expected_uid=self.pad.uid, expected_slot=op.slot,
                                         stop=stop, ready=ready, **duration))

    def vibrate(self, op: Vibration, stop: Event) -> None:
        vader5_live.test_vibration(self.pad.ctrl, expected_uid=self.pad.uid, expected_slot=op.slot, stop=stop)


def run_request(request: NativeRequest, *, path: str, cancelled: Event, dispatched: Event,
                track: Callable[[Publish], Publish] | None = None, verify_global: bool = False,
                cached: Callable[[str], apex_profiles.Apex6] | None = None,
                check_cancelled: Callable[[], None] | None = None,
                stop: Event | None = None, ready: Callable[[], None] | None = None) -> Result:
    """Resolve the session on the worker. Never fall back to another controller."""
    driver, uid, op = request.driver, request.uid, request.operation
    if not valid_uid(uid, driver):
        raise identity.WrongDevice("Expected the selected controller's complete UUID.")
    publish: Publish | None = None
    if isinstance(op, (EditorWrite, Setting, Switch, Restore)):
        action = "switch" if isinstance(op, Switch) else "restore" if isinstance(op, Restore) else "edit"
        publish = Catalog(driver).publisher(action)
        if track is not None:
            publish = track(publish)
    if check_cancelled is not None:
        check_cancelled()
    if driver is Driver.APEX6 and cached is not None:
        pad = cached(uid)
        if isinstance(op, Setting):
            return jobs.dispatch(request, ApexSession(pad, cancelled=cancelled, dispatched=dispatched,
                                                 publish_recovery=publish))
        return jobs.dispatch(request, ApexSession(pad, check_cancelled=check_cancelled, dispatched=dispatched,
                                             publish_recovery=publish, verify_global=verify_global,
                                             stop=stop, ready=ready))
    if driver is not Driver.VADER5 or not path:
        raise ValueError("Missing selected controller connection.")
    with registry.open_pad(path) as ctrl:
        if check_cancelled is not None:
            check_cancelled()
        session = VaderSession(vader5.Gpa6Vader5(ctrl, uid), cancelled=cancelled,
                               dispatched=dispatched, publish_recovery=publish, stop=stop,
                               ready=ready, verify_global=verify_global)
        return jobs.dispatch(request, session)
