# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One claimed configuration workflow for controllers speaking GPA6."""
from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from threading import Event
from typing import Any, Callable, Generic, Iterator, TypeVar, final

from .. import gpa6, identity
from ..application.gpa6_profiles import BatchWrite, EditorWrite, FactoryReset, plan_active, plan_switch
from ..application.restore import Preview
from ..application.settings import SettingChange, plan_settings
from ..codecs.gpa6 import rules
from ..codecs.gpa6.blocks import RAM_BLOCKS, global_config
from ..codecs.gpa6.profiles import Gpa6Config
from ..domain.devices import Driver, Operation
from ..domain.gpa6_profile import Package, Plan, RestoreScope, Snapshot
from . import bus, gpa6_capture, gpa6_write
from .gpa6_capture import Capture, ReadOnly, active_state, build_id, checked_global, ram, source, verified_uid
from .gpa6_editor import Gpa6Editor
from .targets import resolve_target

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

    def __init__(self, transport: Any, after_backup: Capture | None, check_cancelled: Check | None,
                 dispatched: Event | None, connection: gpa6_capture.Connection | None) -> None:
        super().__init__(transport)
        self.after_backup = after_backup
        self.cancel = check_cancelled
        self.signal = dispatched
        self.connection = connection
        self.sent = False

    def check_destination(self, when: str = "before dispatch", *, staging: bool = False) -> None:
        if self.after_backup is not None:
            self._recheck_after_backup(self.after_backup)
        if self.connection is not None:
            self.connection.ctrl.check_connected()

    def _recheck_after_backup(self, capture: Capture) -> None:
        gpa6_write.check_ram(self, capture["active_slot"], ram(capture))
        if self.connection is None:
            if self.versions() != tuple(capture["format_versions"]):
                raise gpa6.ReloadRequired("Profile formats changed after recovery backup")
            if build_id(self.info()) != build_id(capture["info"]):
                raise identity.WrongDevice("Controller or firmware changed before profile switch")
        # A physical shortcut can complete during the RAM checks. Keep A1 last.
        if self.config_state() != active_state(capture):
            raise gpa6.ReloadRequired("Profile state changed after recovery backup")
        if self.connection is None and self.uid() != capture["uid"]:
            raise identity.WrongDevice("Controller changed before profile switch")

    def check_dispatch(self, *, staging: bool = False) -> None:
        if self.cancel is not None:
            self.cancel()
        self.sent = True
        if self.signal is not None:
            self.signal.set()

    def select_profile(self, slot: int, before: Snapshot) -> dict[int, bytes]:
        """One A3 per block. The first query also confirms deferred activation."""
        _, settings = self._select_and_confirm(slot, before.slot, first_ram=1)
        return gpa6_capture.read_profile_blocks(self, settings, before)


