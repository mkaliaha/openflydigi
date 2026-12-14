# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Claim-bound identification and complete, consistently observed native RAM reads."""
from __future__ import annotations

from datetime import datetime, timezone

from .. import identity, gpa6
from ..codecs.gpa6 import rules
from ..codecs.gpa6.blocks import RAM_BLOCKS, global_config
from ..domain.devices import Driver, valid_uid
from .gpa6_write import MutationGate, WriteProtocol, check_active, check_ram, read_retry


def verified_uid(protocol: gpa6.Protocol, driver: Driver, expected_uid: str | None = None) -> str:
    """Direct reads and edits also need a usable identity, even without discovery."""
    uid = protocol.uid()
    if not valid_uid(uid, driver):
        raise identity.WrongDevice("Invalid controller UUID")
    if expected_uid is not None and uid != expected_uid:
        raise identity.WrongDevice("Selected controller UUID changed")
    return uid


class NativeEditor(gpa6.Protocol):
    """Claim-local target evidence for persistent configuration commands.

    Keep identification outside the sample loop. Only the configuration
    entry points use this editor. Runtime mode and grip output use their
    independent session and transport lifetimes.
    """

    def __init__(self, ctrl, expected_uid, info=None, *, driver, check_cancelled=None, dispatched=None):
        self._gate = MutationGate(check_cancelled, dispatched)
        super().__init__(ctrl)
        if info is None:
            info = self.info()
        self.selected_uid = verified_uid(self, driver, expected_uid)
        self.formats = self.versions()
        self.build = self._build(info)
        self.expected_slot = None
        self._other_slots = None  # Only whole-profile transactions bind a slot table.
        self.rules = rules.from_info(info)
        self.arm_step_guard(None)

    def bind(self, capture, *, recovery_required):
        """Freeze authority for a whole-slot transaction on this handle."""
        if not self.matches_capture(capture):
            raise gpa6.ReloadRequired("Controller or configuration formats changed before write")
        self.expected_slot = capture["active_slot"]
        self._other_slots = {i: crc for i, crc in enumerate(capture["slot_crc16"]) if i != self.expected_slot}
        self.arm_step_guard(None)
        return WriteProtocol(self, self._verify_identity, lambda ram: read_retry(self.read_ram, ram),
                             build=self.rules, arm_step_guard=self.arm_step_guard,
                             recovery_required=recovery_required)

    def _checked_state(self, when):
        state = self.config_state()
        if state[0] != self.expected_slot or any(state[i + 1] != crc for i, crc in (self._other_slots or {}).items()):
            raise gpa6.ReloadRequired(f"active profile changed {when} or another slot changed")
        return state

    def _verify_identity(self):
        # The journal brackets each full readback with a coherent identity.
        # A timeout here may repeat the reads, never the command itself.
        def verify():
            state = self._checked_state("during write")
            if self.versions() != self.formats:
                raise gpa6.ReloadRequired("Configuration formats changed during write")
            if self._build(self.info()) != self.build or self.uid() != self.selected_uid:
                raise identity.WrongDevice("Controller or firmware changed during write")
            return state
        return read_retry(verify)

    def check_abort(self):
        # Discard staging after local edits, but never on a different peer.
        self.arm_step_guard(None)
        if self.expected_slot is not None:
            self._checked_state("before abort")
        if self.versions() != self.formats:
            raise gpa6.ReloadRequired("Configuration formats changed before abort")
        self.check_destination(staging=True)

    def arm_step_guard(self, blocks, record=None):
        """Guard the start of one operation and record only the mutation.

        Consume the initial fingerprints at Begin. A separate commit
        guard can check them again without blocking a later A4 abort.
        """
        self._expected_blocks = None if blocks is None else dict(blocks)
        self._read_fingerprints = blocks is not None
        self._state = None
        self._gate.arm(record)

    def check_commit(self, ram_id, expected):
        if self.rules.verify_staged:
            if self._expected_blocks is not None:
                # Another edit can land during the staged full comparison.
                check_ram(self, self.expected_slot, self._expected_blocks)
            elif self.ram_info(ram_id) != expected:
                # A narrow Apply guards only the block it is replacing.
                raise gpa6.ReloadRequired(f"{RAM_BLOCKS[ram_id]} changed before commit")
        return super().check_commit(ram_id, expected)

    def check_dispatch(self, *, staging=False):
        # Both Begin and Commit have a fresh A1. Chunks need no additional
        # reads. Abort intentionally skips dispatch guards to discard the
        # staging buffer even after a local remap or settings change.
        if self._other_slots is not None and (
                self._expected_blocks is None or self._expected_blocks.keys() != RAM_BLOCKS.keys()):
            raise gpa6.ProtocolError("A bound write requires a fresh check of all profile RAM")
        if self._expected_blocks is not None:
            if self._state is not None:
                check_active(self._state, self.expected_slot, self._expected_blocks, self.rules)
            elif not staging:
                raise gpa6.ProtocolError("Missing active profile check before mutation")
            if not staging:
                self._expected_blocks = None
        self._gate.before_send(staging=staging)
        # A failed preflight must not consume the next attempt's fingerprints.
        # After A4 Begin, only qualified builds can repeat A3 before commit.
        self._read_fingerprints = False

    @staticmethod
    def _build(info):
        return info["device_type"], info["features_raw"], tuple(info["firmware"])

    def matches_capture(self, capture):
        return (self.selected_uid == capture["uid"] and self.build == self._build(capture["info"])
                and self.formats == tuple(capture["format_versions"]))

    def check_destination(self, when="before dispatch", *, staging=False):
        # Recovery publication, user transforms and staging can all outlive
        # the controller on a wireless receiver. Check the UUID last.
        # Keep the versions query between write_ram's A3 and this sweep:
        # exact request repeats are subject to a 100 ms delay.
        if not staging and self.versions() != self.formats:
            raise gpa6.ReloadRequired("Configuration formats changed before dispatch")
        if self._read_fingerprints:
            check_ram(self, self.expected_slot, self._expected_blocks)
        if self._build(self.info()) != self.build:
            raise identity.WrongDevice("Controller model, capabilities or firmware changed before dispatch")
        state = self._checked_state(when) if self.expected_slot is not None and not staging else None
        self._state = state
        if self.uid() != self.selected_uid:
            raise identity.WrongDevice("selected controller UUID changed before dispatch")
        return state


