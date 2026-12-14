# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable GPA6 Vader profile documents and immutable local entries."""
from __future__ import annotations

from pathlib import Path

from ..domain.gpa6_profile import Package, RestoreScope
from ..domain.vader5 import Config
from ..domain.vader5_profile import Profile
from . import gpa6_packages, packages, vader5

SCHEMA = gpa6_packages.PROFILE_SCHEMA


def pack_config(profile: Profile) -> bytes:
    return gpa6_packages.pack(RestoreScope.VADER_PROFILE, profile.freeze(), name=profile.name)


def export_config(path: Path | str, profile: Profile) -> None:
    packages.publish_bytes(path, pack_config(profile))


def _portable(document: gpa6_packages.Document) -> Profile:
    if document.scope is RestoreScope.VADER_FULL:
        return Profile.from_config(vader5.from_document(document))
    if document.scope is not RestoreScope.VADER_PROFILE:
        raise ValueError("Expected a Vader 5 Pro GPA6 profile package.")
    return Profile(document.blocks, document.source, document.name)


def unpack_config(raw: bytes | str, *, allow_backup: bool = False) -> Profile:
    """Only explicit imports can extract a portable profile from a full backup."""
    document = gpa6_packages.decode(raw)
    if document.scope.full and not allow_backup:
        raise ValueError("Expected a Vader 5 Pro GPA6 profile package.")
    return _portable(document)


def load_config(path: Path | str, *, allow_backup: bool = False) -> Profile:
    return unpack_config(packages.read(path), allow_backup=allow_backup)


def load_package(path: Path | str, *, allow_backup: bool = False) -> Package:
    return packages.capture(path, RestoreScope.VADER_PROFILE,
                            lambda raw: unpack_config(raw, allow_backup=allow_backup).freeze())


class Library(gpa6_packages.Library[Profile]):
    def __init__(self, directory: Path | str | None = None) -> None:
        super().__init__(gpa6_packages.folder("vader5", "profiles") if directory is None else directory,
                         RestoreScope.VADER_PROFILE, project=_portable, pack_profile=pack_config)

    def add(self, config: Config | Profile, *, name: str | None = None) -> str:
        if isinstance(config, Profile):
            return self._add(config, name)
        return self._add(Profile.from_config(config, name), None)
