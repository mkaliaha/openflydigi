# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bind reviewed GPA6 operations to the original connection and its lifetime."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Any, Callable

from flydigi import device, gpa6, identity
from flydigi.application.settings import SettingChange
from flydigi.codecs.gpa6.profiles import Gpa6Config
from flydigi.domain.devices import Connection, Driver, OperationCancelled, valid_uid
from flydigi.domain.gpa6_profile import Snapshot
from flydigi.storage.catalog import Catalog

from . import gpa6_jobs as jobs
from .gpa6_jobs import (EditorWrite, FactoryReset, Gpa6Request, Poll, Publish, Read, Restore, Result,
                        Session, Setting, Switch)
from .settings import SettingsRequest, settings_failure


@dataclass
class Recovery:
    """Track only the file actually published under the driver's claim."""
    path: Path | None = None

    def publisher(self, driver: Driver, action: str) -> Publish:
        publish = Catalog(driver).publisher(action)

        def save(before: Gpa6Config) -> Path:
            try:
                self.path = publish(before)
            except OSError as exc:
                # A failed publication stops dispatch. A filesystem error
                # says nothing about the health of the controller connection.
                raise ValueError(f"Could not create the recovery copy. No changes were sent. {exc}") from exc
            return self.path

        return save


EditorHandle = Callable[[Driver, str, str], Any]


def run_request(request: Gpa6Request, *, path: str, cancelled: Event, dispatched: Event,
                recovery: Recovery, verify_global: bool = False,
                cached: EditorHandle,
                check_cancelled: Callable[[], None],
                stop: Event | None = None, ready: Callable[[], None] | None = None) -> Result:
    """Resolve the session on the worker. Never fall back to another controller."""
    driver, uid, op = request.driver, request.uid, request.operation
    pad_type = jobs.PAD_TYPES.get(driver)
    if pad_type is None or not valid_uid(uid, driver):
        raise identity.WrongDevice("Expected the selected controller's complete UUID.")
    publish: Publish | None = None
    if isinstance(op, (EditorWrite, Setting, Switch, Restore, FactoryReset)):
        action = "switch" if isinstance(op, Switch) else "restore" if isinstance(op, Restore) else "edit"
        publish = recovery.publisher(driver, action)
    check_cancelled()
    ctrl = cached(driver, uid, path)
    check_cancelled()
    session = Session(pad_type(ctrl, uid), check_cancelled=None if isinstance(op, Setting) else check_cancelled,
                      cancelled=cancelled, dispatched=dispatched, publish_recovery=publish,
                      stop=stop, ready=ready, verify_global=verify_global)
    return jobs.dispatch(request, session)


