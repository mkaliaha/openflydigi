# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable Vader profile and lossless projection onto a reviewed active slot."""
from __future__ import annotations

from typing import Any

from ..codecs.gpa6 import rules
from ..codecs.gpa6.issues import Issue
from ..codecs.gpa6.motors import MotorConfig, SIDES
from ..codecs.gpa6.profiles import ProfileConfig, validate_name
from .gpa6_profile import Snapshot
from .vader5 import Config, check_compatible, validate, validate_profile, validate_source


class Profile(ProfileConfig):
    """XMUL, lighting and motor blocks with their original identity."""

    _captured_mapping: bytes

    def __init__(self, blocks: dict[int, bytes], source: dict[str, Any], name: str) -> None:
        validate_source(source)
        super().__init__(blocks[5], blocks[4], blocks[6], source, name=name, cfg_id=source["slot"])
        self._captured_mapping = bytes(self.mapping.blob)
        self.validate()

    @classmethod
    def from_active(cls, ram: dict[int, bytes], source: dict[str, Any]) -> Profile:
        raise ValueError("A portable profile cannot represent live settings. Project a checked configuration instead.")

    @classmethod
    def from_config(cls, config: Config, name: str | None = None) -> Profile:
        validate(config)
        if name is None:
            name = f"Profile {config.cfg_id + 1}"
        return cls(config.blocks(), config.source, name)

    def validate(self) -> None:
        validate_name(self.name)
        validate_profile(self)

    def freeze(self) -> Snapshot:
        self.validate()
        # This value represents a portable package even when the source
        # retained evidence for a separate, live controller review.
        return Snapshot.capture(self, captured_mapping=self._captured_mapping)

    @classmethod
    def thaw(cls, value: Snapshot) -> Profile:
        result = cls(value.blocks(), value.source(), name=value.name)
        if (value.captured_mapping is None or value.slot != result.cfg_id
                or value.uid != result.source["uid"]):
            raise ValueError("Vader profile snapshot identity mismatch")
        result._captured_mapping = value.captured_mapping
        result.validate()
        return result

    def playback_issues(self) -> tuple[Issue, ...]:
        return self.issues_for(rules.from_info(self.source))

    def for_destination(self, current: Config) -> Config:
        self.validate()
        validate(current)
        for key in ("device_type", "features_raw", "firmware", "format_versions", "mock"):
            if self.source[key] != current.source[key]:
                raise ValueError(f"Vader profile {key} differs from the selected controller")
        # Never copy global settings, the slot prefix, grip records or opaque
        # motor bytes. Only the two trigger records have a verified write path.
        motors = MotorConfig(current.motors.blob)
        for side in SIDES:
            record = self.motors.trigger(side)
            motors.set_trigger(side, record["mode"], record["params"])
        blocks: dict[int, bytes | bytearray] = {
            1: current.global_data, 4: self.lighting, 5: self.mapping.blob, 6: motors.blob,
        }
        candidate = Config(blocks, current.source)
        check_compatible(current, candidate)
        return candidate
