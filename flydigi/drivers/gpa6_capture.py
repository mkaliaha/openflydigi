# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One claimed GPA6 observation, shared by diagnostics, editors and verification."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, NamedTuple

from .. import gpa6, identity
from ..codecs.gpa6 import inspection, rules
from ..codecs.gpa6.blocks import RAM_BLOCKS, global_config, mapping_header
from ..domain import builds
from ..domain.devices import Driver, Operation, valid_uid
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
        raise identity.WrongDevice("Selected controller UUID changed")
    return uid


class Reader(NamedTuple):
    """Model-qualified protocol and evidence from the original claimed handle."""
    protocol: gpa6.Protocol
    uid: str
    found: dict[str, Any]
    versions: tuple[int, int, int]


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
        build = builds.vader_for(info["device_type"], info["firmware"][0], info["features_raw"])
        if build is None:
            raise identity.WrongDevice("Vader 5 Pro GPA6 requires a qualified controller build")
    elif driver is not Driver.APEX6 or found["code"] != "k6":
        raise identity.WrongDevice("Expected an Apex 6 controller")
    protocol = gpa6.Protocol(transport)
    uid = verified_uid(protocol, driver, expected_uid)
    if confirm_build:
        current = protocol.info()
        if any(current[key] != info[key] for key in ("device_type", "firmware", "features_raw")):
            raise identity.WrongDevice("Controller or firmware changed before snapshot")
        found = dict(found, info=current)
    versions = protocol.versions()
    if build is not None and versions != build.versions:
        raise gpa6.ReloadRequired(f"unsupported Vader 5 Pro GPA6 formats {versions}")
    return Reader(protocol, uid, found, versions)


def read(ctrl: Any, *, expected_uid: str | None, driver: Driver,
         recheck_info: bool = True, operation: Operation | None = None) -> Capture:
    if driver is Driver.VADER5 and expected_uid is None:
        raise identity.WrongDevice("Expected the selected Vader 5 Pro UUID")
    if operation is not None and (expected_uid is None or not valid_uid(expected_uid, driver)):
        raise identity.WrongDevice("Expected a full device identity")
    with ctrl.claim(timeout=0):
        reader = qualify(ctrl, driver, expected_uid=expected_uid, confirm_build=True)
        if operation is not None and expected_uid is not None:
            verified_target(ctrl, reader.found, reader.uid, driver=driver, expected_uid=expected_uid,
                            operation=operation, versions=reader.versions)
        model = "vader5" if driver is Driver.VADER5 else "apex6"
        capture = _read_snapshot(reader, f"openflydigi.{model}.snapshot.v1", recheck_info)
        if driver is Driver.VADER5 and any(not block["length"] for block in capture["blocks"].values()):
            raise gpa6.ProtocolError("empty Vader 5 Pro configuration block")
        capture["mock"] = bus.is_mock(getattr(ctrl, "path", ""))
        return capture


def _read_snapshot(reader: Reader, schema: str, recheck_info: bool) -> Capture:
    protocol, uid, found, versions = reader
    info = found["info"]
    build = rules.from_info(info)
    state = protocol.config_state()
    fingerprints = {ram_id: protocol.ram_info(ram_id) for ram_id in RAM_BLOCKS}
    if any(fp[0] != state[0] for fp in fingerprints.values()):
        raise gpa6.ReloadRequired("active slot changed before snapshot")
    blocks: dict[str, dict[str, Any]] = {}
    for ram_id, name in RAM_BLOCKS.items():
        data = protocol.read_ram(ram_id, expected=fingerprints[ram_id])
        block: dict[str, Any] = {
            "ram_id": ram_id, "length": len(data),
            "crc32": f"{fingerprints[ram_id][2]:08x}", "data_hex": data.hex(),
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
    for ram_id, fingerprint in fingerprints.items():
        if protocol.ram_info(ram_id) != fingerprint:
            raise gpa6.ReloadRequired("configuration changed during snapshot")
    if protocol.config_state() != state or protocol.versions() != versions:
        raise gpa6.ReloadRequired("configuration state/versions changed during snapshot")
    # Finish with the UUID so a fresh command 1 after the recovery backup
    # doesn't incur the GPA6 transport's 100 ms repeat delay.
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


def active_state(capture: Capture) -> tuple[int, ...]:
    return (capture["active_slot"], *capture["slot_crc16"], capture["global_crc16"])


def source(capture: Capture) -> dict[str, Any]:
    result = {key: capture["info"][key] for key in ("device_type", "features_raw", "firmware")}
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
