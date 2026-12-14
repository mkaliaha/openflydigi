# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 identification, diagnostics and mapping checks for the Vader 5 Pro 7.2.2.8 firmware image.

This is separate from the legacy 7.1 driver and from the Apex 6 editors.
Command 7 advertises mapping protocol 110 even with factory XMUL 1.8 in RAM.
"""
from __future__ import annotations

from functools import partial
from threading import Event
from typing import Callable

from .. import device, gpa6, identity
from ..codecs.gpa6 import inspection, rules
from ..codecs.gpa6.blocks import inspect_block
from ..codecs.gpa6.motors import MotorConfig
from ..domain import builds
from ..domain.devices import Driver, valid_uid as valid_device_uid
from ..domain.vader5 import (
    Config, MappingRefused, plan, validate,
)
from . import bus, gpa6_write
from .native import read_snapshot
from .gpa6_pad import Gpa6Pad


def _build(found):
    if not found["native"]:
        return None
    info = found["info"]
    return builds.vader_for(info["device_type"], info["firmware"][0], info["features_raw"])


def matches(found):
    return _build(found) is not None


class ReadOnly:
    """Keep the original handle's dialect and restrict both paths to diagnostic reads."""

    dialect = "gpa6"

    def __init__(self, ctrl):
        self.claim = ctrl.claim
        if getattr(ctrl, "unnumbered_legacy", False):
            # Controller validated these unnumbered reports at open. Its low-level
            # read adds a synthetic 04 input ID for the legacy packet parsers.
            self.report_layout = gpa6.ReportLayout(0, device.PACKET_LEN, (4,))
            self._send = ctrl._send_report
        elif getattr(ctrl, "dialect", None) == "gpa6":
            self.report_layout = ctrl.report_layout
            self._send = ctrl.send
        else:
            raise identity.WrongDevice("Vader 5 Pro GPA6 requires a native report layout")

    def send(self, report, wait, until=None):
        if report[3] not in (1, 4, 7, 0xa1, 0xa3):
            raise gpa6.ProtocolError("Vader 5 Pro GPA6 only allows diagnostic reads")
        return self._send(report, wait=wait, until=until)


def valid_uid(uid):
    return valid_device_uid(uid, Driver.VADER5)


def identify_reader(ctrl):
    """Return all evidence from the same restricted read on the claimed handle."""
    found = identity.identify(ReadOnly(ctrl))
    return (found, *reader(ctrl, found))


def reader(ctrl, found=None):
    """Recheck native identity, or reuse discovery's command 1 on this handle."""
    transport = ReadOnly(ctrl)
    if found is None:
        found = identity.identify(transport)
    build = _build(found)
    if build is None:
        raise identity.WrongDevice("Vader 5 Pro GPA6 snapshots require a qualified controller build")
    protocol = gpa6.Protocol(transport)
    uid = protocol.uid()
    # Keep the entire wire UUID for selection, including the three padding
    # bytes. A legacy selector for the same physical controller is shorter.
    if not valid_uid(uid):
        raise identity.WrongDevice("unexpected Vader 5 Pro GPA6 UUID")
    versions = protocol.versions()
    if versions != build.versions:
        raise gpa6.ReloadRequired(f"unsupported Vader 5 Pro GPA6 formats {versions}")
    return protocol, uid, versions


def _decode(ram_id, data, versions, *, build):
    if ram_id == 5:
        return inspection.describe(data, rules=build)
    result = inspect_block(ram_id, data, versions)
    if ram_id == 6:
        motors = MotorConfig(data)
        result["decoded_scope"] = "persistent grip and trigger motors"
        result["triggers"] = {}
        for side in ("left", "right"):
            trigger = motors.trigger(side)
            result["triggers"][side] = {"mode": trigger["mode"], "params_hex": trigger["params"].hex()}
    return result


def snapshot_at(path: str, *, expected_uid: str) -> dict:
    """Open only the discovered pad node, then use the restricted diagnostic reader."""
    if path not in bus.find_nodes(device.FAMILY_PAD):
        raise device.DeviceNotFound("Selected Vader 5 Pro interface is unavailable")
    with bus.open_pad(path) as ctrl:
        return snapshot(ctrl, expected_uid=expected_uid)