class Gpa6Pad(ABC, Generic[C]):
    """Configuration operations bound to one original handle and full wire UID.

    Adapters supply qualification, transport permissions and configuration
    layouts. File policy stays with the caller. A snapshot of active RAM
    always includes globals even for a portable profile that excludes them.
    """

    driver: Driver
    config_type: type[C]
    recovery_required: bool

    def __init__(self, ctrl: Any, uid: str, *, connection: gpa6_capture.Connection | None = None) -> None:
        self.ctrl = ctrl
        self.uid = uid
        self.connection = connection

    @property
    def reader(self) -> gpa6.Protocol:
        return gpa6.Protocol(ReadOnly(self.ctrl))

    def bound_reader(self) -> gpa6_capture.Reader | None:
        if self.connection is None:
            return None
        return self.connection.reader(self.ctrl, self.driver, self.uid)

    @final
    def status(self) -> tuple[int, ...]:
        """Observe A1 without selecting a slot or fetching the profile."""
        with self.ctrl.claim(timeout=0):
            protocol = self.reader
            state = protocol.config_state()
            if self.connection is not None:
                self.connection.check(self.ctrl, self.driver, self.uid)
            elif verified_uid(protocol, self.driver) != self.uid:
                raise identity.WrongDevice("Selected controller UUID changed during status read.")
            return state

    @final
    def snapshot(self, *, operation: Operation | None = None, refresh_build: bool = False,
                 switch_review: Snapshot | None = None) -> Capture:
        return gpa6_write.read_retry(gpa6_capture.read, self.ctrl, expected_uid=self.uid,
                                     driver=self.driver, operation=operation, connection=self.connection,
                                     refresh_build=refresh_build, switch_review=switch_review)

    @final
    def from_snapshot(self, capture: Capture) -> C:
        """Only active reads may attach advice about the current slot."""
        return self.config_type.from_active(ram(capture), source(capture))

    def _check_switch_review(self, baseline: Snapshot | None) -> None:
        """A restricted transport can additionally require a prior full review."""
        if baseline is not None and baseline.uid != self.uid:
            raise identity.WrongDevice("Selected controller differs from the reviewed profile")

    def _recheck_after_backup(self, capture: Capture, baseline: Snapshot, operation: Operation) -> Capture:
        """The active slot or its contents can change during file I/O."""
        fresh = self.snapshot(operation=operation)
        if (active_state(fresh) != active_state(capture)
                or not self.from_snapshot(fresh).freeze().same_baseline(baseline)):
            raise gpa6.ReloadRequired("Configuration changed during backup. Review the controller again.")
        return fresh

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
            self._recheck_after_backup(capture, baseline, Operation.FACTORY_RESET)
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
                       dispatched: Event | None) -> Gpa6Editor:
        # Retry only identification. Binding a stale capture and dispatching
        # persistent commands remain outside the retry boundary.
        editor = gpa6_write.read_retry(self._editor, check_cancelled=check_cancelled, dispatched=dispatched)
        editor.bind(capture)
        return editor

    @final
    def read(self, *, verify_global: bool = False) -> C:
        capture = self.snapshot(refresh_build=True)
        if verify_global:
            # A portable profile can omit globals, but an uncertain write
            # cannot be cleared without verifying that block too.
            checked_global(capture)
        return self.from_snapshot(capture)

    @final
    def read_backup(self, baseline: Snapshot | None, *, verify_global: bool = False) -> C:
        """Back up live RAM, using the last controller review only as a byte cache."""
        if self.connection is None:
            return self.read(verify_global=verify_global)
        with self.ctrl.claim(timeout=0):
            reader = self.connection.reader(self.ctrl, self.driver, self.uid)
            settings = reader.protocol.ram_info(1)
            blocks = gpa6_capture.read_profile_blocks(reader.protocol, settings, baseline)
            self.ctrl.check_connected()
            if verify_global:
                global_config(blocks[1], reader.versions[0], slot=settings[0])
            return self.config_type.from_active(blocks, reader.source(settings[0], mock=bus.is_mock(self.ctrl.path)))

    @final
    def write_editor(self, edit: EditorWrite | BatchWrite, *, publish_recovery: Callable[[C], object] | None = None,
                     check_cancelled: Check | None = None, cancelled: Event | None = None,
                     dispatched: Event | None = None) -> C:
        if self.uid != edit.baseline.uid:
            raise identity.WrongDevice("Controller changed. Reload before writing.")
        if isinstance(edit, EditorWrite) and self.connection is not None and publish_recovery is None:
            return self._write_reviewed(edit, gpa6_write.cancellation(check_cancelled, cancelled), dispatched)
        if not callable(publish_recovery):
            raise ValueError("A recovery backup is required before writing")
        return self._write(lambda _: plan_active(self.driver, edit), publish_recovery=publish_recovery,
                           check_cancelled=check_cancelled, cancelled=cancelled, dispatched=dispatched)

    def _write_reviewed(self, edit: EditorWrite, check: Check, dispatched: Event | None) -> C:
        """Verify the desktop's cached bytes on the selected handle under one claim."""
        check()
        before = edit.baseline
        origin = before.source()
        initial = before.blocks()
        if initial.keys() != RAM_BLOCKS.keys() or origin.get("mock") is not bus.is_mock(self.ctrl.path):
            raise gpa6.ReloadRequired("Expected a complete review from this controller.")
        plan = plan_active(self.driver, edit)
        if plan.save:
            global_config(initial[1], origin["format_versions"][0], slot=before.slot)
        # Rebuild from the planned bytes so an upgraded mapping becomes the
        # next edit's baseline. Publish only after every changed CRC matches.
        result = self.config_type.from_active(plan.wanted.blocks(), origin)
        with self.ctrl.claim(timeout=0):
            editor = self._editor(check_cancelled=check, dispatched=dispatched)
            editor.bind_review(origin)
            editor.apply_steps(initial, plan.steps, save=plan.save)
            self.ctrl.check_connected()
        return result

    @final
    def write_settings(self, changes: tuple[SettingChange, ...], *, baseline: Snapshot | None,
                       expected_slot: int | None, publish_recovery: Callable[[C], object],
                       save: bool, cancelled: Event | None, dispatched: Event | None) -> C:
        if type(save) is not bool or not callable(publish_recovery):
            raise ValueError("A settings transaction requires explicit Save intent and recovery")

        def prepare(current: Snapshot) -> Plan:
            if ((baseline is not None and not current.same_baseline(baseline))
                    or (expected_slot is not None and current.slot != expected_slot)):
                raise gpa6.ReloadRequired("Configuration or slot changed before settings edit. Reload the profile.")
            # A7 may require a layout migration. An ordinary A0 never does.
            save_plan = plan_active(self.driver, EditorWrite(current, current, False, True)) if save else None
            return plan_settings(current, changes, save_plan=save_plan)

        return self._write(prepare, publish_recovery=publish_recovery, verify_global=True,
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

        def prepare(before: Snapshot) -> Plan:
            # Even a no-op must verify the exact file and destination.
            return review.verify(load(package.path), before)

        if self.connection is not None and not review.plan.save:
            check = gpa6_write.cancellation(check_cancelled, cancelled)
            with self.ctrl.claim(timeout=0):
                return self._restore_reviewed(review.plan.before, prepare, publish, check, dispatched)
        result = self._write(prepare, publish_recovery=publish, check_cancelled=check_cancelled,
                             cancelled=cancelled, dispatched=dispatched)
        return result.freeze()

    def _restore_reviewed(self, baseline: Snapshot, prepare: Callable[[Snapshot], Plan],
                          publish: Callable[[C], None], check: Check, dispatched: Event | None) -> Snapshot:
        """Verify the reviewed bytes before recovery, then use the desktop write journal."""
        assert self.connection is not None
        slot = baseline.slot
        initial = baseline.blocks()
        if slot is None or initial.keys() != RAM_BLOCKS.keys():
            raise ValueError("Restore requires a complete active profile")
        check()
        reader = self.connection.reader(self.ctrl, self.driver, self.uid, refresh_build=True)
        resolve_target(self.connection.target.observation, Operation.RESTORE)
        try:
            gpa6_write.check_ram(reader.protocol, slot, initial)
        except gpa6.ReloadRequired as exc:
            raise gpa6.ReloadRequired(f"The controller or profile changed before restore. {exc}") from exc
        origin = reader.source(slot, mock=bus.is_mock(self.ctrl.path))
        before = self.config_type.from_active(initial, origin)
        plan = prepare(before.freeze())
        self.ctrl.check_connected()
        if not plan.steps:
            return plan.before

        expected = plan.wanted.blocks()
        result = self.config_type.from_active(expected, origin)
        editor = self._editor(check_cancelled=check, dispatched=dispatched)
        editor.bind_review(origin)
        check()
        publish(before)
        editor.apply_steps(initial, plan.steps)
        # The journal just verified the last block. Check the rest without
        # downloading them again or rolling back a completed restore.
        try:
            remaining = {ram: data for ram, data in expected.items() if ram != plan.steps[-1].ram}
            gpa6_write.check_ram(editor, slot, remaining)
            self.ctrl.check_connected()
        except Exception as exc:
            raise gpa6.ReloadRequired(f"Write verification failed. Reload before continuing. {exc}") from exc
        return result.freeze()

    @final
    def _write(self, prepare: Callable[[Snapshot], Plan], *,
               publish_recovery: Callable[[C], object] | None, verify_global: bool = False,
               check_cancelled: Check | None = None, cancelled: Event | None = None,
               dispatched: Event | None = None) -> C:
        """Review and execute on a fresh capture under a single claim."""
        with self.ctrl.claim(timeout=0):
            capture = self.snapshot()
            if verify_global:
                checked_global(capture)
            return self._execute(capture, prepare, publish_recovery=publish_recovery,
                                 check_cancelled=check_cancelled, cancelled=cancelled, dispatched=dispatched)

    @final
    def _execute(self, capture: Capture, build_plan: Callable[[Snapshot], Plan], *,
                 publish_recovery: Callable[[C], object] | None,
                 check_cancelled: Check | None = None, cancelled: Event | None = None,
                 dispatched: Event | None = None) -> C:
        """Plan, publish recovery, apply and verify under the original capture's claim."""
        before = self.from_snapshot(capture)
        reviewed = before.freeze()
        plan = build_plan(reviewed)
        if plan.save:
            checked_global(capture)
        slot = plan.before.slot
        if slot is None or self.uid != plan.before.uid or not reviewed.same_baseline(plan.before):
            raise gpa6.ReloadRequired("Configuration or slot changed before write. No changes were sent.")
        initial = reviewed.blocks()
        if initial.keys() != RAM_BLOCKS.keys() or set(plan.required_reads) != initial.keys():
            raise ValueError("A full profile write requires all four active RAM blocks")
        expected = {**initial, **plan.wanted.blocks()}
        check = gpa6_write.cancellation(check_cancelled, cancelled)
        editor = self.write_protocol(capture, check_cancelled=check, dispatched=dispatched)
        if plan.steps or plan.save:
            if self.recovery_required and publish_recovery is None:
                raise ValueError("A recovery backup is required before writing")
            if publish_recovery is not None:
                publish_recovery(before.copy())

        editor.apply_steps(initial, plan.steps, save=plan.save)

        # A7 may already be queued. A failed or mismatched final read can never
        # justify repeating it or reversing the preceding verified RAM changes.
        try:
            if self.connection is None:
                editor.verify_identity()
            final = self.snapshot()
            verified = self.from_snapshot(final)
            state = active_state(final)
            editor.check_state(state, "during final verification")
            gpa6_write.check_active(state, slot, expected, editor.rules)
        except Exception as exc:
            raise gpa6.ReloadRequired(f"Write verification failed. Reload before continuing. {exc}") from exc
        if ram(final) != expected or not verified.freeze().same_baseline(plan.wanted):
            raise gpa6.ReloadRequired("Configuration changed after write. Reload before continuing.")
        return verified

    @final
    def switch(self, slot: int, *, expected_config: Snapshot | None,
               publish_recovery: Callable[[C], object] | None = None, expected_slot: int | None = None,
               check_cancelled: Check | None = None, dispatched: Event | None = None) -> C:
        """Select the requested slot once and load its active configuration."""
        with self.ctrl.claim(timeout=0):
            self._check_switch_review(expected_config)
            if publish_recovery is None:
                if self.connection is None or expected_config is None:
                    raise ValueError("Switching without a backup requires a reviewed profile on the selected connection")
                return self._switch_reviewed(slot, expected_config, expected_slot, check_cancelled, dispatched)
            capture = self.snapshot(operation=Operation.SWITCH, switch_review=expected_config)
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
            after_backup = (capture if self.connection is not None else
                            self._recheck_after_backup(capture, baseline, Operation.SWITCH))

            outgoing = capture["active_slot"]
            with self._selection(slot, check_cancelled, dispatched, after_backup=after_backup) as protocol:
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

    def _switch_reviewed(self, slot: int, before: Snapshot, expected_slot: int | None,
                         check_cancelled: Check | None, dispatched: Event | None) -> C:
        """The desktop selects an absolute destination. No outgoing RAM is written by the app."""
        assert self.connection is not None
        reader = self.connection.reader(self.ctrl, self.driver, self.uid)
        resolve_target(self.connection.target.observation, Operation.SWITCH)
        origin = before.source()
        if (before.blocks().keys() != RAM_BLOCKS.keys() or origin["slot"] != before.slot
                or origin["uid"] != reader.uid or origin.get("mock") is not bus.is_mock(self.ctrl.path)
                or build_id(origin) != build_id(reader.found["info"])
                or tuple(origin["format_versions"]) != reader.versions):
            raise gpa6.ReloadRequired("Expected a complete review from this controller.")
        plan_switch(before, slot, expected_slot=expected_slot, expected_config=None)
        if expected_slot is not None and reader.protocol.slot() != expected_slot:
            raise gpa6.ReloadRequired("Active slot changed before switch")
        if slot == before.slot:
            return self.config_type.thaw(before)

        with self._selection(slot, check_cancelled, dispatched) as protocol:
            blocks = protocol.select_profile(slot, before)
            self.ctrl.check_connected()
            global_config(blocks[1], reader.versions[0], slot=slot)
            return self.config_type.from_active(blocks, reader.source(slot, mock=bus.is_mock(self.ctrl.path)))

    @contextmanager
    def _selection(self, slot: int, check_cancelled: Check | None, dispatched: Event | None,
                   *, after_backup: Capture | None = None) -> Iterator[_Selection]:
        """Only an explicit A2 rejection can rule out a switch after dispatch."""
        transport = _OneShot(self.ctrl, gpa6.frame(0xa2, bytes([slot])))
        protocol = _Selection(transport, after_backup, check_cancelled, dispatched, self.connection)
        try:
            yield protocol
        except Exception as exc:
            if not protocol.sent or switch_rejected(exc):
                raise
            raise gpa6.ReloadRequired(f"Profile switch unconfirmed. Reload the active profile. {exc}") from exc
