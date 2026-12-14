# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Claim-bound identification and complete, consistently observed native RAM reads."""
from datetime import datetime, timezone

from .. import identity, gpa6
from ..codecs.gpa6 import rules
from ..codecs.gpa6.blocks import RAM_BLOCKS, global_config
from .gpa6_write import MutationGate, check_active, check_ram


class ApexEditor(gpa6.Protocol):
    """Claim-local target evidence for persistent configuration commands.

    Keep identification outside the sample loop. Only the configuration
    entry points use this editor. Runtime mode and grip output use their
    independent session and transport lifetimes.
    """

    def __init__(self, ctrl, expected_uid, *, check_cancelled=None, dispatched=None):
        self._gate = MutationGate(check_cancelled, dispatched)
        info = identity.require(ctrl, "k6")["info"]
        super().__init__(ctrl)
        self.selected_uid = self.uid()
        if expected_uid is not None and self.selected_uid != expected_uid:
            raise identity.WrongDevice("selected Apex 6 UUID changed before editing")
        self.formats = self.versions()
        self.build = self._build(info)
        self.expected_slot = None
        self.rules = rules.from_info(info)
        self.arm_step_guard(None)

    def arm_step_guard(self, blocks, record=None):
        """Guard the start of one operation and record only the mutation.

        Consume the initial fingerprints at Begin. A separate commit
        guard can check them again without blocking a later A4 abort.
        """
        self._expected_blocks = blocks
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
        if self._expected_blocks is not None:
            if self._state is not None:
                check_active(self._state, self.expected_slot, self._expected_blocks, self.rules)
            elif not staging:
                raise gpa6.ProtocolError("Missing active profile check before mutation")
            if not staging:
                self._expected_blocks = None
        self._gate.before_send(staging=staging)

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
            raise gpa6.ReloadRequired("Apex configuration formats changed before dispatch")
        if self._read_fingerprints:
            self._read_fingerprints = False
            check_ram(self, self.expected_slot, self._expected_blocks)
        if self._build(self.info()) != self.build:
            raise identity.WrongDevice("Apex model, capabilities or firmware changed before dispatch")
        state = self.config_state() if self.expected_slot is not None and not staging else None
        if state is not None and state[0] != self.expected_slot:
            raise gpa6.ReloadRequired(f"active profile changed {when}")
        self._state = state
        if self.uid() != self.selected_uid:
            raise identity.WrongDevice("selected Apex 6 UUID changed before dispatch")
        return state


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
