# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Lossless GPA6 Vader drafts, restore validation and reversible write plans.

The 7.2.2.8 loader accepts some older layouts. Keep their original bytes for
recovery. New mapping edits use XMUL 1.10 under the qualified Vader rules.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

from ..codecs.gpa6 import actions, blocks, inspection, macros, profile, rules, wire
from ..codecs.gpa6.issues import Issue
from ..codecs.gpa6.motors import SIDES
from ..codecs.gpa6.profiles import Gpa6Config, validate_domains
from . import builds, controls
from .devices import Driver
from .gpa6_profile import SOURCE_FIELDS, Plan, Snapshot, validate_provenance
from .gpa6_plan import Triggers, plan_blocks


class Config(Gpa6Config):
    """Keep the original layout for recovery. Only new mapping edits use 1.10."""

    cfg_id: int
    _captured_mapping: bytes

    def __init__(self, blocks: Mapping[int, bytes | bytearray], source: dict[str, Any]) -> None:
        super().__init__(blocks[5], blocks[4], blocks[6], source, cfg_id=source["slot"], global_data=blocks[1])
        self._captured_mapping = bytes(blocks[5])

    @property
    def global_data(self) -> bytearray:
        return self.require_global()

    @global_data.setter
    def global_data(self, data: bytes | bytearray) -> None:
        self._global = bytearray(data)

    def freeze(self) -> Snapshot:
        """Capture a draft without requiring a currently activatable mapping."""
        validate_source(self.source)
        _check_slot(self)
        return super().freeze()

    @classmethod
    def thaw(cls, snapshot: Snapshot) -> Config:
        if snapshot.captured_mapping is None:
            raise ValueError("missing original Vader mapping")
        result = cls(snapshot.blocks(), snapshot.source())
        if result.source["uid"] != snapshot.uid or result.cfg_id != snapshot.slot:
            raise wire.ProtocolError("Vader snapshot identity mismatch")
        result._captured_mapping = snapshot.captured_mapping
        return result

    @classmethod
    def from_active(cls, ram: dict[int, bytes], source: dict[str, Any]) -> Config:
        result = cls(ram, source)
        try:
            result.validate()
        except MappingRefused as exc:
            # Shortcut advice is valid only for a live capture. A bad package
            # or proposed edit says nothing about the controller's current RAM.
            raise wire.ReloadRequired(exc.recovery(result)) from exc
        return result

    def validate(self) -> None:
        validate(self)

    def describe_mapping(self) -> dict[str, Any]:
        return inspection.describe(self.mapping.blob, rules=rules.from_info(self.source))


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


def _validate_mapping(config: Gpa6Config) -> None:
    blob = config.mapping.blob
    build = rules.from_info(config.source)
    report = inspection.inspect_mapping(blob, rules=build)
    decoded = report.decoded
    if report.activation:
        raise MappingRefused(decoded, report.activation, build)
    if decoded["version"] != build.edit_layout:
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


def validate_profile(config: Gpa6Config) -> None:
    """The library and full backups share profile and source validation."""
    validate_source(config.source)
    validate_domains(config)
    for ram, magic in ((4, b"LGHT"), (5, b"XMUL")):
        data = config.lighting if ram == 4 else config.mapping.blob
        if data[4:8] != magic:
            raise wire.ProtocolError(f"expected a bounded wrapped {magic.decode()} block")
    blocks.encode_lighting(blocks.lighting_config(config.lighting))
    _validate_mapping(config)
    wire.grip_restore(config.motors.blob)
    for side in SIDES:
        if config.motors.trigger(side)["mode"] not in (0, 2) or not config.motors.trigger_restorable(side):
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


def plan(before: Config | Snapshot, wanted: Config, *, save: bool = False) -> Plan:
    """Build reversible steps, refusing changes outside known writable fields.

    Any write, including a standalone Save, needs a restorable copy of all
    four active blocks. A1 cannot detect changes to lighting or motors.
    """
    if type(save) is not bool:
        raise ValueError("expected a boolean save flag")
    baseline = before if isinstance(before, Snapshot) else before.freeze()
    current = Config.thaw(before) if isinstance(before, Snapshot) else before
    validate(current)
    validate(wanted)
    for key in SOURCE_FIELDS - {"captured_at"}:
        if current.source[key] != wanted.source[key]:
            raise wire.ProtocolError(f"Vader backup {key} differs from the active controller or slot")

    return plan_blocks(baseline, wanted.freeze(), save=save,
                       triggers=Triggers.VIBRATION, allow_globals=True)


def check_compatible(current: Config, wanted: Config) -> None:
    """Offline preflight for a restore preview. The writer repeats this live."""
    plan(current, wanted)