def snapshot(ctrl, *, expected_uid):
    """Capture only active RAM. Never change slots, apply, save or restore."""
    with ctrl.claim(timeout=0):
        # Discovery already selected the native driver. On a shared 2401
        # receiver, repeat command 1 in GPA6 framing without legacy retries.
        found = identity.identify(ReadOnly(ctrl))
        protocol, uid, versions = reader(ctrl, found)
        if uid != expected_uid:
            raise identity.WrongDevice("selected Vader 5 Pro UUID changed before snapshot")
        decode = partial(_decode, build=rules.from_info(found["info"]))
        data = read_snapshot(protocol, uid, found["info"], versions,
                             schema="openflydigi.vader5.snapshot.v1", decode=decode, recheck_info=True)
        if any(not block["length"] for block in data["blocks"].values()):
            raise gpa6.ProtocolError("empty Vader 5 Pro configuration block")
        data["mock"] = bus.is_mock(getattr(ctrl, "path", ""))
        return data


def _from_snapshot(snapshot):
    source = {key: snapshot["info"][key] for key in ("device_type", "firmware", "features_raw")}
    source.update({key: snapshot[key] for key in ("uid", "mock", "captured_at", "format_versions")})
    source["slot"] = snapshot["active_slot"]
    config = Config({b["ram_id"]: bytes.fromhex(b["data_hex"]) for b in snapshot["blocks"].values()}, source)
    try:
        validate(config)
    except MappingRefused as exc:
        # Advice for live RAM only. A bad import or proposed edit says
        # nothing about the controller's current shortcut settings.
        raise gpa6.ReloadRequired(exc.recovery(config)) from exc
    return config


def read_config(ctrl, *, expected_uid):
    return Gpa6Vader5(ctrl, expected_uid).read()


class _SlotTransport(ReadOnly):
    """Allow one specific A2 on this handle. The profile writer has no A2."""

    def __init__(self, ctrl, slot):
        super().__init__(ctrl)
        self._selection = self.report_layout.wrap(gpa6.frame(0xa2, bytes([slot])))

    def send(self, report, wait, until=None):
        if report != self._selection:
            return super().send(report, wait, until)
        self._selection = None
        return self._send(report, wait=wait, until=until)


class Gpa6Vader5(Gpa6Pad[Config]):
    """Only a restricted reader may qualify native Vader on a shared receiver."""

    def _status_reader(self):
        protocol, uid, _ = reader(self.ctrl)
        if uid != self.uid:
            raise identity.WrongDevice("Selected Vader 5 Pro UUID changed.")
        return protocol

    def snapshot(self):
        return snapshot(self.ctrl, expected_uid=self.uid)

    def from_snapshot(self, capture):
        return _from_snapshot(capture)

    def _plan_editor(self, edit, capture):
        return plan(Config.thaw(edit.baseline), Config.thaw(edit.candidate), save=edit.save)

    def _authorize_switch(self, baseline):
        if baseline is None or baseline.uid != self.uid:
            raise identity.WrongDevice("selected Vader UUID differs from the reviewed configuration")
        validate(Config.thaw(baseline))

    def _selection_transport(self, destination):
        return _SlotTransport(self.ctrl, destination)

    def write_protocol(self, capture, *, check_cancelled, cancelled, dispatched):
        return _write_protocol(self.ctrl, capture, check_cancelled=check_cancelled,
                               cancelled=cancelled, dispatched=dispatched)


def switch_slot(ctrl, slot: int, *, expected_uid: str, expected_config: Config,
                publish_recovery: Callable[[Config], object], cancelled: Event | None = None,
                dispatched: Event | None = None) -> Config:
    def check_cancelled():
        if cancelled is not None and cancelled.is_set():
            raise gpa6.ProtocolError("profile selection cancelled")

    return Gpa6Vader5(ctrl, expected_uid).switch(
        slot, expected_config=expected_config.freeze(), publish_recovery=publish_recovery,
        check_cancelled=check_cancelled, dispatched=dispatched)


