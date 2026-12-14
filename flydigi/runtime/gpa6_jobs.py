# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One GPA6 job dispatcher. Only the worker owns handles and cancellation."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from threading import Event
from typing import Any, Callable, ClassVar, Union

from flydigi import identity
from flydigi.application.gpa6_profiles import EditorWrite
from flydigi.application.restore import Preview
from flydigi.application.settings import SettingChange, SettingsPort, set_setting
from flydigi.domain.devices import Connection, Driver, OperationCancelled, SettingsRoute, valid_uid
from flydigi.domain.gpa6_profile import Snapshot
from flydigi.drivers.gpa6_pad import Gpa6Pad, switch_rejected
from flydigi.drivers.journal import RolledBack
from flydigi.drivers.settings import ProfileSettings
from flydigi.storage.catalog import reviewed_loader


@dataclass(frozen=True)
class Poll:
    """A1 and identity only. Never fetch the current profile on a timer."""


@dataclass(frozen=True)
class Read:
    verify_global: bool = False


@dataclass(frozen=True)
class Switch:
    baseline: Snapshot
    destination: int


@dataclass(frozen=True)
class Setting:
    change: SettingChange
    baseline: Snapshot | None = None
    save: bool = False

    def validate_route(self, driver: Driver) -> None:
        """A job cannot widen the selected endpoint's settings authority."""
        if self.save:
            raise ValueError("A desktop setting cannot commit a profile")
        if driver.settings is SettingsRoute.COMMAND:
            raise ValueError("Expected a GPA6 settings endpoint")
        if isinstance(self, CurrentSetting):
            if driver.settings is not SettingsRoute.INDEPENDENT or self.baseline is not None:
                raise ValueError("Only an independent settings endpoint may request a fresh review")
        elif not isinstance(self.baseline, Snapshot):
            raise ValueError("Expected the reviewed controller profile")


@dataclass(frozen=True)
class CurrentSetting(Setting):
    """The settings page has no profile review. Capture one under the claim."""


@dataclass(frozen=True)
class Restore:
    review: Preview

    @property
    def baseline(self) -> Snapshot:
        return self.review.plan.before


@dataclass(frozen=True)
class Record:
    slot: int
    seconds: float | None = None


@dataclass(frozen=True)
class Vibration:
    slot: int


Mutation = Union[Switch, EditorWrite, Setting, Restore]
Operation = Union[Poll, Read, Mutation, Record, Vibration]
Publish = Callable[[Any], Any]


@dataclass(frozen=True)
class Gpa6Request:
    """One immutable authority. No mutable models, transport or events."""
    driver: Driver
    uid: str
    operation: Operation

    @property
    def connection(self) -> Connection:
        return self.driver.connection

    @classmethod
    def setting(cls, driver: Driver, uid: str, change: SettingChange, baseline: Snapshot | None) -> Gpa6Request:
        """Only an independent settings endpoint can acquire its own fresh review."""
        if driver.settings is not SettingsRoute.INDEPENDENT:
            raise ValueError("Expected an independent controller settings endpoint")
        edit = Setting(change, baseline) if baseline is not None else CurrentSetting(change)
        return cls(driver, uid, edit)


@dataclass(frozen=True)
class Status:
    state: tuple[int, ...]


@dataclass(frozen=True)
class Profile:
    snapshot: Snapshot


@dataclass(frozen=True)
class Observation:
    fields: tuple[tuple[str, bool | int | str], ...]
    confirmed: bool
    snapshot: Snapshot | None
    global_data: bytes | None = None


@dataclass(frozen=True)
class Effect:
    steps: list[dict[str, Any]] | None = None


Result = Union[Status, Profile, Observation, Effect]


def mutation_uncertain(op: Operation, error: BaseException, *, dispatched: bool) -> bool:
    """A lost reply or failed verification cannot authorize a second mutation."""
    if not dispatched or isinstance(error, RolledBack):
        return False
    return not (isinstance(op, Switch) and switch_rejected(error))