class ApexEditor(NativeEditor):
    """Apex also exposes narrow operations without a preceding full snapshot."""

    def __init__(self, ctrl, expected_uid, *, check_cancelled=None, dispatched=None):
        info = identity.require(ctrl, "k6")["info"]
        super().__init__(ctrl, expected_uid, info, driver=Driver.APEX6,
                         check_cancelled=check_cancelled, dispatched=dispatched)


def read_snapshot(protocol, uid, info, versions, *, schema, decode, recheck_info=False):
    """Read shared GPA6 RAM under the caller's claim after its model and UID checks."""
    state = protocol.config_state()
    fingerprints = {ram_id: protocol.ram_info(ram_id) for ram_id in RAM_BLOCKS}
    if any(fp[0] != state[0] for fp in fingerprints.values()):
        raise gpa6.ReloadRequired("active slot changed before snapshot")
    blocks = {}
    for ram_id, name in RAM_BLOCKS.items():
        data = protocol.read_ram(ram_id, expected=fingerprints[ram_id])
        block = {"ram_id": ram_id, "length": len(data),
                 "crc32": f"{fingerprints[ram_id][2]:08x}", "data_hex": data.hex()}
        try:
            block["decoded"] = decode(ram_id, data, versions)
        except gpa6.ProtocolError as exc:
            block["decode_error"] = str(exc)
        blocks[name] = block
    for ram_id, fingerprint in fingerprints.items():
        if protocol.ram_info(ram_id) != fingerprint:
            raise gpa6.ReloadRequired("configuration changed during snapshot")
    if protocol.config_state() != state or protocol.versions() != versions:
        raise gpa6.ReloadRequired("configuration state/versions changed during snapshot")
    # Finish with the UUID so a fresh command 1 after the recovery backup
    # doesn't incur the native transport's 100 ms repeat delay.
    if recheck_info:
        final = protocol.info()
        if any(final[key] != info[key] for key in ("device_type", "firmware", "features_raw")):
            raise identity.WrongDevice("controller identity or firmware changed during snapshot")
    if protocol.uid() != uid:
        raise identity.WrongDevice("selected controller UUID changed during snapshot")
    info = {**info, "firmware": list(info["firmware"])}
    return {"schema": schema, "experimental": True,
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "scope": "active RAM; may contain unsaved changes; no restore support",
            "uid": uid, "info": info, "format_versions": list(versions),
            "active_slot": state[0], "slot_crc16": list(state[1:5]),
            "global_crc16": state[5], "blocks": blocks}


def checked_global(capture: dict) -> bytes:
    """A raw diagnostic capture can include undecodable blocks. A switch cannot."""
    data = bytes.fromhex(capture["blocks"]["global"]["data_hex"])
    global_config(data, capture["format_versions"][0])
    if data[:2] != bytes((1, capture["active_slot"])):
        raise gpa6.ReloadRequired("Global settings do not belong to the active slot")
    return data[2:]
