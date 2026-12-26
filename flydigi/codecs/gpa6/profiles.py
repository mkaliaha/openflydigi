# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Lossless GPA6 profile drafts and validation, independent of file encoding."""
from __future__ import annotations

from abc import ABC, abstractmethod
import copy
import hashlib
from typing import Any, TypeVar, Union

from ...domain.gpa6_profile import Snapshot, validate_source_fields
from ...domain.models import family_for
from ...domain.settings import validate_global
from . import blocks, inspection, migration, motors, profile, rules, wire
from .feedback import HapticConfig
from .issues import Issue

Draft = TypeVar("Draft", bound="Gpa6Config")
Blob = Union[bytes, bytearray]

DOMAINS = {"mapping": 5, "lighting": 4, "motors": 6}


def integer(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


class Gpa6Config(ABC):
    """One working copy of the active GPA6 domains, independent of file scope.

    Keep the working slot separate from source metadata. A retained factory
    mapping is evidence of what was originally read, never of the latest edit.
    """

    _captured_mapping: bytes | None = None

    def __init__(self, mapping_blob: Blob, lighting_blob: Blob, motor_blob: Blob, source: dict[str, Any],
                 *, cfg_id: int | None, global_data: Blob | None) -> None:
        self.mapping = profile.MappingConfig(mapping_blob, cfg_id)
        self.lighting = bytes(lighting_blob)
        self.motors = motors.MotorConfig(motor_blob)
        self.source = copy.deepcopy(source)
        self.cfg_id = cfg_id
        self._global = None if global_data is None else bytearray(global_data)

    @classmethod
    @abstractmethod
    def thaw(cls: type[Draft], value: Snapshot) -> Draft:
        """Restore a private working copy of a review without authorizing edits."""

    @classmethod
    @abstractmethod
    def from_active(cls: type[Draft], ram: dict[int, bytes], source: dict[str, Any]) -> Draft:
        """Construct a validated draft from a complete device read."""

    @abstractmethod
    def validate(self) -> None:
        """Validate this draft under its original loader and package constraints."""

    def active_slot(self) -> int:
        if type(self.cfg_id) is not int or self.cfg_id not in range(4):
            raise ValueError("A live GPA6 profile must have a slot in 0..3")
        return self.cfg_id

    def profile_blocks(self) -> dict[int, bytes]:
        return {5: bytes(self.mapping.blob), 4: bytes(self.lighting), 6: bytes(self.motors.blob)}

    def blocks(self) -> dict[int, bytes]:
        return {1: bytes(self.require_global()), **self.profile_blocks()}

    def require_global(self) -> bytearray:
        if self._global is None:
            raise ValueError("Editing requires a live capture with global settings")
        return self._global

    def settings(self) -> dict[str, Any]:
        return blocks.global_config(self.require_global(), self.source["format_versions"][0])

    def feedback(self) -> HapticConfig:
        """Decode actuator capabilities independently of the stored trigger mode."""
        features = self.source["features_raw"]
        build = rules.from_info(self.source)
        return HapticConfig(self.mapping.blob, self.motors.blob, cfg_id=self.cfg_id,
                            haptic_grip=bool(features & (1 << wire.FEATURES.index("haptic_grip"))),
                            triggers=build.triggers(features))

    def vibration(self, target: str) -> dict[str, Any]:
        return self.feedback().vibration(target)

    def set_vibration(self, target: str, *, enabled: bool | None = None, level: int | None = None) -> None:
        view = self.feedback()
        edit_layout = rules.from_info(self.source).edit_layout
        if edit_layout and (level is not None or target == "grips" and enabled is not None):
            # The rotary build requires new XMUL edits in 1.10. A trigger
            # toggle alone changes the motor record and leaves XMUL intact.
            if blocks.mapping_header(view.mapping.blob)["version"] != edit_layout:
                view.mapping.blob[:] = migration.upgrade_to_110(view.mapping.blob)
        view.set_vibration(target, enabled=enabled, level=level)
        self.mapping.blob[:] = view.mapping.blob
        self.motors.blob[:] = view.motors.blob

    def set_setting(self, name: str, value: bool | int) -> None:
        validate_global(name, value)
        _, region = blocks.global_field(name)
        self.require_global()[region] = int(value).to_bytes(region.stop - region.start, "little")

    def copy(self: Draft) -> Draft:
        return copy.deepcopy(self)

    def freeze(self) -> Snapshot:
        # Portable serialization can omit globals. A live review never does.
        return Snapshot.capture(self, captured_mapping=self._captured_mapping, global_data=self._global)

    def matches_snapshot(self, other: Gpa6Config) -> bool:
        return self.freeze().same_baseline(other.freeze())

    def upgrade_mapping(self) -> None:
        if blocks.mapping_header(self.mapping.blob)["version"] != "1.10":
            self.mapping.blob[:] = migration.upgrade_to_110(self.mapping.blob)

    def issues_for(self, build: rules.BuildRules) -> tuple[Issue, ...]:
        """Evaluate the mapping with the destination engine's playback rules."""
        return inspection.playback_issues(self.mapping.blob, rules=build)

    def playback_issues(self) -> tuple[Issue, ...]:
        return self.issues_for(rules.from_info(self.source))

    def playback_warnings(self) -> list[str]:
        return [issue.message for issue in self.playback_issues()]


class ProfileConfig(Gpa6Config):
    """A portable three-domain profile, optionally backed by a live review."""

    def __init__(self, mapping_blob: Blob, lighting_blob: Blob, motor_blob: Blob, source: dict[str, Any],
                 *, name: str = "", cfg_id: int | None = None, observed_global: Blob | None = None) -> None:
        super().__init__(mapping_blob, lighting_blob, motor_blob, source, cfg_id=cfg_id, global_data=observed_global)
        blocks.lighting_config(lighting_blob)
        self.name = name

    @property
    def observed_global(self) -> bytes | None:
        return None if self._global is None else bytes(self._global)

    @observed_global.setter
    def observed_global(self, data: Blob | None) -> None:
        self._global = None if data is None else bytearray(data)

    def blocks(self) -> dict[int, bytes]:
        return self.profile_blocks()

    @classmethod
    def thaw(cls, value: Snapshot) -> ProfileConfig:
        return cls(value.block(5), value.block(4), value.block(6),
                   value.source(), name=value.name, cfg_id=value.slot, observed_global=value.global_data)

    @classmethod
    def from_active(cls, ram: dict[int, bytes], source: dict[str, Any]) -> ProfileConfig:
        slot = source["slot"]
        result = cls(ram[5], ram[4], ram[6], source, observed_global=ram[1],
                     name=f"Profile {slot + 1}", cfg_id=slot)
        result.validate()
        return result

    def validate(self) -> None:
        validate(self)

    def describe(self) -> dict[str, Any]:
        blocks = self.blocks()
        return {"name": self.name, "source": copy.deepcopy(self.source),
                "blocks": {name: {"length": len(blocks[ram]),
                                   "sha256": hashlib.sha256(blocks[ram]).hexdigest()}
                           for name, ram in DOMAINS.items()}}

    def playback_issues(self) -> tuple[Issue, ...]:
        """Offline Apex library previews use the measured Pro engine."""
        return self.issues_for(rules.APEX_9086)


def validate_source(source: dict[str, Any]) -> None:
    validate_source_fields(source)
    if family_for(source) != "k6":
        raise ValueError("invalid profile source metadata")


def validate_name(name: str) -> None:
    if (not isinstance(name, str) or not name.strip() or len(name) > 120
            or any(ord(c) < 32 for c in name)):
        raise ValueError("profile name must be 1..120 characters without control characters")
    name.encode("utf-8")


def validate_domains(config: Gpa6Config) -> None:
    """Reparse the current bytes. The draft can change after construction."""
    values = config.profile_blocks()
    if any(not 1 <= len(data) <= wire.MAX_RAM_SIZE for data in values.values()):
        raise ValueError("invalid profile block size")
    profile.MappingConfig(values[5])
    blocks.mapping_header(values[5], protocol_version=config.source["format_versions"][1],
                          build=rules.from_info(config.source))
    blocks.lighting_config(values[4])
    motors.MotorConfig(values[6])


def validate(config: ProfileConfig) -> None:
    validate_source(config.source)
    validate_name(config.name)
    validate_domains(config)