@dataclass(frozen=True)
class Session(ABC):
    """The queue lends one bound driver and the lifetime of this job.

    Handle owners implement the driver-specific ports. Recovery publication
    stays inside the driver's guarded transaction.
    """
    driver: ClassVar[Driver]
    pad_type: ClassVar[type[Gpa6Pad[Any]]]

    pad: Gpa6Pad[Any]
    check_cancelled: Callable[[], None] | None = None
    cancelled: Event | None = None
    dispatched: Event | None = None
    publish_recovery: Publish | None = None
    stop: Event | None = None
    ready: Callable[[], None] | None = None
    verify_global: bool = False

    def check(self) -> None:
        if self.check_cancelled is not None:
            self.check_cancelled()
        if self.cancelled is not None and self.cancelled.is_set():
            raise OperationCancelled("Selection retired before dispatch.")

    def require_lifetime(self, op: Mutation) -> None:
        # The session owns this choice. Supplying different signals cannot
        # replace a cached handle check or waive a request's dispatch event.
        if self.driver.connection is Connection.SELECTION and not isinstance(op, Setting):
            if self.check_cancelled is None or self.cancelled is not None:
                raise ValueError("Expected the selected handle's lifetime check")
        elif self.cancelled is None or self.dispatched is None or self.check_cancelled is not None:
            raise ValueError("Expected retirement and dispatch signals from the original selection")

    def settings(self, op: Setting, publish: Publish) -> SettingsPort[Any]:
        return ProfileSettings(self.pad, baseline=op.baseline, cancelled=self.cancelled,
                               dispatched=self.dispatched, publish_recovery=publish, save=op.save)

    @abstractmethod
    def record(self, op: Record, stop: Event, ready: Callable[[], None]) -> Effect: ...

    @abstractmethod
    def vibrate(self, op: Vibration, stop: Event) -> None: ...


def _effect(op: Record | Vibration, session: Session) -> Effect:
    stop = session.stop
    if stop is None or type(op.slot) is not int or op.slot not in range(4):
        raise ValueError("A live effect requires a stop signal and the active slot")
    if stop.is_set():
        return Effect()
    # The driver keeps the claim and verifies the paired input or output
    # device through Stop.
    if isinstance(op, Record):
        if session.ready is None:
            raise ValueError("A recording needs a readiness callback")
        return session.record(op, stop, session.ready)
    session.vibrate(op, stop)
    return Effect()


def dispatch(request: Gpa6Request, session: Session) -> Result:
    """Execute once on the serialized worker. No retry or legacy fallback."""
    driver, uid, op = request.driver, request.uid, request.operation
    pad = session.pad
    if driver is not session.driver or not isinstance(pad, session.pad_type):
        raise identity.WrongDevice("Selected controller driver changed.")
    if pad.uid != uid or not valid_uid(uid, driver):
        raise identity.WrongDevice("Selected controller UUID changed.")
    session.check()
    if isinstance(op, Poll):
        return Status(pad.status())
    if isinstance(op, Read):
        return Profile(pad.read(verify_global=op.verify_global or session.verify_global).freeze())
    if isinstance(op, (Record, Vibration)):
        return _effect(op, session)

    # The independent settings endpoint can request a fresh baseline.
    # A live review must follow an edit all the way to A0.
    if not isinstance(op, (EditorWrite, Switch, Setting, Restore)):
        raise ValueError("Unknown GPA6 operation")
    before = op.baseline
    if isinstance(op, Setting):
        op.validate_route(driver)
    if not isinstance(op, CurrentSetting) and (not isinstance(before, Snapshot) or before.uid != uid):
        raise identity.WrongDevice("The reviewed profile belongs to another controller.")
    if isinstance(op, Setting) and op.change.uid != uid:
        raise identity.WrongDevice("The settings edit belongs to another controller.")
    publish = session.publish_recovery
    if not callable(publish):
        raise ValueError("A recovery backup is required before writing")
    session.require_lifetime(op)

    if isinstance(op, Switch):
        verified = pad.switch(op.destination, expected_config=op.baseline, publish_recovery=publish,
                              check_cancelled=session.check, dispatched=session.dispatched)
    elif isinstance(op, EditorWrite):
        verified = pad.write_editor(op, publish_recovery=publish, check_cancelled=session.check_cancelled,
                                    cancelled=session.cancelled, dispatched=session.dispatched)
    elif isinstance(op, Restore):
        if op.review.plan.save:
            raise ValueError("A desktop restore cannot request Save")
        return Profile(pad.restore(op.review, load=reviewed_loader(op.review.package), publish_recovery=publish,
                                   check_cancelled=session.check, dispatched=session.dispatched))
    else:
        result = set_setting(op.change, session.settings(op, publish))
        return Observation(result.fields, result.confirmed,
                           result.profile.freeze() if result.profile is not None else None, result.global_data)
    return Profile(verified.freeze())
