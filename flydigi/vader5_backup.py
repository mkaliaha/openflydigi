# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Restorable active-slot plus global backups for Vader 5 Pro GPA6 7.2.2.8.

A2 can flush pending edits. Only explicit slot selection may send it.
A backup is bound to the controller, firmware, formats and original slot.
Only the known A0 fields and two area-0 trigger bindings are writable outside
LGHT and XMUL. Keep the remaining bytes for comparison and fail on differences.
"""
from collections import Counter
import copy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import uuid
import zlib

from . import (gpa6, gpa6_backup, gpa6_config, gpa6_haptics, gpa6_macros,
               gpa6_profile, identity, mapping, vader5)

SCHEMA = "openflydigi.vader5.backup.v1"
SOURCE_FIELDS = {"device_type", "features_raw", "firmware", "format_versions",
                 "uid", "mock", "slot", "captured_at"}
# SHA-256 of wrapped RAM 5 after a clean boot of 7.2.2.8 in tools/replay-vader5.
# A1 cannot distinguish a missing store record from a zero CRC16.
_FACTORY_MAPPING_SHA256 = "e64020d28fb46cd1e96f2524f67e986295c2c0df095cd26cd48658c682398cd7"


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

    def matches_snapshot(self, other):
        """Check the controller, firmware, active slot and all captured RAM blocks."""
        return self.blocks() == other.blocks() and all(
            self.source[key] == other.source[key] for key in SOURCE_FIELDS - {"captured_at"})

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


class MappingRefused(gpa6.ProtocolError):
    """Firmware can refuse an otherwise readable mapping."""

    def __init__(self, decoded):
        self._warnings = Counter(decoded["activation_warnings"])
        # Each direct self-binding on an extra button accounts for exactly
        # one warning. A local remap cannot repair other kinds of failures.
        buttons = [key.upper() for key, target in decoded["layers"][0]["overrides"].items()
                   if key == target and key not in gpa6_profile.ONBOARD_OUTPUTS]
        self.shortcut_buttons = (buttons if decoded["version"] == "1.10"
                                 and len(buttons) == sum(self._warnings.values()) else [])
        super().__init__("Vader mapping refused: " + ", ".join(self._warnings))

    def is_partial_repair(self, previous):
        """Only for editing a local draft. Both layouts must be compared as 1.10."""
        decoded = vader5.inspect_mapping(previous.blob, count_conflicts=True)
        prior = Counter(decoded.get("activation_warnings", ()))
        return self._warnings != prior and not (self._warnings - prior)

    def recovery(self, config):
        if self.shortcut_buttons and config.settings()["local_mapping"]:
            holds = " ".join(f"Hold Turbo + {key} + A for 1.7 seconds, then release."
                             for key in self.shortcut_buttons)
            return (f"Profile {config.cfg_id + 1} cannot activate because an extra button maps to itself on XMUL 1.10. "
                    f"Save diagnostics first. These steps replace the affected bindings with A. {holds} "
                    "Read the profile again, then reset or remap the affected buttons or restore an earlier backup.")
        return f"{self}. Cannot make a restorable backup. Save diagnostics before changing the profile on the pad."


def _validate_mapping(config):
    blob = config.mapping.blob
    decoded = vader5.inspect_mapping(blob, count_conflicts=True)
    if decoded.get("activation_warnings"):
        raise MappingRefused(decoded)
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
            gpa6_macros.validate_stored_record(macro)
    config.mapping.motion()
    for side in gpa6_haptics.SIDES:
        for control in ("stick", "trigger"):
            config.mapping.response_curve(control, side)
        for control in ("grip", "trigger"):
            config.mapping.vibration_curve(control, side)


def validate_profile(config):
    """The library and full backups share profile and source validation."""
    _validate_source(config.source)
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


def validate(config):
    """Check all domains, including nested records opaque to diagnostics."""
    validate_profile(config)
    if config.cfg_id != config.source["slot"] or config.global_data[:2] != bytes([1, config.cfg_id]):
        raise gpa6.ProtocolError("Vader global prefix or active slot mismatch")
    config.settings()
    for name, (_, _, values) in gpa6_config.GLOBAL_FIELDS.items():
        _, region = gpa6_config.global_field(name)
        if int.from_bytes(config.global_data[region], "little") not in values:
            raise gpa6.ProtocolError(f"unsupported value of {name} in Vader backup")


def _digest(doc):
    payload = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def pack_config(config):
    validate(config)
    blocks = {gpa6_config.RAM_BLOCKS[ram]: data.hex() for ram, data in config.blocks().items()}
    doc = {"schema": SCHEMA, "source": config.source, "blocks": blocks}
    doc["sha256"] = _digest(doc)
    return (json.dumps(doc, indent=2) + "\n").encode()


def decode_blocks(raw, domains):
    """Require the exact set of RAM blocks and canonical, bounded hex."""
    if not isinstance(raw, dict) or set(raw) != set(domains.values()):
        raise ValueError("missing or unexpected Vader backup blocks")
    blocks = {}
    for ram, name in domains.items():
        value = raw[name]
        if not isinstance(value, str) or not 0 < len(value) <= 2 * gpa6.MAX_RAM_SIZE:
            raise ValueError(f"invalid Vader {name} block")
        blocks[ram] = bytes.fromhex(value)
        if value != blocks[ram].hex():
            raise ValueError(f"invalid Vader {name} encoding")
    return blocks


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
        blocks = decode_blocks(doc["blocks"], gpa6_config.RAM_BLOCKS)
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
    try:
        validate(config)
    except MappingRefused as exc:
        # Advice for live RAM only. A bad import or proposed edit says
        # nothing about the controller's current shortcut settings.
        raise gpa6.ReloadRequired(exc.recovery(config)) from exc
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


def _save_recovery(path, before):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    export_config(path, before)
    recovered = load_config(path)
    if recovered.source != before.source or recovered.blocks() != before.blocks():
        raise gpa6.ProtocolError("Vader recovery backup did not verify")


def _check_ram(reader, slot, blocks):
    """Recheck the reviewed or intermediate RAM as close to dispatch as possible."""
    # A1 alone cannot detect lighting or motor edits. Check XMUL last so
    # a shortcut completed during any of the other queries is visible.
    for ram in (4, 6, 1, 5):
        data = blocks[ram]
        if reader.ram_info(ram) != (slot, len(data), zlib.crc32(data)):
            name = gpa6_config.RAM_BLOCKS[ram]
            raise gpa6.ReloadRequired(f"Vader {name} data or slot changed. Reload the active profile.")


class _SlotTransport(vader5._ReadOnly):
    """Allow one specific A2 on this handle. The profile writer has no A2."""

    def __init__(self, ctrl, slot):
        super().__init__(ctrl)
        self._selection = self.report_layout.wrap(gpa6.frame(0xa2, bytes([slot])))

    def send(self, report, wait, until=None):
        if report != self._selection:
            return super().send(report, wait, until)
        self._selection = None
        return self._send(report, wait=wait, until=until)


def _factory_mapping(ctrl, config):
    """Only these exact bytes can be recovered in the absence of a stored record."""
    blob = config.mapping.blob
    if config.source["mock"] and blob == getattr(ctrl, "mock_factory_mapping", None):
        return True
    return hashlib.sha256(blob).hexdigest() == _FACTORY_MAPPING_SHA256


def switch_slot(ctrl, slot, *, expected_uid, expected_config, recovery_path, cancelled=None):
    """Back up the outgoing slot before explicitly selecting another.

    A2 may flush pending edits even without A7. Never switch back or repeat
    the command on failure. Only publish a verified destination profile.
    """
    if type(slot) is not int or slot not in range(4):
        raise ValueError("expected a profile slot in 0..3")
    validate(expected_config)
    if expected_config.source["uid"] != expected_uid:
        raise identity.WrongDevice("selected Vader UUID differs from the reviewed configuration")

    def reviewed():
        current = read_config(ctrl, expected_uid=expected_uid)
        if not current.matches_snapshot(expected_config):
            raise gpa6.ReloadRequired("Vader configuration or slot changed before switch. Reload the active slot.")
        return current

    with ctrl.claim(timeout=0):
        before = reviewed()
        if before.cfg_id == slot:
            return before
        _save_recovery(recovery_path, before)
        reviewed()
        protocol = gpa6.Protocol(_SlotTransport(ctrl, slot))
        # A2 can flush all four domains even without an explicit Save.
        _check_ram(protocol, before.cfg_id, before.blocks())
        if cancelled is not None and cancelled.is_set():
            raise gpa6.ProtocolError("profile selection cancelled")
        try:
            ack = protocol.select_slot(slot, previous=before.cfg_id)
            # The ACK can expose a remap between the last check and A2.
            # Check A1 again after the queued switch. An untouched factory
            # slot can have no stored record and report zero once inactive.
            crc = int.from_bytes(before.mapping.blob[2:4], "little")
            if ack[1 + before.cfg_id] != crc:
                raise gpa6.ProtocolError("Outgoing mapping changed after the recovery backup.")
            snapshot = vader5.snapshot(ctrl, expected_uid=expected_uid)
            stored = snapshot["slot_crc16"][before.cfg_id]
            if stored == 0:
                # Even an edited mapping can have CRC16 zero.
                if not _factory_mapping(ctrl, before):
                    raise gpa6.ProtocolError("Could not verify the outgoing mapping was stored.")
            elif stored != crc:
                raise gpa6.ProtocolError("Outgoing mapping changed during the switch.")
            result = _from_snapshot(snapshot)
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


class _WriteTransport(vader5._ReadOnly):
    """Permit only the configuration commands, under a live identity guard."""

    def __init__(self, ctrl, check, cancelled):
        super().__init__(ctrl)
        self.check = check
        self.cancelled = cancelled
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
        # The desktop selection can change while verifying the recovery file
        # and reading the pad. Once started, finish or roll back on this handle.
        if self.cancelled is not None:
            if self.cancelled.is_set():
                raise gpa6.ProtocolError("Vader write cancelled before transmission")
            self.cancelled = None
        # A4 begin, chunks and abort only affect the staging buffer. Journal
        # the commit before sending, including when its reply is lost.
        if self.record is not None and (command != 0xa4 or report[5] == 2):
            self.record()
            self.record = None
        if command == 0xa4 and report[5] == 0:
            self.a4_begin_sent = True
        return self._send(report, wait=wait, until=until)


def write_config(ctrl, config, *, expected_uid, expected_slot, expected_config, recovery_path,
                 save=False, cancelled=None):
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
        if not before.matches_snapshot(expected_config):
            raise gpa6.ReloadRequired("Vader configuration changed before write. Reload the active slot.")
        steps = _plan(before, wanted)
        if not steps and not save:
            return before

        _save_recovery(recovery_path, before)

        reader = gpa6.Protocol(vader5._ReadOnly(ctrl))

        def check(blocks=None):
            info = reader.info()
            if (info["device_type"] != vader5.DEVICE_TYPE or info["features_raw"] != vader5.FEATURES
                    or list(info["firmware"]) != before.source["firmware"] or reader.uid() != expected_uid):
                raise identity.WrongDevice("Vader identity or firmware changed during write")
            if reader.versions() != vader5.VERSIONS:
                raise gpa6.ReloadRequired("Vader configuration formats changed during write")
            state = reader.config_state()
            if state[0] != expected_slot or any(state[i + 1] != crc for i, crc in
                    enumerate(snapshot["slot_crc16"]) if i != expected_slot):
                raise gpa6.ReloadRequired("Vader active slot or another profile changed during write")
            if blocks is not None:
                _check_ram(reader, expected_slot, blocks)

        transport = _WriteTransport(ctrl, check, cancelled)
        writer = gpa6.Protocol(transport)
        gpa6_config.write_profile_steps(writer, expected_slot, before.blocks(), steps,
                                       check_identity=check, read_ram=reader.read_ram, save=False,
                                       verify_staged=True, before_write=transport.expect)
        if save:
            transport.expect(wanted.blocks())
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
        if result.blocks() != wanted.blocks():
            raise gpa6.ReloadRequired("Vader configuration changed after write. Reload before continuing.")
        return result
