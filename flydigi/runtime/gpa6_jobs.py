# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One GPA6 job dispatcher. Only the worker owns handles and cancellation."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
from typing import Any, Callable, Union

from flydigi import identity
from flydigi.application.gpa6_profiles import EditorWrite, FactoryReset
from flydigi.application.restore import Preview
from flydigi.application.settings import SettingChange, rebase_setting, set_setting
from flydigi.codecs.gpa6.wire import CommandRejected
from flydigi.domain.devices import Driver, OperationCancelled, SettingsRoute, valid_uid
from flydigi.domain.gpa6_profile import Snapshot
from flydigi.drivers import feedback, gpa6_live
from flydigi.drivers.apex_profiles import Apex6
from flydigi.drivers.gpa6_pad import Gpa6Pad, switch_rejected
from flydigi.drivers.journal import RolledBack
from flydigi.drivers.settings import GlobalSettings
from flydigi.drivers.vader5 import Gpa6Vader5
from flydigi.storage.catalog import Catalog, reviewed_loader
from .gpa6_reset import ResetResult, reset_and_read

PAD_TYPES: dict[Driver, type[Gpa6Pad[Any]]] = {Driver.APEX6: Apex6, Driver.VADER5: Gpa6Vader5}


@dataclass(frozen=True)
class Poll:
    """Read the active slot and checksums without fetching the current profile."""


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
    """Read the shared settings block when the page has no prior review."""


@dataclass(frozen=True)
class Backup:
    slot: int | None
    name: str = ""
    filename: str = ""
    baseline: Snapshot | None = None


@dataclass(frozen=True)
class Restore:
    review: Preview
    entry: str | None = None

    @property
    def baseline(self) -> Snapshot:
        return self.review.plan.before


@dataclass(frozen=True)
class Record:
    slot: int
    seconds: float = 30


@dataclass(frozen=True)
class Vibration:
    slot: int


Mutation = Union[Switch, EditorWrite, Setting, Restore, FactoryReset]
Operation = Union[Poll, Read, Backup, Mutation, Record, Vibration]
Publish = Callable[[Any], Any]


@dataclass(frozen=True)
class Gpa6Request:
    """One immutable authority. No mutable models, transport or events."""
    driver: Driver
    uid: str
    operation: Operation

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
    file_error: str = ""


@dataclass(frozen=True)
class Observation:
    fields: tuple[tuple[str, bool | int | str], ...]
    confirmed: bool
    snapshot: Snapshot | None
    global_data: bytes | None = None


@dataclass(frozen=True)
class Effect:
    steps: list[dict[str, Any]] | None = None


Result = Union[Status, Profile, Observation, Effect, ResetResult]


def mutation_uncertain(op: Operation, error: BaseException, *, dispatched: bool) -> bool:
    """A lost reply or failed verification cannot authorize a second mutation."""
    if not dispatched or isinstance(error, RolledBack):
        return False
    if isinstance(error, CommandRejected):
        if isinstance(op, FactoryReset) and error.command == 0xaf:
            return False
        if isinstance(op, Setting) and error.command == 0xa0:
            return False
    return not (isinstance(op, Switch) and switch_rejected(error))


@dataclass(frozen=True)
class Session:
    """The queue lends one bound pad and the lifetime of this job."""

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
        if self.cancelled is None or self.dispatched is None:
            raise ValueError("Expected retirement and dispatch signals from the original selection")
        if isinstance(op, Setting):
            if self.check_cancelled is not None:
                raise ValueError("Settings use the original settings selection")
        elif self.check_cancelled is None:
            raise ValueError("Expected the selected handle's lifetime check")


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
        return Effect(gpa6_live.record(session.pad.ctrl, driver=session.pad.driver, expected_uid=session.pad.uid,
                                       expected_slot=op.slot, seconds=op.seconds, stop=stop, ready=session.ready))
    feedback.test_vibration(session.pad, expected_slot=op.slot, stop=stop)
    return Effect()


def dispatch(request: Gpa6Request, session: Session) -> Result:
    """Execute once on the serialized worker. No retry or legacy fallback."""
    driver, uid, op = request.driver, request.uid, request.operation
    pad = session.pad
    if type(pad) is not PAD_TYPES.get(driver) or pad.driver is not driver:
        raise identity.WrongDevice("Selected controller driver changed.")
    if pad.uid != uid or not valid_uid(uid, driver):
        raise identity.WrongDevice("Selected controller UUID changed.")
    session.check()
    if isinstance(op, Poll):
        return Status(pad.status())
    if isinstance(op, Read):
        return Profile(pad.read(verify_global=session.verify_global or op.verify_global).freeze())
    if isinstance(op, Backup):
        observed = pad.read_backup(op.baseline, verify_global=session.verify_global).freeze()
        session.check()
        catalog = Catalog(driver)
        try:
            if op.filename:
                catalog.export(op.filename, observed, full=True, expected_slot=op.slot)
            else:
                catalog.add(observed, expected_slot=op.slot, name=op.name or None)
        except (OSError, ValueError) as exc:
            # The read can still reveal a slot change even when no file was saved.
            error = "That file already exists. Choose a new name." if isinstance(exc, FileExistsError) else str(exc)
            return Profile(observed, error)
        return Profile(observed)
    if isinstance(op, (Record, Vibration)):
        return _effect(op, session)

    # The independent settings endpoint can request a fresh baseline.
    # A live review must follow an edit all the way to A0.
    if not isinstance(op, (EditorWrite, Switch, Setting, Restore, FactoryReset)):
        raise ValueError("Unknown GPA6 operation")
    before = op.baseline
    if isinstance(op, Setting):
        op.validate_route(driver)
    if not isinstance(op, CurrentSetting) and (not isinstance(before, Snapshot) or before.uid != uid):
        raise identity.WrongDevice("The reviewed profile belongs to another controller.")
    if isinstance(op, Setting) and op.change.uid != uid:
        raise identity.WrongDevice("The settings edit belongs to another controller.")
    session.require_lifetime(op)
    if isinstance(op, Setting):
        assert session.dispatched is not None
        result = set_setting(op.change, GlobalSettings(pad, baseline=before, cancelled=session.cancelled,
                                                       dispatched=session.dispatched))
        observed = result.global_data
        assert observed is not None
        # A Device edit only advances RAM 1 in an existing profile review.
        # An independent settings request never manufactures a profile.
        snapshot = rebase_setting(before, op.change, observed) if before is not None else None
        return Observation(result.fields, result.confirmed, snapshot, observed)
    if isinstance(op, EditorWrite):
        verified = pad.write_editor(op, check_cancelled=session.check_cancelled,
                                    cancelled=session.cancelled, dispatched=session.dispatched)
        return Profile(verified.freeze())
    if isinstance(op, Switch):
        verified = pad.switch(op.destination, expected_config=op.baseline,
                              check_cancelled=session.check, dispatched=session.dispatched)
        assert verified is not None
        return Profile(verified.freeze())
    publish = session.publish_recovery
    if not callable(publish):
        raise ValueError("A recovery backup is required before writing")
    if isinstance(op, FactoryReset):
        assert session.dispatched is not None
        return reset_and_read(pad, op, publish_recovery=publish, check_cancelled=session.check,
                              dispatched=session.dispatched)
    if op.entry is not None:
        Catalog(driver).require_entry(op.entry, op.review.package)
    if op.review.plan.save:
        raise ValueError("A desktop restore cannot request Save")
    return Profile(pad.restore(op.review, load=reviewed_loader(op.review.package), publish_recovery=publish,
                               check_cancelled=session.check, dispatched=session.dispatched))
