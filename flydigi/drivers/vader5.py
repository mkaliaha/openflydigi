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
import zlib

from .. import device, gpa6, identity
from ..codecs.gpa6 import inspection, rules
from ..codecs.gpa6.blocks import inspect_block, RAM_BLOCKS
from ..codecs.gpa6.motors import MotorConfig
from ..domain import builds
from ..domain.devices import Driver, valid_uid as valid_device_uid
from ..domain.vader5 import (
    Config, MappingRefused, SOURCE_FIELDS, plan, validate,
)
from . import bus
from .journal import write_profile_steps
from .native import read_snapshot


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
    return _from_snapshot(snapshot(ctrl, expected_uid=expected_uid))


def _require_identity(reader, source):
    """Match the full qualified build and end with the selected 16-byte UID."""
    info = reader.info()
    if (info["device_type"] != source["device_type"] or info["features_raw"] != source["features_raw"]
            or list(info["firmware"]) != source["firmware"] or reader.uid() != source["uid"]):
        raise identity.WrongDevice("Vader identity or firmware changed during write")


def _check_ram(reader, slot, blocks):
    """Recheck the reviewed or intermediate RAM as close to dispatch as possible."""
    # A1 alone cannot detect lighting or motor edits. Check XMUL last so
    # a shortcut completed during any of the other queries is visible.
    for ram in (4, 6, 1, 5):
        data = blocks[ram]
        if reader.ram_info(ram) != (slot, len(data), zlib.crc32(data)):
            name = RAM_BLOCKS[ram]
            raise gpa6.ReloadRequired(f"Vader {name} data or slot changed. Reload the active profile.")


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


def switch_slot(ctrl, slot: int, *, expected_uid: str, expected_config: Config,
                publish_recovery: Callable[[Config], object], cancelled: Event | None = None,
                dispatched: Event | None = None) -> Config:
    """Back up the outgoing slot before explicitly selecting another.

    A2 may flush pending edits even without A7. Never switch back or repeat
    the command on failure. Only publish a verified destination profile.
    """
    if type(slot) is not int or slot not in range(4):
        raise ValueError("expected a profile slot in 0..3")
    validate(expected_config)
    baseline = expected_config.freeze()
    if baseline.uid != expected_uid:
        raise identity.WrongDevice("selected Vader UUID differs from the reviewed configuration")

    def reviewed():
        current = read_config(ctrl, expected_uid=expected_uid)
        if not current.freeze().same_baseline(baseline):
            raise gpa6.ReloadRequired("Vader configuration or slot changed before switch. No switch was sent.")
        return current

    with ctrl.claim(timeout=0):
        before = reviewed()
        if before.cfg_id == slot:
            return before
        publish_recovery(before.copy())
        reviewed()
        protocol = gpa6.Protocol(_SlotTransport(ctrl, slot))
        # A2 can flush all four domains even without an explicit Save.
        _check_ram(protocol, before.cfg_id, before.blocks())
        _require_identity(protocol, before.source)
        if cancelled is not None and cancelled.is_set():
            raise gpa6.ProtocolError("profile selection cancelled")
        try:
            if dispatched is not None:
                dispatched.set()
            ack = protocol.select_slot(slot, previous=before.cfg_id)
            # The ACK can expose a remap between the last check and A2.
            # Once inactive, A1 reports zero for both an empty factory slot
            # and a stored mapping whose checksum really is zero.
            crc = int.from_bytes(before.mapping.blob[2:4], "little")
            if ack[1 + before.cfg_id] != crc:
                raise gpa6.ProtocolError("Outgoing mapping changed after the recovery backup.")
            captured = snapshot(ctrl, expected_uid=expected_uid)
            stored = captured["slot_crc16"][before.cfg_id]
            if stored and stored != crc:
                raise gpa6.ProtocolError("Outgoing mapping changed during the switch.")
            result = _from_snapshot(captured)
            if result.cfg_id != slot or any(result.source[key] != before.source[key]
                    for key in SOURCE_FIELDS - {"slot", "captured_at"}):
                raise gpa6.ProtocolError("controller or profile changed during selection")
            if result.global_data[2:] != before.global_data[2:]:
                raise gpa6.ProtocolError("global settings changed during selection")
            return result
        except Exception as exc:
            # Only an explicit refusal of A2 leaves the reviewed slot intact.
            # A refusal of a later verification read is still ambiguous.
            if isinstance(exc, gpa6.CommandRejected) and exc.command == 0xa2:
                raise
            raise gpa6.ReloadRequired(f"Vader slot switch unconfirmed. Reload the active profile. {exc}") from exc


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
        if command == 0xa4 and report[5] == 3:
            # A conflicting remap must not prevent discarding staged bytes.
            self.check()
        elif command != 0xa4 or report[5] != 1:
            if self.expected is None:
                raise gpa6.ProtocolError("missing pre-write Vader configuration")
            self.check(self.expected)
        # Another receiver peer can expose identical fingerprints. Finish
        # every dispatch check with this handle's build and full UID, even
        # for a chunk retry, a guarded reversal or staging cleanup.
        self.require_identity()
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
        captured = snapshot(ctrl, expected_uid=expected_uid)
        before = _from_snapshot(captured)
        if not before.freeze().same_baseline(proposal.before):
            raise gpa6.ReloadRequired("Vader configuration or slot changed before write. No changes were sent.")
        if not proposal.steps and not proposal.save:
            return before

        publish_recovery(before.copy())

        reader = gpa6.Protocol(ReadOnly(ctrl))

        def require_identity():
            _require_identity(reader, before.source)

        def check(blocks=None):
            require_identity()
            state = reader.config_state()
            if state[0] != expected_slot or any(state[i + 1] != crc for i, crc in
                    enumerate(captured["slot_crc16"]) if i != expected_slot):
                raise gpa6.ReloadRequired("Vader active slot or another profile changed during write")
            # Keep the versions check between this A1 and Save's own slot query.
            if reader.versions() != tuple(captured["format_versions"]):
                raise gpa6.ReloadRequired("Vader configuration formats changed during write")
            if blocks is not None:
                _check_ram(reader, expected_slot, blocks)

        transport = _WriteTransport(ctrl, check, require_identity, cancelled, dispatched)
        writer = gpa6.Protocol(transport)
        initial = {ram: proposal.before.block(ram) for ram in proposal.required_reads}
        write_profile_steps(writer, expected_slot, initial, proposal.steps,
                            check_identity=check, read_ram=reader.read_ram, save=False,
                            verify_staged=True, arm_step_guard=transport.expect)
        if proposal.save:
            transport.expect(proposal.wanted.blocks())
            try:
                writer.save_slot(expected_slot)
            except gpa6.ReloadRequired:
                # The guard refused transmission, so Save was never sent.
                raise
            except Exception as exc:
                raise gpa6.ReloadRequired(f"Vader Save unconfirmed. Verify after reconnect. {exc}") from exc
        # RAM changes have passed the reversible write stage. A failed
        # verification here does not mean they were rolled back.
        try:
            check()
            result = read_config(ctrl, expected_uid=expected_uid)
        except Exception as exc:
            raise gpa6.ReloadRequired(f"Vader write verification failed. Reload before continuing. {exc}") from exc
        # A receiver can switch to another qualified build with the same
        # active bytes during this last read. The reviewed metadata matters.
        if not result.freeze().same_baseline(proposal.wanted):
            raise gpa6.ReloadRequired("Vader configuration changed after write. Reload before continuing.")
        return result
