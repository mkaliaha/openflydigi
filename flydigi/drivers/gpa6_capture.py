# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One claimed GPA6 observation, shared by diagnostics, editors and verification."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, NamedTuple
import zlib

from .. import gpa6, identity
from ..codecs.gpa6 import inspection, rules
from ..codecs.gpa6.blocks import RAM_BLOCKS, global_config, mapping_header
from ..domain import builds
from ..domain.devices import Driver, Operation, valid_uid
from ..domain.gpa6_profile import Snapshot, matches_active_blocks
from . import bus
from .targets import verified_target

Capture = dict[str, Any]
Blocks = dict[int, bytes]


class ReadOnly:
    """Expose only GPA6 diagnostic reads on an already selected transport."""

    dialect = "gpa6"

    def __init__(self, ctrl: Any) -> None:
        if getattr(ctrl, "dialect", None) != "gpa6":
            raise identity.WrongDevice("Expected a GPA6 report layout")
        self.claim = ctrl.claim
        self.report_layout = ctrl.report_layout
        self.usb_product = getattr(ctrl, "usb_product", None)
        self._send = ctrl.send

    def send(self, report: bytes, wait: float, until: Any = None) -> list[bytes]:
        if report[3] not in (1, 4, 7, 0xa1, 0xa3):
            raise gpa6.ProtocolError("GPA6 reader only allows diagnostic reads")
        return self._send(report, wait=wait, until=until)


def verified_uid(protocol: gpa6.Protocol, driver: Driver, expected_uid: str | None = None) -> str:
    """Direct reads and edits also need a usable identity, even without discovery."""
    uid = protocol.uid()
    if not valid_uid(uid, driver):
        raise identity.WrongDevice("Invalid controller UUID")
    if expected_uid is not None and uid != expected_uid:
        raise identity.WrongDevice("Selected controller UUID changed while opening")
    return uid


def build_id(info: Mapping[str, Any]) -> tuple[int, int, tuple[int, ...]]:
    """Compare command 1 with either a live reply or a serialized review."""
    return info["device_type"], info["features_raw"], tuple(info["firmware"])


def _source_info(info: Mapping[str, Any]) -> dict[str, Any]:
    """Keep existing exports unchanged for editions with a known family."""
    device_type, features, firmware = build_id(info)
    result = dict(device_type=device_type, features_raw=features, firmware=list(firmware))
    if identity.code_for(device_type) is None and "usb_product" in info:
        result["usb_product"] = info["usb_product"]
    return result


class Reader(NamedTuple):
    """Model-qualified protocol and evidence from the original claimed handle."""
    protocol: gpa6.Protocol
    uid: str
    found: dict[str, Any]
    versions: tuple[int, int, int]

    def source(self, slot: int, *, mock: bool) -> dict[str, Any]:
        """Describe a live read independently of any cached blocks or file metadata."""
        return dict(_source_info(self.found["info"]), uid=self.uid, slot=slot, mock=mock,
                    format_versions=list(self.versions),
                    captured_at=datetime.now(timezone.utc).isoformat())


def qualify(ctrl: Any, driver: Driver, *, expected_uid: str | None = None,
            found: dict[str, Any] | None = None, confirm_build: bool = False) -> Reader:
    """Bind the full wire UUID and format versions to one read-only GPA6 handle.

    Only discovery can supply command 1 from the same claim. A new handle
    starts with its own identification, even if the path did not change.
    """
    transport = ReadOnly(ctrl)
    if found is None:
        found = identity.identify(transport)
    info = found["info"]
    build = None
    if driver is Driver.VADER5:
        build = builds.vader_for(identity.family_for(info), info["firmware"][0], info["features_raw"])
        if build is None:
            raise identity.WrongDevice("Vader 5 Pro GPA6 requires a qualified controller build")
    elif driver is not Driver.APEX6 or found["code"] != "k6":
        raise identity.WrongDevice("Expected an Apex 6 controller")
    protocol = gpa6.Protocol(transport)
    uid = verified_uid(protocol, driver, expected_uid)
    if confirm_build:
        current = protocol.info()
        if build_id(current) != build_id(info):
            raise identity.WrongDevice("Controller or firmware changed before snapshot")
        found = dict(found, info=current)
    versions = protocol.versions()
    if build is not None and versions != build.versions:
        raise gpa6.ReloadRequired(f"unsupported Vader 5 Pro GPA6 formats {versions}")
    return Reader(protocol, uid, found, versions)


