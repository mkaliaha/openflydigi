# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One claimed configuration workflow for controllers speaking GPA6."""
from __future__ import annotations

from abc import ABC, abstractmethod
from threading import Event
from typing import Any, Callable, Generic, TypeVar, final

from .. import gpa6, identity
from ..application.gpa6_profiles import BatchWrite, EditorWrite, FactoryReset, plan_active, plan_switch
from ..application.restore import Preview
from ..application.settings import SettingChange, plan_settings
from ..codecs.gpa6 import rules
from ..codecs.gpa6.profiles import Gpa6Config
from ..domain.devices import Driver, Operation
from ..domain.gpa6_profile import Package, Plan, RestoreScope, Snapshot
from . import gpa6_write
from .gpa6_capture import Capture, ReadOnly, active_state, checked_global, ram, source, verified_uid
from .gpa6_editor import Gpa6Editor

C = TypeVar("C", bound=Gpa6Config)
Check = Callable[[], None]


def switch_rejected(error: BaseException) -> bool:
    """Only a refusal of selection itself proves the outgoing slot stayed active."""
    return isinstance(error, gpa6.CommandRejected) and error.command == 0xa2


class _OneShot(ReadOnly):
    """Allow one exact switch or reset report in addition to diagnostic reads."""

    def __init__(self, ctrl: Any, frame: bytes) -> None:
        super().__init__(ctrl)
        self._allowed: bytes | None = self.report_layout.wrap(frame)

    def send(self, report: bytes, wait: float, until: Any = None) -> list[bytes]:
        if report != self._allowed:
            return super().send(report, wait, until)
        self._allowed = None
        return self._send(report, wait=wait, until=until)


class _Selection(gpa6.Protocol):
    """Run the last checks inside select_slot, immediately before its sole A2."""

    def __init__(self, transport: Any, capture: Capture, check_cancelled: Check | None,
                 dispatched: Event | None) -> None:
        super().__init__(transport)
        self.capture = capture
        self.cancel = check_cancelled
        self.signal = dispatched
        self.sent = False

    def check_destination(self, when: str = "before dispatch", *, staging: bool = False) -> None:
        capture = self.capture
        gpa6_write.check_ram(self, capture["active_slot"], ram(capture))
        if self.versions() != tuple(capture["format_versions"]):
            raise gpa6.ReloadRequired("Profile formats changed after recovery backup")
        # A shortcut can complete during the build query. Keep A1 directly
        # before the full UID, which also rejects a peer with identical RAM.
        info = self.info()
        if (any(info[key] != capture["info"][key] for key in ("device_type", "features_raw"))
                or list(info["firmware"]) != capture["info"]["firmware"]):
            raise identity.WrongDevice("Controller or firmware changed before profile switch")
        if self.config_state() != active_state(capture):
            raise gpa6.ReloadRequired("Profile state changed after recovery backup")
        if self.uid() != capture["uid"]:
            raise identity.WrongDevice("Controller changed before profile switch")

    def check_dispatch(self, *, staging: bool = False) -> None:
        if self.cancel is not None:
            self.cancel()
        self.sent = True
        if self.signal is not None:
            self.signal.set()


