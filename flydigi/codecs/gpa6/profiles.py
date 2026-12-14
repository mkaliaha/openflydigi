# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Lossless GPA6 profile drafts and validation, independent of file encoding."""
import copy
from dataclasses import replace
import hashlib
import re

from ...domain.gpa6_profile import Snapshot
from . import blocks, inspection, motors, profile, rules, wire

DOMAINS = {"mapping": 5, "lighting": 4, "motors": 6}


def integer(value, low, high):
    return type(value) is int and low <= value <= high


class ProfileConfig:
    """Reusable profile value with mapping, lighting and motor bytes intact.

    cfg_id identifies the live capture/result, as in codecs.legacy.MappingConfig. Source
    metadata always describes the capture and is never used to select a slot.
    """

    def __init__(self, mapping_blob, lighting_blob, motor_blob, source, *, name="", cfg_id=None, observed_global=None):
        self.mapping = profile.MappingConfig(mapping_blob, cfg_id)
        blocks.lighting_config(lighting_blob)
        self.lighting = bytes(lighting_blob)
        self.motors = motors.MotorConfig(motor_blob)
        self.source = copy.deepcopy(source)
        self.name = name
        self.cfg_id = cfg_id
        # Controller-wide settings are evidence for a live operation. Only
        # the three portable domains below belong to a profile package.
        self.observed_global = None if observed_global is None else bytes(observed_global)

    def blocks(self):
        return {5: bytes(self.mapping.blob), 4: bytes(self.lighting), 6: bytes(self.motors.blob)}

    def copy(self):
        return ProfileConfig(self.mapping.blob, self.lighting, self.motors.blob,
                             self.source, name=self.name, cfg_id=self.cfg_id, observed_global=self.observed_global)

    def freeze(self) -> Snapshot:
        snapshot = Snapshot.capture(self)
        if self.observed_global is not None:
            return replace(snapshot, values=((1, self.observed_global), *snapshot.values))
        return snapshot

    @classmethod
    def thaw(cls, value: Snapshot):
        return cls(value.block(5), value.block(4), value.block(6),
                   value.source(), name=value.name, cfg_id=value.slot, observed_global=value.blocks().get(1))

    def describe(self):
        blocks = self.blocks()
        return {"name": self.name, "source": copy.deepcopy(self.source),
                "blocks": {name: {"length": len(blocks[ram]),
                                   "sha256": hashlib.sha256(blocks[ram]).hexdigest()}
                           for name, ram in DOMAINS.items()}}

    def issues_for(self, build: rules.BuildRules):
        """Evaluate the mapping with the destination engine's playback rules."""
        return inspection.playback_issues(self.mapping.blob, rules=build)

    def playback_issues(self):
        """Offline Apex library previews use the measured Pro engine."""
        return self.issues_for(rules.APEX_PRO_9086)

    def playback_warnings(self):
        return [issue.message for issue in self.playback_issues()]


def validate_source(source):
    if not isinstance(source, dict):
        raise ValueError("missing profile source metadata")
    if (not integer(source.get("device_type"), 0, 255) or source["device_type"] not in wire.SKUS
            or not integer(source.get("features_raw"), 0, 255)
            or ("mock" in source and type(source["mock"]) is not bool)
            or not isinstance(source.get("uid"), str)
            or re.fullmatch(r"[0-9a-f]{32}", source["uid"]) is None
            or not integer(source.get("slot"), 0, 3)
            or not isinstance(source.get("captured_at"), str)):
        raise ValueError("invalid profile source metadata")
    for key, size in (("format_versions", 3), ("firmware", 7)):
        values = source.get(key)
        if not isinstance(values, list) or len(values) != size or not all(integer(v, 0, 65535) for v in values):
            raise ValueError(f"invalid profile {key}")


def validate_name(name):
    if (not isinstance(name, str) or not name.strip() or len(name) > 120
            or any(ord(c) < 32 for c in name)):
        raise ValueError("profile name must be 1..120 characters without control characters")
    name.encode("utf-8")


def validate(config):
    validate_source(config.source)
    validate_name(config.name)
    data_by_ram = config.blocks()
    for ram, data in data_by_ram.items():
        if not 1 <= len(data) <= wire.MAX_RAM_SIZE:
            raise ValueError("invalid profile block size")
    profile.MappingConfig(data_by_ram[5])
    blocks.lighting_config(data_by_ram[4])
    motors.MotorConfig(data_by_ram[6])
    blocks.mapping_header(data_by_ram[5], protocol_version=config.source["format_versions"][1])