@dataclass(frozen=True, eq=False)
class Gpa6Job:
    """One immutable editor request and its queue-owned lifetime signals."""
    request: Gpa6Request
    path: str = ""
    preserve_edits: bool = False
    background: bool = False
    settings_request: SettingsRequest | None = None
    cancelled: Event = field(init=False)
    dispatched: Event = field(init=False, default_factory=Event)
    done: Event = field(init=False, default_factory=Event)

    def __post_init__(self) -> None:
        request, settings_request = self.request, self.settings_request
        op = request.operation
        if not isinstance(op, (Poll, Read, EditorWrite, Switch, Setting, FactoryReset)):
            raise ValueError("Expected a GPA6 profile operation")
        if self.background and not isinstance(op, (Poll, Read)):
            raise ValueError("A write cannot run as a background check")
        if isinstance(op, Setting):
            op.validate_route(request.driver)
            if settings_request is None:
                raise ValueError("Settings must retain the selected controller generation")
            target = settings_request.target
            if (target.driver is not request.driver
                    or target.uid != request.uid or settings_request.change is not op.change
                    or settings_request.baseline is not op.baseline):
                raise ValueError("Expected the original controller settings request")
        elif settings_request is not None:
            raise ValueError("Expected a controller settings edit")
        object.__setattr__(self, "cancelled", settings_request.target.retired if settings_request else Event())

    @property
    def uses_selection(self) -> bool:
        return self.request.connection is Connection.SELECTION

    @property
    def operation(self) -> Poll | Read | EditorWrite | Switch | Setting | FactoryReset:
        op = self.request.operation
        assert isinstance(op, (Poll, Read, EditorWrite, Switch, Setting, FactoryReset))
        return op

    @property
    def uid(self) -> str:
        return self.request.uid

    @property
    def driver(self) -> Driver:
        return self.request.driver

    @property
    def mutates(self) -> bool:
        return isinstance(self.operation, (EditorWrite, Switch, Setting, FactoryReset))

    @property
    def action(self) -> str:
        op = self.operation
        if isinstance(op, Poll):
            return "poll"
        if isinstance(op, Read):
            return "verify" if self.background else "read"
        if isinstance(op, Switch):
            return "switch"
        if isinstance(op, FactoryReset):
            return "factory reset"
        if isinstance(op, Setting):
            return "setting"
        return "lighting" if op.lighting else "profile"

    @property
    def baseline(self) -> Snapshot | None:
        op = self.operation
        return op.baseline if isinstance(op, (Switch, EditorWrite, Setting, FactoryReset)) else None

    @property
    def candidate(self) -> Snapshot | None:
        op = self.operation
        return op.candidate if isinstance(op, EditorWrite) else None

    @property
    def save(self) -> bool:
        op = self.operation
        return isinstance(op, EditorWrite) and op.save

    @property
    def setting(self) -> SettingChange | None:
        op = self.operation
        return op.change if isinstance(op, Setting) else None

    def execute(self, *, selector: str, unverified: set[str], recovery: Recovery,
                profile_matches: Callable[[str], bool], cached: EditorHandle,
                check_cancelled: Callable[[], None]) -> jobs.Status | jobs.Profile | jobs.Observation | jobs.ResetResult | EditorFailure:
        """Run once and settle the worker's write guard before the next queued request."""
        def check() -> None:
            check_cancelled()
            if self.cancelled.is_set():
                raise OperationCancelled("Selection retired before dispatch.")

        try:
            check()
            if self.mutates:
                if self.uses_selection:
                    if self.settings_request is not None:
                        self.settings_request.target.check_selection(selector)
                    elif not profile_matches(self.uid):
                        raise gpa6.ReloadRequired("Controller changed or state unverified. Reload before writing.")
                require_verified(self.uid, unverified)
            reply = run_request(self.request, path=self.path, cancelled=self.cancelled,
                                dispatched=self.dispatched, recovery=recovery, verify_global=self.uid in unverified,
                                cached=cached, check_cancelled=check)
            if not self.mutates:
                check()
            verified = self._verify(reply)
            if isinstance(self.operation, Read) and not (self.background or self.preserve_edits):
                unverified.discard(self.uid)
            return verified
        except Exception as exc:
            # Unknown post-dispatch state blocks every editor on the same
            # controller, even after a reconnect or a successful passive read.
            uncertain = jobs.mutation_uncertain(self.operation, exc, dispatched=self.dispatched.is_set())
            if uncertain:
                unverified.add(self.uid)
            reload_required = (uncertain or self.background or isinstance(self.operation, Poll)
                               or isinstance(exc, (gpa6.ReloadRequired, identity.WrongDevice,
                                                   device.DeviceNotFound, OSError)))
            disconnected = lost_connection(exc)
            if self.uses_selection and self.settings_request is not None:
                _, disconnected = settings_failure(exc)
            return EditorFailure(exc, reload_required, uncertain, disconnected,
                                 notify_global=uncertain and isinstance(self.operation, jobs.CurrentSetting))

    def _verify(self, reply: Result) -> jobs.Status | jobs.Profile | jobs.Observation | jobs.ResetResult:
        """A missing or mismatched readback must never release the write guard."""
        if isinstance(self.operation, Poll):
            if not isinstance(reply, jobs.Status):
                raise ValueError("Missing controller status.")
            return reply
        if isinstance(self.operation, Setting):
            if not isinstance(reply, jobs.Observation):
                raise ValueError("Missing controller settings read-back.")
            if not reply.confirmed:
                raise gpa6.ReloadRequired("Controller setting read-back differed.")
            if reply.snapshot is None or reply.snapshot.uid != self.uid:
                raise identity.WrongDevice("Controller changed during settings read-back.")
            return reply
        if isinstance(self.operation, FactoryReset):
            if not isinstance(reply, jobs.ResetResult) or reply.snapshot.uid != self.uid or reply.snapshot.slot != 0:
                raise gpa6.ReloadRequired("Factory Reset unverified. Missing profile 1 on the original controller.")
            return reply
        if not isinstance(reply, jobs.Profile):
            raise ValueError("Missing controller profile read-back.")
        if reply.snapshot is None or reply.snapshot.uid != self.uid:
            raise identity.WrongDevice("Controller changed during read-back.")
        return reply


@dataclass(frozen=True)
class EditorFailure:
    error: Exception
    reload_required: bool
    uncertain: bool
    disconnected: bool
    # A standalone edit has no owning profile to invalidate on settlement.
    notify_global: bool


def require_verified(uid: str, unverified: set[str]) -> None:
    if uid in unverified:
        raise gpa6.ReloadRequired("Profile state unverified. Reload the controller before writing.")


def lost_connection(exc: Exception) -> bool:
    cause = exc.__cause__ if isinstance(exc, gpa6.ReloadRequired) and exc.__cause__ else exc
    return isinstance(cause, (OSError, device.DeviceNotFound, identity.WrongDevice))
