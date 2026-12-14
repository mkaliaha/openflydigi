# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Lossless native Vader drafts, restore validation and reversible write plans.

The 7.2.2.8 loader accepts some older layouts. Keep their original bytes for
recovery. New mapping edits use XMUL 1.10 under the qualified Vader rules.
"""
from __future__ import annotations

from collections import Counter
import copy
from typing import Any, Mapping, Protocol

from ..codecs.gpa6 import actions, blocks, feedback, inspection, macros, migration, profile, rules, wire
from ..codecs.gpa6.issues import Issue
from ..codecs.gpa6.motors import MotorConfig, SIDES
from . import builds, controls
from .devices import Driver
from .native import SOURCE_FIELDS, Plan, Snapshot, validate_provenance
from .native_plan import Triggers, plan_blocks
from .settings import validate_global


class _Profile(Protocol):
    """The portable profile omits the global block of a full backup."""
    source: dict[str, Any]
    mapping: profile.MappingConfig
    lighting: bytes
    motors: MotorConfig
    _captured_mapping: bytes


class Config:
    """Keep the original layout for recovery. Only new mapping edits use 1.10."""

    def __init__(self, blocks: Mapping[int, bytes | bytearray], source: dict[str, Any]) -> None:
        self.source = copy.deepcopy(source)
        self.cfg_id = source["slot"]
        self.global_data = bytearray(blocks[1])
        self.lighting = bytes(blocks[4])
        self.mapping = profile.MappingConfig(blocks[5], self.cfg_id)
        self.motors = MotorConfig(blocks[6])
        self._captured_mapping = bytes(blocks[5])

    def blocks(self) -> dict[int, bytes]:
        return {1: bytes(self.global_data), 4: bytes(self.lighting),
                5: bytes(self.mapping.blob), 6: bytes(self.motors.blob)}

    def freeze(self) -> Snapshot:
        """Capture a draft without requiring a currently activatable mapping."""
        validate_source(self.source)
        _check_slot(self)
        return Snapshot.capture(self, captured_mapping=self._captured_mapping)

    @classmethod
    def thaw(cls, snapshot: Snapshot) -> Config:
        if snapshot.captured_mapping is None:
            raise ValueError("missing original Vader mapping")
        result = cls(snapshot.blocks(), snapshot.source())
        if result.source["uid"] != snapshot.uid or result.cfg_id != snapshot.slot:
            raise wire.ProtocolError("Vader snapshot identity mismatch")
        result._captured_mapping = snapshot.captured_mapping
        return result

    def describe_mapping(self) -> dict[str, Any]:
        return inspection.describe(self.mapping.blob, rules=rules.from_info(self.source))

    def playback_issues(self) -> tuple[Issue, ...]:
        return inspection.playback_issues(self.mapping.blob, rules=rules.from_info(self.source))

    def matches_snapshot(self, other: Config) -> bool:
        """Check the controller, firmware, active slot and all captured RAM blocks."""
        return self.freeze().same_baseline(other.freeze())

    def copy(self) -> Config:
        return copy.deepcopy(self)

    def settings(self) -> dict[str, Any]:
        return blocks.global_config(self.global_data, self.source["format_versions"][0])

    def set_setting(self, name: str, value: bool | int) -> None:
        validate_global(name, value)
        _, region = blocks.global_field(name)
        self.global_data[region] = int(value).to_bytes(region.stop - region.start, "little")

    def upgrade_mapping(self) -> None:
        if blocks.mapping_header(self.mapping.blob)["version"] != "1.10":
            self.mapping.blob[:] = migration.upgrade_to_110(self.mapping.blob)

    def vibration(self, target: str) -> dict[str, Any]:
        return feedback.HapticConfig(self.mapping.blob, self.motors.blob,
                                     trigger_haptic=False).vibration(target)

    def set_vibration(self, target: str, *, enabled: bool | None = None, level: int | None = None) -> None:
        """Rotary grip curves and independent trigger vibration, without scenes."""
        if enabled is not None and type(enabled) is not bool:
            raise ValueError("enabled must be boolean")
        if level is not None and (type(level) is not int or not 1 <= level <= 5):
            raise ValueError("vibration level must be 1..5")
        if target == "grips":
            if enabled is None and level is None:
                return
            self.upgrade_mapping()
            curve: dict[str, Any] = {}
            if level is not None:
                curve = dict(start=(0, 0), end=(255, feedback.GRIP_LEVELS[level]), points=[])
                if enabled is None:
                    enabled = True
            for side in SIDES:
                self.mapping._set_vibration_curve("grip", side, enabled=enabled, **curve)
            return
        current = self.motors.trigger(target)
        if level is not None:
            self.upgrade_mapping()
            feedback.set_trigger_level(self.mapping, target, level)
        if enabled is True and current["mode"] != 2:
            self.motors.set_trigger(target, 2, feedback.BIND_PARAMS)
        elif enabled is False:
            self.motors.set_trigger(target, 0)


def validate_source(source: dict[str, Any]) -> None:
    validate_provenance(source, Driver.VADER5)
    build = builds.vader_for(source["device_type"], source["firmware"][0], source["features_raw"])
    if build is None or tuple(source["format_versions"]) != build.versions:
        raise ValueError("invalid Vader backup identity, firmware, formats or slot")


class MappingRefused(wire.ProtocolError):
    """Firmware can refuse an otherwise readable mapping."""

    def __init__(self, decoded: dict[str, Any], issues: tuple[Issue, ...], build: rules.BuildRules) -> None:
        self.issues = tuple(issues)
        self._build = build
        self._identities = Counter(issue.repair_identity for issue in self.issues)
        # Each direct self-binding on an extra button accounts for exactly
        # one warning. A local remap cannot repair other kinds of failures.
        buttons = [key for key, target in decoded["layers"][0]["overrides"].items()
                   if key == target and key not in actions.ONBOARD_OUTPUTS]
        local = Counter(("unsupported_output", ("binding", 0, key, 0)) for key in buttons)
        failures = Counter((issue.code, issue.location) for issue in self.issues)
        self.shortcut_buttons = ([key.upper() for key in buttons]
                                 if decoded["version"] == "1.10" and local == failures else [])
        messages = dict.fromkeys(issue.message for issue in self.issues)
        super().__init__("Vader mapping refused: " + ", ".join(messages))

    def is_partial_repair(self, previous: profile.MappingConfig) -> bool:
        """Only for editing a local draft. Both layouts must be compared as 1.10."""
        issues = inspection.activation_issues(previous.blob, rules=self._build)
        prior = Counter(issue.repair_identity for issue in issues)
        # Counter comparisons were added in Python 3.10.
        return self._identities != prior and not (self._identities - prior)

    def recovery(self, config: Config) -> str:
        if self.shortcut_buttons and config.settings()["local_mapping"]:
            holds = " ".join(f"Hold Turbo + {key} + A for 1.7 seconds, then release."
                             for key in self.shortcut_buttons)
            return (f"Profile {config.cfg_id + 1} cannot activate because an extra button maps to itself on XMUL 1.10. "
                    f"Save diagnostics first. These steps replace the affected bindings with A. {holds} "
                    "Read the profile again, then reset or remap the affected buttons or restore an earlier backup.")
        return f"{self}. Cannot make a restorable backup. Save diagnostics before changing the profile on the pad."


def _validate_mapping(config: _Profile) -> None:
    blob = config.mapping.blob
    build = rules.from_info(config.source)
    report = inspection.inspect_mapping(blob, rules=build)
    decoded = report.decoded
    if report.activation:
        raise MappingRefused(decoded, report.activation, build)
    if decoded["version"] != "1.10":
        if blob != config._captured_mapping:
            raise wire.ProtocolError("Vader mapping edits require XMUL 1.10")
        # A4 rejects sparse old layouts and normalizes old left-stick gyro
        # records. Neither can be promised as a byte-exact rollback.
        if (config.mapping.layer_ids() != list(range(decoded["layer_count"]))
                or config.mapping.motion()["target"] == controls.MOTION_LEFT_STICK):
            raise wire.ProtocolError("older XMUL mapping cannot be restored exactly")
    for layer in decoded["layers"]:
        for macro in config.mapping.macros(layer=layer["id"]):
            macros.validate_stored_record(macro)
    config.mapping.motion()
    for side in SIDES:
        for control in ("stick", "trigger"):
            config.mapping.response_curve(control, side)
        for control in ("grip", "trigger"):
            config.mapping.vibration_curve(control, side)


def validate_profile(config: _Profile) -> None:
    """The library and full backups share profile and source validation."""
    validate_source(config.source)
    for ram, magic in ((4, b"LGHT"), (5, b"XMUL")):
        data = config.lighting if ram == 4 else config.mapping.blob
        if len(data) > wire.MAX_RAM_SIZE or data[4:8] != magic:
            raise wire.ProtocolError(f"expected a bounded wrapped {magic.decode()} block")
    blocks.encode_lighting(blocks.lighting_config(config.lighting))
    _validate_mapping(config)
    wire.grip_restore(config.motors.blob)
    for side in SIDES:
        trigger = config.motors.trigger(side)
        if (trigger["mode"] not in (0, 2)
                or trigger["record"] != bytes([trigger["mode"]]) + trigger["params"].ljust(10, b"\0")):
            raise wire.ProtocolError(f"unsupported or non-restorable {side} trigger record")


def _check_slot(config: Config) -> None:
    if (type(config.cfg_id) is not int or config.cfg_id != config.source["slot"]
            or config.global_data[:2] != bytes([1, config.cfg_id])):
        raise wire.ProtocolError("Vader global prefix or active slot mismatch")


def validate(config: Config) -> None:
    """Check all domains, including nested records opaque to diagnostics."""
    validate_profile(config)
    _check_slot(config)
    config.settings()
    for name in blocks.GLOBAL_FIELDS:
        blocks.restorable_global(config.global_data, name)


def plan(before: Config, wanted: Config, *, save: bool = False) -> Plan:
    """Build reversible steps, refusing changes outside known writable fields.

    Any write, including a standalone Save, needs a restorable copy of all
    four active blocks. A1 cannot detect changes to lighting or motors.
    """
    if type(save) is not bool:
        raise ValueError("expected a boolean save flag")
    validate(before)
    validate(wanted)
    for key in SOURCE_FIELDS - {"captured_at"}:
        if before.source[key] != wanted.source[key]:
            raise wire.ProtocolError(f"Vader backup {key} differs from the active controller or slot")

    return plan_blocks(before.freeze(), wanted.freeze(), save=save,
                       triggers=Triggers.VIBRATION, allow_globals=True)


def check_compatible(current: Config, wanted: Config) -> None:
    """Offline preflight for a restore preview. The writer repeats this live."""
    plan(current, wanted)