class Gpa6Pad(ABC, Generic[C]):
    """Configuration operations bound to one original handle and full wire UID.

    Adapters supply qualification, transport permissions and configuration
    layouts. File policy stays with the caller. A snapshot of active RAM
    always includes globals even for a portable profile that excludes them.
    """

    driver: Driver
    config_type: type[C]
    recovery_required: bool

    def __init__(self, ctrl: Any, uid: str) -> None:
        self.ctrl = ctrl
        self.uid = uid

    @property
    def reader(self) -> gpa6.Protocol:
        return gpa6.Protocol(ReadOnly(self.ctrl))

    @final
    def status(self) -> tuple[int, ...]:
        """Observe A1 without selecting a slot or fetching the profile."""
        with self.ctrl.claim(timeout=0):
            protocol = self.reader
            state = protocol.config_state()
            # A receiver can keep its handle while a peer takes over.
            if verified_uid(protocol, self.driver) != self.uid:
                raise identity.WrongDevice("Selected controller UUID changed during status read.")
            return state

    @abstractmethod
    def _capture(self, operation: Operation | None) -> Capture:
        """Qualify the handle before reading all four active domains."""

    @final
    def snapshot(self, *, operation: Operation | None = None) -> Capture:
        return gpa6_write.read_retry(self._capture, operation)

    @final
    def from_snapshot(self, capture: Capture) -> C:
        """Only active reads may attach advice about the current slot."""
        return self.config_type.from_active(ram(capture), source(capture))

    def _check_switch_review(self, baseline: Snapshot | None) -> None:
        """A restricted transport can additionally require a prior full review."""
        if baseline is not None and baseline.uid != self.uid:
            raise identity.WrongDevice("Selected controller differs from the reviewed profile")

    @final
    def factory_reset(self, review: FactoryReset, *, publish_recovery: Callable[[C], object],
                      check_cancelled: Check, dispatched: Event) -> None:
        """Issue AF FF once. Its reply precedes storage changes and restart."""
        baseline = review.baseline
        if baseline.uid != self.uid:
            raise identity.WrongDevice("Factory Reset was reviewed on another controller")
        with self.ctrl.claim(timeout=0):
            check_cancelled()
            capture = self.snapshot(operation=Operation.FACTORY_RESET)
            before = self.from_snapshot(capture)
            if not before.freeze().same_baseline(baseline):
                raise gpa6.ReloadRequired("Controller or profile changed. Review Factory Reset again.")
            publish_recovery(before)
            # File I/O can outlive a wireless peer. The second capture ends
            # with a build check and a full wire UUID on this same claim.
            fresh = self.snapshot(operation=Operation.FACTORY_RESET)
            if (active_state(fresh) != active_state(capture)
                    or not self.from_snapshot(fresh).freeze().same_baseline(baseline)):
                raise gpa6.ReloadRequired("Configuration changed during backup. Review Factory Reset again.")
            protocol = gpa6.Protocol(_OneShot(self.ctrl, gpa6.frame(0xaf, b"\xff")))
            check_cancelled()
            dispatched.set()
            if protocol.ask(0xaf, 1, b"\xff") != b"\0":
                raise gpa6.ProtocolError("Unexpected Factory Reset reply")

    @abstractmethod
    def _editor(self, *, check_cancelled: Check | None, dispatched: Event | None) -> Gpa6Editor:
        """Grant the writer only its permitted transport and identity checks."""

    @final
    def write_protocol(self, capture: Capture, *, check_cancelled: Check | None,
                       dispatched: Event | None) -> gpa6_write.WriteProtocol:
        # Retry only identification. Binding a stale capture and dispatching
        # persistent commands remain outside the retry boundary.
        editor = gpa6_write.read_retry(self._editor, check_cancelled=check_cancelled, dispatched=dispatched)
        return editor.bind(capture, recovery_required=self.recovery_required)

    @final
    def read(self, *, verify_global: bool = False) -> C:
        capture = self.snapshot()
        if verify_global:
            # A portable profile can omit globals, but an uncertain write
            # cannot be cleared without verifying that block too.
            checked_global(capture)
        return self.from_snapshot(capture)

    @final
    def write_editor(self, edit: EditorWrite | BatchWrite, *, publish_recovery: Callable[[C], object],
                     check_cancelled: Check | None = None, cancelled: Event | None = None,
                     dispatched: Event | None = None) -> C:
        if self.uid != edit.baseline.uid:
            raise identity.WrongDevice("Controller changed. Reload before writing.")
        if not callable(publish_recovery):
            raise ValueError("A recovery backup is required before writing")
        with self.ctrl.claim(timeout=0):
            capture = self.snapshot()
            plan = plan_active(self.driver, edit)
            return self._execute(capture, plan, publish_recovery=publish_recovery,
                                 check_cancelled=check_cancelled, cancelled=cancelled,
                                 dispatched=dispatched)

    @final
    def write_settings(self, changes: tuple[SettingChange, ...], *, baseline: Snapshot | None,
                       expected_slot: int | None, publish_recovery: Callable[[C], object],
                       save: bool, cancelled: Event | None, dispatched: Event | None) -> C:
        if type(save) is not bool or not callable(publish_recovery):
            raise ValueError("A settings transaction requires explicit Save intent and recovery")
        with self.ctrl.claim(timeout=0):
            capture = self.snapshot()
            checked_global(capture)
            current = self.from_snapshot(capture).freeze()
            if ((baseline is not None and not current.same_baseline(baseline))
                    or (expected_slot is not None and current.slot != expected_slot)):
                raise gpa6.ReloadRequired("Configuration or slot changed before settings edit. Reload the profile.")
            # A7 may require a layout migration. An ordinary A0 never does.
            save_plan = plan_active(self.driver, EditorWrite(current, current, False, True)) if save else None
            plan = plan_settings(current, changes, save_plan=save_plan)
            return self._execute(capture, plan, publish_recovery=publish_recovery,
                                 cancelled=cancelled, dispatched=dispatched)

    @final
    def restore(self, review: Preview, *, load: Callable[[str], Package], publish_recovery: Callable[[C], object],
                check_cancelled: Check | None = None, cancelled: Event | None = None,
                dispatched: Event | None = None) -> Snapshot:
        """Reopen the reviewed package under the claim and recompute every step."""
        package = review.package
        if not isinstance(package.scope, RestoreScope) or package.scope.driver is not self.driver:
            raise ValueError("Restore scope differs from the selected controller")
        if review.plan.before.uid != self.uid:
            raise identity.WrongDevice("Restore review belongs to a different controller")
        if not callable(publish_recovery):
            raise ValueError("A recovery backup is required before restoring")

        def publish(before: C) -> None:
            publish_recovery(before)
            # Writing the recovery file may block. Do not silently restore a replaced package.
            if load(package.path) != package:
                raise ValueError("Profile package changed during recovery. Review it again before restoring.")

        with self.ctrl.claim(timeout=0):
            capture = self.snapshot()
            live = self.from_snapshot(capture).freeze()
            # Even a no-op must verify the exact file and destination.
            plan = review.verify(load(package.path), live)
            result = self._execute(capture, plan, publish_recovery=publish, check_cancelled=check_cancelled,
                                   cancelled=cancelled, dispatched=dispatched)
            return result.freeze()

    @final
    def _execute(self, capture: Capture, plan: Plan, *,
                 publish_recovery: Callable[[C], object] | None = None,
                 check_cancelled: Check | None = None, cancelled: Event | None = None,
                 dispatched: Event | None = None) -> C:
        """Apply a model-validated plan under the same claim as capture."""
        if plan.save:
            checked_global(capture)
        return gpa6_write.execute(self, capture, plan, publish_recovery=publish_recovery,
                                  check_cancelled=check_cancelled, cancelled=cancelled,
                                  dispatched=dispatched)

    @final
    def switch(self, slot: int, *, expected_config: Snapshot | None,
               publish_recovery: Callable[[C], object], expected_slot: int | None = None,
               check_cancelled: Check | None = None, dispatched: Event | None = None) -> C:
        """Back up outgoing RAM, select once and verify the full destination."""
        with self.ctrl.claim(timeout=0):
            self._check_switch_review(expected_config)
            capture = self.snapshot(operation=Operation.SWITCH)
            before = self.from_snapshot(capture)
            original = checked_global(capture)
            baseline = before.freeze()
            plan = plan_switch(baseline, slot, expected_slot=expected_slot, expected_config=expected_config)
            if plan.before.slot == slot:
                return before

            verify_crc = rules.from_info(capture["info"]).verify_mapping_crc
            mapping = baseline.block(5)
            if verify_crc:
                gpa6.check_mapping_crc(active_state(capture), mapping, "before switch")
            publish_recovery(before.copy())

            # A user prompt or file write can outlive the controller. Check
            # the full bytes again before granting a transport permission.
            fresh = self.snapshot()
            if (not self.from_snapshot(fresh).freeze().same_baseline(baseline)
                    or original != checked_global(fresh) or active_state(capture) != active_state(fresh)):
                raise gpa6.ReloadRequired("Configuration changed after recovery backup")

            transport = _OneShot(self.ctrl, gpa6.frame(0xa2, bytes([slot])))
            protocol = _Selection(transport, fresh, check_cancelled, dispatched)
            outgoing = capture["active_slot"]
            try:
                ack = protocol.select_slot(slot, previous=outgoing)
                # A2 can acknowledge before the outgoing profile is flushed.
                # A zero inactive CRC is ambiguous on a factory slot.
                crc = capture["slot_crc16"][outgoing]
                if verify_crc and ack[1 + outgoing] != crc:
                    raise gpa6.ProtocolError("Outgoing mapping changed during switch")
                observed = self.snapshot()
                after = self.from_snapshot(observed)
                result = after.freeze()
                plan.verify_destination(result)
                if original != checked_global(observed):
                    raise gpa6.ProtocolError("Global settings changed during switch")
                if verify_crc:
                    stored = observed["slot_crc16"][outgoing]
                    if stored and stored != crc:
                        raise gpa6.ProtocolError("Outgoing mapping changed after switch acknowledgment")
                    gpa6.check_mapping_crc(active_state(observed), result.block(5), "after switch")
                return after
            except Exception as exc:
                # A refusal of a later read is still an ambiguous selection.
                if not protocol.sent or switch_rejected(exc):
                    raise
                raise gpa6.ReloadRequired(f"Profile switch unconfirmed. Reload the active profile. {exc}") from exc
