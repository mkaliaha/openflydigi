# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run a validated edit on one existing handle and verify the resulting state."""
from __future__ import annotations

import zlib
from pathlib import Path
from threading import Event
from typing import Callable, Generic, TypeVar

from .. import gpa6, identity, settings
from ..application.settings import SettingCancelled, SettingChange, SettingResult
from ..domain.devices import Driver, Operation
from ..domain.gpa6_profile import Snapshot
from ..codecs.gpa6.blocks import global_config, global_field, restorable_global
from ..codecs.gpa6.profiles import Gpa6Config
from .access import Handle, verify_handle
from .gpa6_capture import build_id, qualify
from .gpa6_pad import Gpa6Pad
from .journal import report_restored, rollback_error
from .targets import verified_target


def _check_selection(cancelled: Event | None) -> None:
    if cancelled is not None and cancelled.is_set():
        raise SettingCancelled("The selected controller changed before setting dispatch")


def read_settings(ctrl: Handle, *, driver: Driver, expected_uid: str) -> dict:
    """Read standalone settings and verify the identity on the supplied handle.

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
            return global_config(data, protocol.versions()[0], slot=slot)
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


class _GlobalEditor(gpa6.Protocol):
    """A0 changes one global field. No profile selection, A1 or Save."""

    def __init__(self, ctrl: Handle, uid: str, info: dict, versions: tuple[int, int, int],
                 cancelled: Event | None, dispatched: Event) -> None:
        super().__init__(ctrl)
        self.expected_uid = uid
        self.build = build_id(info)
        self.formats = versions
        self.cancelled = cancelled
        self.dispatched = dispatched
        self.expected: bytes | None = None

    def read_settings(self) -> bytes:
        bank, data = self.read_bank(1)
        global_config(data, self.formats[0], slot=bank)
        return data

    def matching_settings(self, expected: bytes) -> bytes | None:
        # A profile shortcut can change the RAM header without changing a
        # single setting. Compare the payload with the current bank header.
        bank, size, crc = self.ram_info(1)
        data = bytes((1, bank)) + expected[2:]
        if size == len(data) and crc == zlib.crc32(data):
            return data
        # A concurrent change or a delayed update needs the actual bytes.
        observed = self.read_settings()
        return observed if observed[2:] == expected[2:] else None

    def check_destination(self, when: str = "before dispatch", *, staging: bool = False) -> None:
        # A fresh read_bank already verified the full payload and final CRC.
        if self.expected is not None and self.matching_settings(self.expected) is None:
            raise gpa6.ReloadRequired("Controller settings changed before dispatch.")

    def check_dispatch(self, *, staging: bool = False) -> None:
        self.ctrl.check_connected()
        if not self.dispatched.is_set():
            _check_selection(self.cancelled)
            self.dispatched.set()

    def edit(self, change: SettingChange, baseline: Snapshot | None) -> bytes:
        if baseline is None:
            before = self.read_settings()
        else:
            # The page already has all 80 bytes. Check the entire expected
            # block by length and CRC on each side of the field write.
            source = baseline.source()
            if (baseline.uid != self.expected_uid or build_id(source) != self.build
                    or tuple(source["format_versions"]) != self.formats
                    or baseline.global_data is None):
                raise gpa6.ReloadRequired("Controller settings changed since review. Reload before writing.")
            before = baseline.global_data
            global_config(before, self.formats[0], slot=baseline.slot)
        field, region = global_field(change.name)
        old = restorable_global(before, change.name)
        new = int(change.value).to_bytes(len(old), "little")
        if old == new:
            observed = self.matching_settings(before) if baseline is not None else before
            if observed is None:
                raise gpa6.ReloadRequired("Controller settings changed since review.")
            return observed
        wanted = bytearray(before)
        wanted[region] = new
        self.expected = before if baseline is not None else None
        try:
            self.set_global(field, new)
            observed = self.matching_settings(bytes(wanted))
            if observed is None:
                raise gpa6.ProtocolError("Settings read-back differed.")
            return observed
        except BaseException as exc:
            if not self.dispatched.is_set():
                raise
            # A lost acknowledgement can follow a successful A0. Reverse
            # only our exact edit after reading the actual bytes.
            try:
                current = self.read_settings()
                if current[2:] == wanted[2:]:
                    self.expected = None
                    self.set_global(field, old)
                    current = self.read_settings()
                if current[2:] != before[2:]:
                    raise gpa6.ProtocolError("Original settings could not be verified.")
            except Exception as cleanup:
                raise rollback_error(exc, cleanup) from exc
            report_restored(exc)
            raise


class GlobalSettings:
    """One desktop Device edit on the selected, qualified GPA6 handle."""

    def __init__(self, pad: Gpa6Pad, *, baseline: Snapshot | None,
                 cancelled: Event | None, dispatched: Event) -> None:
        self.pad = pad
        self.driver = pad.driver
        self.baseline = baseline
        self.cancelled = cancelled
        self.dispatched = dispatched

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[None]:
        change, = changes
        ctrl = self.pad.ctrl
        if self.dispatched.is_set():
            raise ValueError("A settings operation can only be dispatched once.")
        with ctrl.claim(timeout=0):
            reader = self.pad.bound_reader() or qualify(ctrl, self.driver, expected_uid=self.pad.uid)
            target = verified_target(ctrl, reader.found, reader.uid, driver=self.driver,
                                     expected_uid=change.uid, operation=Operation.SETTING, versions=reader.versions)
            _check_selection(self.cancelled)
            editor = _GlobalEditor(ctrl, target.uid, reader.found["info"], reader.versions,
                                   self.cancelled, self.dispatched)
            observed = editor.edit(change, self.baseline)
            fields = global_config(observed, reader.versions[0])
            return SettingResult(target, changes, tuple(fields.items()), None, global_data=observed)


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