class Connection:
    """Keep one qualification for the lifetime of the selected open descriptor.

    The receiver is paired one-to-one. It cannot swap controllers on the fly.
    Losing the pad disconnects the interface. A reopened path must qualify again.
    """

    def __init__(self, ctrl: Any, driver: Driver, uid: str) -> None:
        reader = qualify(ctrl, driver, expected_uid=uid)
        self.target = verified_target(ctrl, reader.found, reader.uid, driver=driver, expected_uid=uid,
                                      operation=Operation.CONNECT, versions=reader.versions)
        self.ctrl = ctrl
        self._found = reader.found
        self._versions = reader.versions

    def check(self, ctrl: Any, driver: Driver, uid: str | None) -> None:
        if (ctrl is not self.ctrl or driver is not self.target.driver or uid != self.target.uid
                or ctrl.path != self.target.observation.path):
            raise identity.WrongDevice("Selected controller connection changed.")
        # Poll the original fd. Reusing the hidraw path cannot revive a disconnected handle.
        ctrl.check_connected()

    def reader(self, ctrl: Any, driver: Driver, uid: str | None, *, refresh_build: bool = False) -> Reader:
        self.check(ctrl, driver, uid)
        transport = ReadOnly(ctrl)
        protocol = gpa6.Protocol(transport)
        if refresh_build:
            # Reload can update firmware and format gates without a UUID exchange.
            found = identity.identify(transport)
            versions = protocol.versions()
            self.target = verified_target(ctrl, found, self.target.uid, driver=driver, expected_uid=self.target.uid,
                                          operation=Operation.CONNECT, versions=versions)
            self._found, self._versions = found, versions
        return Reader(protocol, self.target.uid, self._found, self._versions)


def read(ctrl: Any, *, expected_uid: str | None, driver: Driver,
         recheck_info: bool = True, operation: Operation | None = None,
         connection: Connection | None = None, refresh_build: bool = False,
         switch_review: Snapshot | None = None) -> Capture:
    if driver is Driver.VADER5 and expected_uid is None:
        raise identity.WrongDevice("Expected the selected Vader 5 Pro UUID")
    if operation is not None and (expected_uid is None or not valid_uid(expected_uid, driver)):
        raise identity.WrongDevice("Expected a full device identity")
    with ctrl.claim(timeout=0):
        reader = (connection.reader(ctrl, driver, expected_uid, refresh_build=refresh_build) if connection is not None
                  else qualify(ctrl, driver, expected_uid=expected_uid, confirm_build=True))
        if operation is not None and expected_uid is not None:
            verified_target(ctrl, reader.found, reader.uid, driver=driver, expected_uid=expected_uid,
                            operation=operation, versions=reader.versions)
        model = "vader5" if driver is Driver.VADER5 else "apex6"
        outgoing = switch_review if connection is not None and operation is Operation.SWITCH else None
        capture = _read_snapshot(reader, f"openflydigi.{model}.snapshot.v1", recheck_info, connection, outgoing)
        if driver is Driver.VADER5 and any(not block["length"] for block in capture["blocks"].values()):
            raise gpa6.ProtocolError("empty Vader 5 Pro configuration block")
        capture["mock"] = bus.is_mock(getattr(ctrl, "path", ""))
        return capture


def read_profile_blocks(protocol: gpa6.Protocol, before: Snapshot | None, *,
                        selection: tuple[int, ...] | None = None) -> tuple[int, Blocks]:
    """Refresh a selected profile or read the current one for a backup."""
    slot = selection[0] if selection is not None else None
    cached = before.blocks() if before is not None else {}
    blocks: Blocks = {}
    if (selection is not None and before is not None and 1 in cached
            and rules.from_info(before.source()).verify_global_crc
            and matches_active_blocks(selection, slot, cached, mapping_crc=False, global_crc=True)):
        # The payload is device-wide. Only the RAM header changes slots.
        blocks[1] = bytes((1, selection[0])) + cached[1][2:]
    for ram_id in RAM_BLOCKS:
        if ram_id in blocks:
            continue
        fingerprint = protocol.ram_info(ram_id)
        if slot is None:
            slot = fingerprint[0]
        if fingerprint[0] != slot:
            raise gpa6.ReloadRequired("Active slot changed during profile read")
        if ram_id == 1 and 1 in cached:
            cached[1] = bytes((1, slot)) + cached[1][2:]
        blocks[ram_id] = protocol.read_queried_ram(ram_id, fingerprint, cached=cached.get(ram_id))
    assert slot is not None
    return slot, blocks


def read_domains(protocol: gpa6.Protocol, domains: tuple[int, ...], *,
                 expected_slot: int | None,
                 fingerprints: dict[int, tuple[int, int, int]] | None = None) -> tuple[int, Blocks]:
    """Bind the requested A3 blocks to one slot and check for edits across transfers."""
    if fingerprints is None:
        fingerprints = {ram: protocol.ram_info(ram) for ram in domains}
    slot = fingerprints[domains[0]][0]
    if ((expected_slot is not None and slot != expected_slot)
            or any(fp[0] != slot for fp in fingerprints.values())):
        raise gpa6.ReloadRequired("active slot changed before snapshot")
    blocks = {ram: protocol.read_ram(ram, expected=fp) for ram, fp in fingerprints.items()}
    # read_ram already brackets one transfer with matching fingerprints.
    if len(blocks) > 1 and any(protocol.ram_info(ram) != fp for ram, fp in fingerprints.items()):
        raise gpa6.ReloadRequired("configuration changed during snapshot")
    return slot, blocks


