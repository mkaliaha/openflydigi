# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Restorable active-slot plus global backups for Vader 5 Pro GPA6 7.2.2.8.

A2 can flush pending edits. Never select a slot here, even for an export.
A backup is bound to the controller, firmware, formats and original slot.
Only the known A0 fields and two area-0 trigger bindings are writable outside
LGHT and XMUL. Keep the remaining bytes for comparison and fail on differences.
"""
import copy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import uuid

from . import (gpa6, gpa6_backup, gpa6_config, gpa6_haptics, gpa6_macros,
               gpa6_profile, identity, mapping, vader5)

SCHEMA = "openflydigi.vader5.backup.v1"
SOURCE_FIELDS = {"device_type", "features_raw", "firmware", "format_versions",
                 "uid", "mock", "slot", "captured_at"}


class Config:
    """Keep the original layout for recovery. Only new mapping edits use 1.10."""

    def __init__(self, blocks, source):
        self.source = copy.deepcopy(source)
        self.cfg_id = source["slot"]
        self.global_data = bytearray(blocks[1])
        self.lighting = bytes(blocks[4])
        self.mapping = gpa6_profile.MappingConfig(blocks[5], self.cfg_id)
        self.motors = gpa6_haptics.MotorConfig(blocks[6])
        self._captured_mapping = bytes(blocks[5])

    def blocks(self):
        return {1: bytes(self.global_data), 4: bytes(self.lighting),
                5: bytes(self.mapping.blob), 6: bytes(self.motors.blob)}

    def copy(self):
        return copy.deepcopy(self)

    def settings(self):
        return gpa6_config.global_config(self.global_data, vader5.VERSIONS[0])

    def set_setting(self, name, value):
        if name not in gpa6_config.GLOBAL_FIELDS:
            raise ValueError(f"unsupported Vader setting {name}")
        allowed = gpa6_config.GLOBAL_FIELDS[name][2]
        if type(value) is not type(allowed[0]) or value not in allowed:
            raise ValueError(f"invalid value for {name}")
        _, region = gpa6_config.global_field(name)
        self.global_data[region] = int(value).to_bytes(region.stop - region.start, "little")

    def upgrade_mapping(self):
        if gpa6_config.mapping_header(self.mapping.blob)["version"] != "1.10":
            self.mapping.blob[:] = gpa6_profile.upgrade_to_110(self.mapping.blob)

    def vibration(self, target):
        return gpa6_haptics.HapticConfig(self.mapping.blob, self.motors.blob,
                                         trigger_haptic=False).vibration(target)

    def set_vibration(self, target, *, enabled=None, level=None):
        """Rotary grip curves and independent trigger vibration, without scenes."""
        if enabled is not None and type(enabled) is not bool:
            raise ValueError("enabled must be boolean")
        if level is not None and (type(level) is not int or not 1 <= level <= 5):
            raise ValueError("vibration level must be 1..5")
        if target == "grips":
            if enabled is None and level is None:
                return
            self.upgrade_mapping()
            curve = {}
            if level is not None:
                curve = dict(start=(0, 0), end=(255, gpa6_haptics.GRIP_LEVELS[level]), points=[])
                if enabled is None:
                    enabled = True
            for side in gpa6_haptics.SIDES:
                self.mapping._set_vibration_curve("grip", side, enabled=enabled, **curve)
            return
        current = self.motors.trigger(target)
        if level is not None:
            self.upgrade_mapping()
            gpa6_haptics.set_trigger_level(self.mapping, target, level)
        if enabled is True and current["mode"] != 2:
            self.motors.set_trigger(target, 2, gpa6_haptics.BIND_PARAMS)
        elif enabled is False:
            self.motors.set_trigger(target, 0)


def _validate_source(source):
    if not isinstance(source, dict) or set(source) != SOURCE_FIELDS:
        raise ValueError("missing or unexpected Vader backup source fields")
    firmware = source["firmware"]
    versions = source["format_versions"]
    if (type(source["device_type"]) is not int or source["device_type"] != vader5.DEVICE_TYPE
            or type(source["features_raw"]) is not int or source["features_raw"] != vader5.FEATURES
            or not isinstance(firmware, list) or len(firmware) != 7 or firmware[0] != vader5.MAIN_FIRMWARE
            or versions != list(vader5.VERSIONS)
            or not all(type(v) is int and 0 <= v <= 65535 for v in firmware + versions)
            or not vader5.valid_uid(source["uid"]) or type(source["mock"]) is not bool
            or type(source["slot"]) is not int or source["slot"] not in range(4)
            or not isinstance(source["captured_at"], str)
            or datetime.fromisoformat(source["captured_at"]).tzinfo is None):
        raise ValueError("invalid Vader backup identity, firmware, formats or slot")


def _validate_mapping(config):
    blob = config.mapping.blob
    decoded = vader5.inspect_mapping(blob)
    if decoded.get("activation_warnings"):
        raise gpa6.ProtocolError("Vader mapping refused: " + ", ".join(decoded["activation_warnings"]))
    if decoded["version"] != "1.10":
        if blob != config._captured_mapping:
            raise gpa6.ProtocolError("Vader mapping edits require XMUL 1.10")
        # A4 rejects sparse old layouts and normalizes old left-stick gyro
        # records. Neither can be promised as a byte-exact rollback.
        if (config.mapping.layer_ids() != list(range(decoded["layer_count"]))
                or config.mapping.motion()["target"] == mapping.MOTION_LEFT_STICK):
            raise gpa6.ProtocolError("older XMUL mapping cannot be restored exactly")
    for layer in decoded["layers"]:
        for macro in config.mapping.macros(layer=layer["id"]):
            gpa6_macros.encode_record(macro["macro_id"], macro["steps"], macro["type"], macro["interval"])
    config.mapping.motion()
    for side in gpa6_haptics.SIDES:
        for control in ("stick", "trigger"):
            config.mapping.response_curve(control, side)
        for control in ("grip", "trigger"):
            config.mapping.vibration_curve(control, side)


def validate(config):
    """Check all domains, including nested records opaque to diagnostics."""
    _validate_source(config.source)
    if config.cfg_id != config.source["slot"] or config.global_data[:2] != bytes([1, config.cfg_id]):
        raise gpa6.ProtocolError("Vader global prefix or active slot mismatch")
    config.settings()
    for name, (_, _, values) in gpa6_config.GLOBAL_FIELDS.items():
        _, region = gpa6_config.global_field(name)
        if int.from_bytes(config.global_data[region], "little") not in values:
            raise gpa6.ProtocolError(f"unsupported value of {name} in Vader backup")
    for ram, magic in ((4, b"LGHT"), (5, b"XMUL")):
        data = config.lighting if ram == 4 else config.mapping.blob
        if len(data) > gpa6.MAX_RAM_SIZE or data[4:8] != magic:
            raise gpa6.ProtocolError(f"expected a bounded wrapped {magic.decode()} block")
    gpa6_config.encode_lighting(gpa6_config.lighting_config(config.lighting))
    _validate_mapping(config)
    gpa6.grip_restore(config.motors.blob)
    for side in gpa6_haptics.SIDES:
        trigger = config.motors.trigger(side)
        if (trigger["mode"] not in (0, 2)
                or trigger["record"] != bytes([trigger["mode"]]) + trigger["params"].ljust(10, b"\0")):
            raise gpa6.ProtocolError(f"unsupported or non-restorable {side} trigger record")


def _digest(doc):
    payload = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def pack_config(config):
    validate(config)
    blocks = {gpa6_config.RAM_BLOCKS[ram]: data.hex() for ram, data in config.blocks().items()}
    doc = {"schema": SCHEMA, "source": config.source, "blocks": blocks}
    doc["sha256"] = _digest(doc)
    return (json.dumps(doc, indent=2) + "\n").encode()


def unpack_config(data):
    if len(data) > gpa6_backup.MAX_PACKAGE_SIZE:
        raise ValueError("Vader backup too large")
    try:
        doc = json.loads(data, object_pairs_hook=gpa6_backup._unique_object)
        if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA
                or set(doc) != {"schema", "source", "blocks", "sha256"}):
            raise ValueError("expected an OpenFlydigi Vader GPA6 backup, not a diagnostic snapshot or other profile")
        if doc.pop("sha256") != _digest(doc):
            raise ValueError("Vader backup checksum mismatch")
        _validate_source(doc["source"])
        raw = doc["blocks"]
        if not isinstance(raw, dict) or set(raw) != set(gpa6_config.RAM_BLOCKS.values()):
            raise ValueError("missing or unexpected Vader backup blocks")
        blocks = {}
        for ram, name in gpa6_config.RAM_BLOCKS.items():
            value = raw[name]
            if not isinstance(value, str) or not 0 < len(value) <= 2 * gpa6.MAX_RAM_SIZE:
                raise ValueError(f"invalid Vader {name} block")
            blocks[ram] = bytes.fromhex(value)
            if value != blocks[ram].hex():
                raise ValueError(f"invalid Vader {name} encoding")
        config = Config(blocks, doc["source"])
        validate(config)
        return config
    except (KeyError, TypeError, RecursionError, UnicodeError) as exc:
        raise ValueError("malformed Vader backup") from exc


def load_config(path):
    with open(path, "rb") as stream:
        return unpack_config(stream.read(gpa6_backup.MAX_PACKAGE_SIZE + 1))


def export_config(path, config):
    """Publish to a new file only, with the same atomicity as diagnostics."""
    gpa6_config.write_snapshot(path, json.loads(pack_config(config)))


def recovery_path():
    root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return root / "openflydigi/vader5/recovery" / (uuid.uuid4().hex + ".json")


def _from_snapshot(snapshot):
    source = {key: snapshot["info"][key] for key in ("device_type", "firmware", "features_raw")}
    source.update({key: snapshot[key] for key in ("uid", "mock", "captured_at", "format_versions")})
    source["slot"] = snapshot["active_slot"]
    config = Config({b["ram_id"]: bytes.fromhex(b["data_hex"]) for b in snapshot["blocks"].values()}, source)
    validate(config)
    return config


def read_config(ctrl, *, expected_uid):
    return _from_snapshot(vader5.snapshot(ctrl, expected_uid=expected_uid))


def _plan(before, wanted):
    """Build reversible steps, refusing changes outside known writable fields."""
    for key in SOURCE_FIELDS - {"captured_at"}:
        if before.source[key] != wanted.source[key]:
            raise gpa6.ProtocolError(f"Vader backup {key} differs from the active controller or slot")

    old, new = before.blocks(), wanted.blocks()
    steps = []
    current = old[1]
    for name in gpa6_config.GLOBAL_FIELDS:
        _, region = gpa6_config.global_field(name)
        if current[region] != new[1][region]:
            after = current[:region.start] + new[1][region] + current[region.stop:]
            steps.append((1, current, after, name))
            current = after
    if current != new[1]:
        raise gpa6.ProtocolError("Vader backup differs in non-writable global bytes")

    motors = gpa6_haptics.MotorConfig(old[6])
    for ram in (4, 5):
        if old[ram] != new[ram]:
            steps.append((ram, old[ram], new[ram], None))
    for side in gpa6_haptics.SIDES:
        src, dst = motors.trigger(side), wanted.motors.trigger(side)
        if src["record"] == dst["record"]:
            continue
        for trigger in (src, dst):
            if trigger["mode"] == 2 and trigger["params"] not in (b"\x00\x40\x01", gpa6_haptics.BIND_PARAMS):
                raise gpa6.ProtocolError(f"unsupported Vader {side} trigger binding")
        previous = bytes(motors.blob)
        motors.set_trigger(side, dst["mode"], dst["params"])
        steps.append((6, previous, bytes(motors.blob), side))
    if motors.blob != new[6]:
        raise gpa6.ProtocolError("Vader backup differs in non-writable motor bytes")
    return steps


def check_compatible(current, wanted):
    """Offline preflight for a restore preview. The writer repeats this live."""
    validate(current)
    validate(wanted)
    _plan(current, wanted)


class _WriteTransport(vader5._ReadOnly):
    """Permit only the configuration commands, under a live identity guard."""

    def __init__(self, ctrl, check):
        super().__init__(ctrl)
        self.check = check

    def send(self, report, wait, until=None):
        command = report[3]
        if command not in (0xa0, 0xa4, 0xa7, 0x53):
            return super().send(report, wait, until)
        if command == 0x53 and (report[5] != 0 or report[6] > 1 or report[7] not in (0, 2)):
            raise gpa6.ProtocolError("only persistent Vader trigger vibration is writable")
        # Recheck at begin, commit and abort, even if an A4 transfer lost
        # its ACK. Offset-addressed data chunks only fill the staging buffer.
        if command != 0xa4 or report[5] != 1:
            self.check()
        return self._send(report, wait=wait, until=until)


def write_config(ctrl, config, *, expected_uid, expected_slot, expected_config, recovery_path, save=False):
    """Write only the state the user reviewed, after a fresh recovery backup.

    Verify every command against all four blocks. Reverse only our own exact
    intermediate states. A7 is a separate, deferred operation and cannot be
    undone or safely repeated after a lost acknowledgment.
    """
    if type(expected_slot) is not int or expected_slot not in range(4) or type(save) is not bool:
        raise ValueError("expected an active slot in 0..3 and a boolean save flag")
    wanted = config.copy()
    check_compatible(expected_config, wanted)
    if expected_config.cfg_id != expected_slot or expected_config.source["uid"] != expected_uid:
        raise gpa6.ProtocolError("selected Vader UUID or slot differs from the reviewed configuration")
    with ctrl.claim(timeout=0):
        snapshot = vader5.snapshot(ctrl, expected_uid=expected_uid)
        before = _from_snapshot(snapshot)
        steps = _plan(before, wanted)
        if before.blocks() != expected_config.blocks():
            raise gpa6.ProtocolError("Vader configuration changed before write. Reload the active slot.")
        if not steps and not save:
            return before

        path = Path(recovery_path)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        export_config(path, before)
        recovered = load_config(path)
        if recovered.source != before.source or recovered.blocks() != before.blocks():
            raise gpa6.ProtocolError("Vader recovery backup did not verify")

        reader = gpa6.Protocol(vader5._ReadOnly(ctrl))

        def check():
            info = reader.info()
            if (info["device_type"] != vader5.DEVICE_TYPE or info["features_raw"] != vader5.FEATURES
                    or list(info["firmware"]) != before.source["firmware"] or reader.uid() != expected_uid):
                raise identity.WrongDevice("Vader identity or firmware changed during write")
            if reader.versions() != vader5.VERSIONS:
                raise gpa6.ProtocolError("Vader configuration formats changed during write")
            state = reader.config_state()
            if state[0] != expected_slot or any(state[i + 1] != crc for i, crc in
                    enumerate(snapshot["slot_crc16"]) if i != expected_slot):
                raise gpa6.ProtocolError("Vader active slot or another profile changed during write")

        writer = gpa6.Protocol(_WriteTransport(ctrl, check))
        gpa6_config.write_profile_steps(writer, expected_slot, before.blocks(), steps,
                                        check_identity=check, read_ram=reader.read_ram, save=False, verify_staged=True)
        if save:
            try:
                writer.save_slot(expected_slot)
            except Exception as exc:
                raise gpa6.ProtocolError(f"Vader Save unconfirmed. Verify after reconnect. {exc}") from exc
        check()
        result = read_config(ctrl, expected_uid=expected_uid)
        if result.blocks() != wanted.blocks():
            raise gpa6.ProtocolError("Vader configuration changed after write. Reload before continuing.")
        return result
