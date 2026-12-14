# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex 6 snapshots, format inspection and bounded configuration edits.

Sources: pinned GPA6 web core/codec/contract in docs/research/apex6.md.
Raw RAM bytes are retained even when a decoder does not know their format.
Editors preserve unrelated bytes and verify writes before an explicit save.
An A4 edit can already persist without that explicit save on tested firmware.
Snapshots remain read-only; arbitrary snapshot restoration is not supported.
"""
import binascii
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import struct
import tempfile
import zlib

from . import gpa6, identity
from .domain.settings import GLOBAL_VALUES, validate_global

RAM_BLOCKS = {1: "global", 4: "lighting", 5: "mapping", 6: "motors"}
# Command 7 describes the device's mapping protocol. Updated controllers can
# still contain the exact XMUL 1.9 bytes saved by their previous firmware.
MAPPING_LAYOUTS = {18: (8,), 19: (9,), 110: (9, 10)}


def supports_mapping_features(protocol_version):
    """The device advertises its writable layout separately from the stored profile."""
    return 10 in MAPPING_LAYOUTS.get(protocol_version, ())


def can_retain_mapping(info, protocol_version, blob):
    """Pro 9.0.8.6 can save and replay its original 1.9 bytes on protocol 110.

    A local Turbo clear can leave an extra button bound to itself. That
    binding loads on 1.9 and fails activation if converted to 1.10.
    """
    return (info["device_type"] == 150 and info["firmware"][0] == 0x9086
            and protocol_version == 110 and mapping_header(blob)["version"] == "1.9")


def wrap_blob(data):
    if len(data) + 4 > gpa6.MAX_RAM_SIZE:
        raise ValueError("configuration exceeds supported RAM size")
    return struct.pack("<HH", len(data) + 4, binascii.crc_hqx(data, 0xffff)) + bytes(data)


def unwrap_blob(data, magic):
    """XMUL/LGHT may be bare or prefixed by total length and CCITT CRC16."""
    if data.startswith(magic):
        return data
    if len(data) < 4 or data[4:8] != magic:
        raise gpa6.ProtocolError(f"missing {magic.decode()} magic")
    length, crc = struct.unpack_from("<HH", data)
    if length != len(data) or binascii.crc_hqx(data[4:], 0xffff) != crc:
        raise gpa6.ProtocolError("configuration envelope length/CRC16 mismatch")
    return data[4:]


def mapping_header(data, *, protocol_version=None):
    """Inspect the stored XMUL header and optionally check the device protocol."""
    data = unwrap_blob(data, b"XMUL")
    if len(data) < 28:
        raise gpa6.ProtocolError("truncated XMUL header")
    version = struct.unpack_from("<I", data, 4)[0]
    if version not in (8, 9, 10):
        raise gpa6.ProtocolError(f"unsupported XMUL version {version}")
    if protocol_version is not None:
        if protocol_version not in MAPPING_LAYOUTS:
            raise gpa6.ProtocolError("unsupported mapping protocol version")
        if version not in MAPPING_LAYOUTS[protocol_version]:
            raise gpa6.ProtocolError("mapping header and source protocol version disagree")
    if data[8] != 1 or data[20] != 0:
        raise gpa6.ProtocolError("unsupported XMUL slot count/ID")
    long_ms, double_ms = struct.unpack_from("<HH", data, 12)
    return {"version": f"1.{version}", "layer_count": data[24],
            "long_press_ms": long_ms, "double_press_ms": double_ms,
            "decoded_scope": "header only"}


def lighting_config(data):
    """Decode LGHT v2, including both checksums and the six known base modes.

    This is a strict reader: unknown tails/flags are left opaque in snapshots
    instead of being silently discarded by a future configuration writer.
    """
    data = unwrap_blob(data, b"LGHT")
    if len(data) < 14:
        raise gpa6.ProtocolError("truncated LGHT header")
    version, length, checksum = struct.unpack_from("<HIH", data, 4)
    if version != 2:
        raise gpa6.ProtocolError(f"unsupported LGHT version {version}")
    if checksum != sum(data[:10]) & 0xffff or len(data) != length + 14:
        raise gpa6.ProtocolError("LGHT header checksum/length mismatch")
    payload = data[12:-2]
    if struct.unpack_from("<H", data, len(data) - 2)[0] != sum(payload) & 0xffff:
        raise gpa6.ProtocolError("LGHT data checksum mismatch")
    if not payload:
        raise gpa6.ProtocolError("missing LGHT mode")
    mode = payload[0]
    if mode == 0:
        end, config = 1, None
    elif mode == 1 and len(payload) >= 5:
        end = 5
        config = {"color": dict(zip(("r", "g", "b"), payload[1:4])),
                  "brightness": payload[4]}
    elif mode in (2, 3) and len(payload) >= 4:
        count = payload[3]
        end = 4 + 3 * count
        if count > 8 or len(payload) < end:
            raise gpa6.ProtocolError("invalid LGHT color count/length")
        config = {"brightness": payload[1], "speed": payload[2],
                  "colors": [dict(zip(("r", "g", "b"), payload[i:i + 3]))
                             for i in range(4, end, 3)]}
    elif mode in (4, 5) and len(payload) >= 3:
        end, config = 3, {"brightness": payload[1], "speed": payload[2]}
    else:
        raise gpa6.ProtocolError("unknown or truncated LGHT mode")
    if len(payload) not in (end, end + 1) or (len(payload) > end and payload[end] > 1):
        raise gpa6.ProtocolError("unsupported LGHT trailing data/flags")
    return {"version": version, "base": {"mode": mode, "config": config},
            "vibration": bool(payload[end]) if len(payload) > end else False}


def global_config(data, version):
    """Inspect the shared settings in the 80-byte v22/v25 global payload."""
    if version not in (22, 25) or len(data) != 82:
        raise gpa6.ProtocolError("unsupported global format version/length")
    p = data[2:82]  # web core tn strips the two-byte RAM prefix
    return {"display_name": p[7:39].split(b"\0", 1)[0].decode("utf-8", "replace"),
            "sleep_time": p[3], "quick_switch": p[4] == 1,
            "stick_center_auto_adjust": p[39] == 1, "local_mapping": p[40] == 1,
            "usb_report_rate_hz": struct.unpack_from("<H", p, 41)[0],
            "stick_resolution": p[43], "allow_third_party": p[47] == 1,
            "xinput_home": p[52] == 1}


# Command A0 field ID and its offset within the 80-byte global payload.
_GLOBAL_LAYOUT = {
    "sleep_time": (32, 3),
    "quick_switch": (20, 4),
    "stick_center_auto_adjust": (25, 39),
    "local_mapping": (23, 40),
    "usb_report_rate_hz": (33, 41),
    "stick_resolution": (34, 43),
    "allow_third_party": (37, 47),
    "xinput_home": (38, 52),
}
GLOBAL_FIELDS = {name: (field, offset, GLOBAL_VALUES[name])
                 for name, (field, offset) in _GLOBAL_LAYOUT.items()}


def global_field(name):
    """Return the A0 field and its slice in the complete RAM 1 block."""
    command, offset, _ = GLOBAL_FIELDS[name]
    start = offset + 2
    return command, slice(start, start + (2 if name == "usb_report_rate_hz" else 1))


def restorable_global(data, name):
    """Return exact A0 rollback bytes from a format-checked global block.

    The display decoder projects unknown switch bytes to False. Never use
    such a projection as evidence that a write can be reverted.
    """
    _, region = global_field(name)
    raw = bytes(data[region])
    if len(raw) != region.stop - region.start or int.from_bytes(raw, "little") not in GLOBAL_VALUES[name]:
        raise gpa6.ProtocolError(f"unsupported value of {name} in global settings")
    return raw


def _editor(ctrl, expected_uid=None):
    info = identity.require(ctrl, "k6")["info"]
    protocol = gpa6.Protocol(ctrl)
    uid = protocol.uid()
    if expected_uid is not None and uid != expected_uid:
        raise identity.WrongDevice("selected Apex 6 UUID changed before editing")
    # These Pro builds expose the live XMUL envelope checksum in A1.
    verify_mapping_crc = info["device_type"] == 150 and info["firmware"][0] in (0x9068, 0x9086)
    return protocol, uid, verify_mapping_crc


def set_setting(ctrl, name, value, *, expected_uid=None, before_write=None):
    """Apply one global field and verify all other global bytes are preserved."""
    validate_global(name, value)
    field, region = global_field(name)
    with ctrl.claim(timeout=0):
        protocol, uid, _ = _editor(ctrl, expected_uid)
        version = protocol.versions()[0]
        before = protocol.read_ram(1)
        decoded = global_config(before, version)
        old = restorable_global(before, name)
        encoded = int(value).to_bytes(len(old), "little")
        if old == encoded:
            return decoded
        wanted = bytearray(before)
        wanted[region] = encoded
        # A retired selection can still cancel a pending write. After the
        # first A0, finish verification and any guarded rollback unconditionally.
        if before_write is not None:
            before_write()
        try:
            protocol.set_global(field, encoded)
            after = protocol.read_ram(1)
            if protocol.uid() != uid:
                raise identity.WrongDevice("UUID changed during settings write")
            if after != wanted:
                raise gpa6.ProtocolError("settings read-back differs from the requested field edit")
            return global_config(after, version)
        except BaseException as exc:
            try:
                if protocol.uid() == uid:
                    current = protocol.read_ram(1)
                    if current == wanted:
                        protocol.set_global(field, old)
                        if protocol.read_ram(1) != before:
                            raise gpa6.ProtocolError("global setting rollback did not verify")
            except Exception as cleanup:
                raise gpa6.ProtocolError(f"{exc}; setting rollback failed: {cleanup}") from exc
            raise


def encode_lighting(config):
    """Build LGHT v2 using the same six modes as the vendor client."""
    mode = config["base"]["mode"]
    values = config["base"].get("config")
    if type(mode) is not int or mode not in range(6):
        raise ValueError("lighting mode must be 0..5")
    def byte(value, maximum=100):
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f"lighting value must be 0..{maximum}")
        return value
    payload = bytearray([mode])
    if mode == 1:
        payload.extend(byte(values["color"][key], 255) for key in ("r", "g", "b"))
        payload.append(byte(values["brightness"]))
    elif mode in (2, 3):
        colors = values["colors"]
        if not 1 <= len(colors) <= 8:
            raise ValueError("lighting requires 1..8 colors")
        payload.extend((byte(values["brightness"]), byte(values["speed"]), len(colors)))
        for color in colors:
            payload.extend(byte(color[key], 255) for key in ("r", "g", "b"))
    elif mode in (4, 5):
        payload.extend((byte(values["brightness"]), byte(values["speed"])))
    vibration = config.get("vibration", False)
    if type(vibration) is not bool:
        raise ValueError("lighting vibration must be boolean")
    payload.append(int(vibration))
    header = b"LGHT" + struct.pack("<HI", 2, len(payload))
    return wrap_blob(header + struct.pack("<H", sum(header) & 0xffff)
                     + payload + struct.pack("<H", sum(payload) & 0xffff))


class SaveTimeout(gpa6.ReplyTimeout, gpa6.ReloadRequired):
    """A missing Save reply still counts as a timeout for protocol callers."""


def _save_slot(protocol, slot, *, verify=None, expected_mapping=None):
    # This stage is outside the rollback journal. Even a refused Save can
    # follow changes that are already active in RAM.
    try:
        if verify is not None:
            verify()
        protocol.save_slot(slot, expected_mapping=expected_mapping)
    except Exception as exc:
        error = SaveTimeout if isinstance(exc, gpa6.ReplyTimeout) else gpa6.ReloadRequired
        raise error(f"Save unconfirmed. Reload and verify after reconnect. {exc}") from exc


def write_profile_steps(protocol, slot, initial, steps, *, check_identity, read_ram, save,
                        verify_staged=False, before_write=None, verify_mapping_crc=False):
    """Apply ordered global, mapping, lighting and trigger writes under the caller's claim.

    The caller supplies its participating blocks and read/identity guards.
    For verify_mapping_crc, include RAM 5 and return A1 from check_identity.
    Journal each mutation before sending it, since a lost ACK can follow a
    successful write. A guarded transport calls the supplied callback after
    its final check, just before transmission. An aborted staging transfer
    cannot own a concurrent change even if the bytes match the proposal.
    """
    from .gpa6_haptics import MotorConfig, SIDES

    def read_state():
        check_identity()
        state = {ram: read_ram(ram) for ram in initial}
        # A local remap can finish while RAM 6 is being read. Apex guards
        # return their existing A1 reply so we can detect that change.
        active = check_identity()
        if verify_mapping_crc:
            gpa6.check_mapping_crc(active, state[5], "during profile verification")
        return state

    def verify(expected):
        if read_state() != expected:
            raise gpa6.ReloadRequired("concurrent or partial profile change during configuration write")

    def write(ram, selector, prior, after, *, rollback=False):
        def record():
            journal.append((ram, selector, prior, after))

        if before_write is not None:
            # Arm any transport-level guards for this direction of the step,
            # including a rollback after a lost acknowledgment.
            before_write(prior, None if rollback else record)
        elif not rollback and ram in (1, 6):
            record()
        old, new = prior[ram], after[ram]
        if ram == 1:
            field, region = global_field(selector)
            protocol.set_global(field, new[region])
        elif ram == 6:
            trigger = MotorConfig(new).trigger(selector)
            protocol.configure_trigger(SIDES.index(selector), trigger["mode"], trigger["params"])
        else:
            # Vader accepts A3 reads during the staging window. Avoid assuming
            # that property of other firmware with the same command IDs.
            protocol.write_ram(ram, new, expected=(slot, len(old), zlib.crc32(old)),
                               before_commit=(lambda: verify(prior)) if verify_staged else None,
                               previous_mapping=prior.get(5),
                               on_commit=record if before_write is None and not rollback else None)

    expected = initial
    journal = []
    try:
        for ram, old, new, selector in steps:
            if old != expected[ram]:
                raise gpa6.ProtocolError("inconsistent configuration write sequence")
            # The guarded Vader transport rechecks all four fingerprints at
            # dispatch. Reuse the preceding read-back between its steps. Apex
            # has no equivalent dispatch check, so retain its full preflight.
            if before_write is None or expected is initial:
                verify(expected)
            prior = expected
            expected = {**prior, ram: new}
            write(ram, selector, prior, expected)
            verify(expected)
        if not steps:
            verify(expected)
    except BaseException as exc:
        try:
            for ram, selector, prior, after in reversed(journal):
                current = read_state()
                if current == prior:
                    continue
                if current != after:
                    raise gpa6.ProtocolError("concurrent or partial profile change; automatic rollback refused")
                write(ram, selector, after, prior, rollback=True)
                verify(prior)
        except BaseException as cleanup:
            raise gpa6.ReloadRequired(f"{exc}; rollback incomplete: {cleanup}") from exc
        raise

    if save:
        # Save failure leaves verified RAM in place. Firmware may persist edits
        # even before the explicit save.
        _save_slot(protocol, slot, verify=lambda: verify(expected),
                   expected_mapping=expected[5] if verify_mapping_crc else None)


def edit_ram(ctrl, ram_id, transform, *, save=False, expected_uid=None, require_v110=False,
             prepare_analog=False, profile_saved=None):
    """Edit one domain with optimistic checks and rollback of our own write.

    Unknown blocks are refused. On an ambiguous failure, rollback only if the
    same device/slot still contains our exact candidate; never overwrite a
    third-party edit. A7 save is an explicit caller choice, but A4 commits can
    already persist on the tested firmware; save=False is not a preview mode.
    For a whole-profile lighting save, profile_saved receives the live package
    and the verified result, including any mapping conversion.
    """
    if ram_id not in (4, 5):
        raise ValueError("only lighting and mapping can be edited")
    if (require_v110 or prepare_analog) and ram_id != 5:
        raise ValueError("the XMUL version gate applies to mapping RAM")
    with ctrl.claim(timeout=0):
        protocol, uid, verify_mapping_crc = _editor(ctrl, expected_uid)
        versions = protocol.versions()
        fingerprint = protocol.ram_info(ram_id)
        before = protocol.read_ram(ram_id, expected=fingerprint)
        if ram_id == 5:
            from . import gpa6_profile
            gpa6_profile.describe(before, protocol_version=versions[1])
            # Author curves and zones in the final layout. Leave a conflicting
            # legacy section in place so the transform can explicitly repair it.
            if prepare_analog and supports_mapping_features(versions[1]):
                require_v110 = require_v110 or not gpa6_profile.zone_migration_conflicts(
                    gpa6_profile.MappingConfig(before))
            base = (gpa6_profile.mapping_feature_config(before, versions[1]).blob
                    if require_v110 else before)
            wanted = gpa6_profile.mapping_for_write(transform(base), versions[1])
        else:
            lighting_config(before)
            wanted = bytes(transform(before))
            lighting_config(wanted)
            if save and supports_mapping_features(versions[1]):
                # A7 persists the whole slot. Journal any mapping migration
                # and the lighting edit together before committing it.
                from . import gpa6_backup
                current = gpa6_backup.read_config(ctrl, expected_uid=uid)
                if current.cfg_id != fingerprint[0] or current.lighting != before:
                    raise gpa6.ProtocolError("active profile changed before save")
                candidate = current.copy()
                candidate.lighting = wanted
                result = gpa6_backup.write_config(ctrl, candidate, expected_uid=uid, expected_slot=current.cfg_id,
                                                  expected_config=current, save=True)
                if profile_saved is not None:
                    profile_saved(current, result)
                return wanted
        save_mapping = wanted if ram_id == 5 and verify_mapping_crc else None
        if wanted == before:
            if save:
                _save_slot(protocol, fingerprint[0], expected_mapping=save_mapping)
            return wanted
        commit_attempted = False

        def committing():
            nonlocal commit_attempted
            commit_attempted = True

        try:
            protocol.write_ram(ram_id, wanted, expected=fingerprint,
                               previous_mapping=before if ram_id == 5 else None, on_commit=committing)
            if protocol.uid() != uid:
                raise identity.WrongDevice("UUID changed during configuration write")
        except BaseException as exc:
            if not commit_attempted:
                # The shortcut may have produced our exact proposal. Until
                # A4 commit is sent those bytes cannot belong to this edit.
                raise
            try:
                if protocol.uid() == uid and protocol.slot() == fingerprint[0]:
                    current = protocol.ram_info(ram_id)
                    if protocol.read_ram(ram_id, expected=current) == wanted:
                        protocol.write_ram(ram_id, before, expected=current,
                                           previous_mapping=wanted if ram_id == 5 else None)
            except Exception as cleanup:
                raise gpa6.ReloadRequired(f"{exc}; configuration rollback failed: {cleanup}") from exc
            raise
        if save:
            # If the save acknowledgment is lost, report uncertainty. Rolling
            # RAM back cannot establish which bytes reached flash.
            _save_slot(protocol, fingerprint[0], expected_mapping=save_mapping)
        return wanted


def inspect_block(ram_id, data, versions):
    if ram_id == 1:
        return global_config(data, versions[0])
    if ram_id == 5:
        return mapping_header(data)
    if ram_id == 4:
        return lighting_config(data)
    return {"layout": 2, "decoded_scope": "grips only",
            "grips": {side: {"mode": mode, "params_hex": params.hex()}
                      for side, (_, mode, params) in
                      zip(("left", "right"), gpa6.grip_restore(data))}}


def snapshot(ctrl, *, expected_uid=None):
    """Capture the active RAM, checking device and configuration consistency.

    Holds our advisory claim throughout; third-party programs and physical
    profile buttons can still act. Check all fingerprints again at the end,
    including A1's slot/global CRC16s and the complete device UUID.
    """
    with ctrl.claim(timeout=0):
        identity.require(ctrl, "k6")
        protocol = gpa6.Protocol(ctrl)
        uid = protocol.uid()
        if expected_uid is not None and uid != expected_uid:
            raise identity.WrongDevice("selected Apex 6 UUID changed before snapshot")
        info = protocol.info()
        return _read_snapshot(protocol, uid, info, protocol.versions(),
                              schema="openflydigi.apex6.snapshot.v1", decode=inspect_block)


def _read_snapshot(protocol, uid, info, versions, *, schema, decode, recheck_info=False):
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


def write_snapshot(path, data):
    """Publish a complete JSON file without overwriting an existing path."""
    path = Path(path)
    content = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".flydigi-snapshot-", delete=False) as out:
            temporary = out.name
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        # Linking in the same directory is atomic and fails if the destination
        # already exists, including a symlink. Never replace a prior snapshot.
        os.link(temporary, path)
    finally:
        if temporary is not None:
            os.unlink(temporary)
