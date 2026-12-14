# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Claim-bound identification and complete, consistently observed native RAM reads."""
from datetime import datetime, timezone

from .. import identity, gpa6
from ..codecs.gpa6 import rules
from ..codecs.gpa6.blocks import RAM_BLOCKS


class ApexEditor(gpa6.Protocol):
    """Claim-local target evidence for persistent configuration commands.

    Keep identification outside the sample loop. Only the configuration
    entry points use this editor. Runtime mode and grip output use their
    independent session and transport lifetimes.
    """

    def __init__(self, ctrl, expected_uid, *, check_cancelled=None):
        self._check_cancelled = check_cancelled
        info = identity.require(ctrl, "k6")["info"]
        super().__init__(ctrl)
        self.selected_uid = self.uid()
        if expected_uid is not None and self.selected_uid != expected_uid:
            raise identity.WrongDevice("selected Apex 6 UUID changed before editing")
        self.formats = self.versions()
        self.build = self._build(info)
        self.expected_slot = None
        self.verify_mapping_crc = rules.from_info(info).verify_mapping_crc

    def check_dispatch(self, *, staging=False):
        if self._check_cancelled is not None:
            self._check_cancelled()
            if not staging:
                # From now on finish verification and any guarded rollback
                # as one unit, including subsequent journal steps.
                self._check_cancelled = None

    @staticmethod
    def _build(info):
        return info["device_type"], info["features_raw"], tuple(info["firmware"])

    def check_destination(self, when="before dispatch", *, staging=False):
        # Recovery publication, user transforms and staging can all outlive
        # the controller on a wireless receiver. Check the UUID last.
        if self._build(self.info()) != self.build:
            raise identity.WrongDevice("Apex model, capabilities or firmware changed before dispatch")
        if not staging and self.versions() != self.formats:
            raise gpa6.ReloadRequired("Apex configuration formats changed before dispatch")
        state = self.config_state() if self.expected_slot is not None and not staging else None
        if state is not None and state[0] != self.expected_slot:
            raise gpa6.ReloadRequired(f"active profile changed {when}")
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
