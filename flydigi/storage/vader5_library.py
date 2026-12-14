# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable GPA6 Vader profile documents and immutable local entries."""
from __future__ import annotations

from pathlib import Path

from ..domain.gpa6_profile import RestoreScope
from ..domain.vader5 import Config
from ..domain.vader5_profile import Profile
from . import gpa6_packages, vader5

SCHEMA = gpa6_packages.PROFILE_SCHEMA


PROFILE = gpa6_packages.Portable(
    RestoreScope.VADER_PROFILE, Profile, "a Vader 5 Pro GPA6 profile package",
    lambda document: Profile(document.blocks, document.source, document.name),
    lambda config: config.name, validate=None, backup=vader5.BACKUP)

load_config = PROFILE.load
load_package = PROFILE.load_package


def pack_config(profile: Profile) -> bytes:
    return PROFILE.pack(profile)


def export_config(path: Path | str, profile: Profile) -> None:
    PROFILE.export(path, profile)


def unpack_config(raw: bytes | str, *, allow_backup: bool = False) -> Profile:
    return PROFILE.unpack(raw, allow_backup=allow_backup)


class Library(gpa6_packages.Library[Profile, Config]):
    profile = PROFILE

    def __init__(self, directory: Path | str | None = None) -> None:
        super().__init__(directory, publish=lambda current, path: vader5.publish_recovery(
            vader5.recovery_path() if path is None else path, current))