class _WriteTransport(ReadOnly):
    """Permit only the configuration commands, under a live identity guard."""

    def __init__(self, ctrl, check, require_identity, cancelled, dispatched):
        super().__init__(ctrl)
        self.check = check
        self.require_identity = require_identity
        self.cancelled = cancelled
        self.dispatched = dispatched
        self.expect(None)

    def expect(self, blocks, record=None):
        self.expected = blocks
        self.record = record
        self.a4_begin_sent = False

    def send(self, report, wait, until=None):
        command = report[3]
        if command not in (0xa0, 0xa4, 0xa7, 0x53):
            return super().send(report, wait, until)
        if command == 0x53 and (report[5] != 0 or report[6] > 1 or report[7] not in (0, 2)):
            raise gpa6.ProtocolError("only persistent Vader trigger vibration is writable")
        # Recheck at begin, commit and abort, even if an A4 transfer lost
        # its ACK. Offset-addressed data chunks only fill the staging buffer.
        expected = None
        if command == 0xa4 and report[5] == 3:
            # A conflicting remap must not prevent discarding staged bytes.
            self.check()
        elif command != 0xa4 or report[5] != 1:
            if self.expected is None:
                raise gpa6.ProtocolError("missing pre-write Vader configuration")
            expected = self.expected
            self.check(expected)
        # Another receiver peer can expose identical fingerprints. Finish
        # every dispatch check with this handle's build and full UID, even
        # for a chunk retry, a guarded reversal or staging cleanup.
        self.require_identity(expected)
        # The desktop selection can change while verifying the recovery file
        # and reading the pad. Once started, finish or roll back on this handle.
        if self.cancelled is not None:
            if self.cancelled.is_set():
                raise gpa6.ProtocolError("Vader write cancelled before transmission")
            self.cancelled = None
        # A4 begin, chunks and abort only affect the staging buffer. Journal
        # and mark the first possible mutation even if its reply is lost.
        if command != 0xa4 or report[5] == 2:
            if self.dispatched is not None:
                self.dispatched.set()
                self.dispatched = None
            if self.record is not None:
                self.record()
                self.record = None
        if command == 0xa4 and report[5] == 0:
            self.a4_begin_sent = True
        return self._send(report, wait=wait, until=until)


def _write_protocol(ctrl, capture, *, check_cancelled, cancelled, dispatched):
    """Grant narrowly scoped access after the Vader planner and build checks."""
    if check_cancelled is not None:
        raise TypeError("Vader cancellation requires the selection event")
    source = {**capture["info"], "uid": capture["uid"]}
    slot = capture["active_slot"]
    reader = gpa6.Protocol(ReadOnly(ctrl))

    build = rules.from_info(source)

    def check_state():
        state = reader.config_state()
        if state[0] != slot or any(state[i + 1] != crc for i, crc in
                enumerate(capture["slot_crc16"]) if i != slot):
            raise gpa6.ReloadRequired("Vader active slot or another profile changed during write")
        return state

    def require_identity(blocks=None):
        info = reader.info()
        if (info["device_type"] != source["device_type"] or info["features_raw"] != source["features_raw"]
                or list(info["firmware"]) != source["firmware"]):
            raise identity.WrongDevice("Vader identity or firmware changed during write")
        # A local edit can finish during the last build query. Abort and
        # chunks do not mutate active RAM or require a matching baseline.
        if blocks is not None:
            gpa6_write.check_active(check_state(), slot, blocks, build)
        if reader.uid() != source["uid"]:
            raise identity.WrongDevice("Vader identity changed during write")

    def check(blocks=None):
        require_identity()
        state = check_state()
        # Keep the versions check between this A1 and Save's own slot query.
        if reader.versions() != tuple(capture["format_versions"]):
            raise gpa6.ReloadRequired("Vader configuration formats changed during write")
        if blocks is not None:
            gpa6_write.check_ram(reader, slot, blocks)
        return state

    transport = _WriteTransport(ctrl, check, require_identity, cancelled, dispatched)
    return gpa6_write.WriteProtocol(
        gpa6.Protocol(transport), check, reader.read_ram,
        build=build,
        verify_staged=True, recovery_required=True, arm_step_guard=transport.expect)


def write_config(ctrl, config: Config, *, expected_uid: str, expected_slot: int, expected_config: Config,
                 publish_recovery: Callable[[Config], object], save: bool = False,
                 cancelled: Event | None = None, dispatched: Event | None = None) -> Config:
    """Write only the state the user reviewed, after a fresh recovery backup.

    Verify every command against all four blocks. Reverse only our own exact
    intermediate states. A7 is a separate, deferred operation and cannot be
    undone or safely repeated after a lost acknowledgment.
    """
    if type(expected_slot) is not int or expected_slot not in range(4) or type(save) is not bool:
        raise ValueError("expected an active slot in 0..3 and a boolean save flag")
    proposal = plan(expected_config, config, save=save)
    if proposal.before.slot != expected_slot or proposal.before.uid != expected_uid:
        raise gpa6.ProtocolError("selected Vader UUID or slot differs from the reviewed configuration")
    with ctrl.claim(timeout=0):
        pad = Gpa6Vader5(ctrl, expected_uid)
        return pad._execute(pad.snapshot(), proposal, publish_recovery=publish_recovery,
                            cancelled=cancelled, dispatched=dispatched)