def _read_snapshot(reader: Reader, schema: str, recheck_info: bool, connection: Connection | None,
                   outgoing: Snapshot | None) -> Capture:
    protocol, uid, found, versions = reader
    info = found["info"]
    build = rules.from_info(info)
    # A write can end with A1. Start the next desktop capture with
    # A3 to avoid the firmware's delay for two consecutive identical reads.
    fingerprints = {ram: protocol.ram_info(ram) for ram in RAM_BLOCKS} if connection is not None else None
    state = protocol.config_state()
    if outgoing is None:
        _, data_by_ram = read_domains(protocol, tuple(RAM_BLOCKS), expected_slot=state[0], fingerprints=fingerprints)
    else:
        # Reuse only the verified outgoing bytes. A1 follows the four
        # queries so a physical slot change during the sweep stops selection.
        assert fingerprints is not None
        if outgoing.slot != state[0] or any(fp[0] != state[0] for fp in fingerprints.values()):
            raise gpa6.ReloadRequired("Active slot changed before switch")
        data_by_ram = outgoing.blocks()
        expected = {ram: (state[0], len(data), zlib.crc32(data)) for ram, data in data_by_ram.items()}
        if (fingerprints != expected or not outgoing.matches_active_state(
                state, mapping_crc=build.verify_mapping_crc, global_crc=build.verify_global_crc)):
            raise gpa6.ReloadRequired("Configuration changed before switch")
    blocks: dict[str, dict[str, Any]] = {}
    for ram_id, name in RAM_BLOCKS.items():
        data = data_by_ram[ram_id]
        block: dict[str, Any] = {
            "ram_id": ram_id, "length": len(data),
            "crc32": f"{zlib.crc32(data):08x}", "data_hex": data.hex(),
        }
        try:
            block["decoded"] = inspection.describe_block(ram_id, data, versions, rules=build)
        except gpa6.ProtocolError as exc:
            block["decode_error"] = str(exc)
            # Even a partially understood mapping can have a valid header.
            if ram_id == 5:
                try:
                    block["decoded"] = mapping_header(data)
                except gpa6.ProtocolError:
                    pass
        blocks[name] = block
    if outgoing is None:
        if protocol.config_state() != state or (connection is None and protocol.versions() != versions):
            raise gpa6.ReloadRequired("configuration state/versions changed during snapshot")
    # Finish with the UUID so a fresh command 1 after the recovery backup
    # doesn't incur the GPA6 transport's 100 ms repeat delay.
    if connection is not None:
        connection.ctrl.check_connected()
    elif recheck_info:
        final = protocol.info()
        if build_id(final) != build_id(info):
            raise identity.WrongDevice("controller identity or firmware changed during snapshot")
    if connection is None and protocol.uid() != uid:
        raise identity.WrongDevice("selected controller UUID changed during snapshot")
    info = {**info, "firmware": list(info["firmware"])}
    return {"schema": schema, "experimental": True,
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "scope": "active RAM; may contain unsaved changes; no restore support",
            "uid": uid, "info": info, "format_versions": list(versions),
            "active_slot": state[0], "slot_crc16": list(state[1:5]),
            "global_crc16": state[5], "blocks": blocks}


def active_state(capture: Capture) -> tuple[int, ...]:
    return (capture["active_slot"], *capture["slot_crc16"], capture["global_crc16"])


def source(capture: Capture) -> dict[str, Any]:
    result = _source_info(capture["info"])
    result.update({key: capture[key] for key in ("uid", "mock", "captured_at", "format_versions")})
    result["slot"] = capture["active_slot"]
    return result


def ram(capture: Capture) -> Blocks:
    """Bind the named fields and RAM IDs before treating diagnostics as a review."""
    records = capture["blocks"]
    if set(records) != set(RAM_BLOCKS.values()):
        raise gpa6.ProtocolError("Expected all four active GPA6 configuration blocks")
    data = {}
    for number, name in RAM_BLOCKS.items():
        record = records[name]
        blob = bytes.fromhex(record["data_hex"])
        if (type(record["ram_id"]) is not int or record["ram_id"] != number
                or type(record["length"]) is not int or record["length"] != len(blob)):
            raise gpa6.ProtocolError(f"Inconsistent GPA6 {name} block")
        data[number] = blob
    return data


def checked_global(capture: Capture) -> bytes:
    """A raw diagnostic capture can include undecodable blocks. A switch cannot."""
    data = bytes.fromhex(capture["blocks"]["global"]["data_hex"])
    global_config(data, capture["format_versions"][0], slot=capture["active_slot"])
    return data[2:]
