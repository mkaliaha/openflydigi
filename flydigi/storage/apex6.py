# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable Apex profiles and explicit same-controller, same-slot recovery."""
from __future__ import annotations

from pathlib import Path
import uuid

from ..codecs.gpa6.blocks import global_config
from ..codecs.gpa6.profiles import DOMAINS, ProfileConfig, validate, validate_source
from ..domain.gpa6_profile import Package, RestoreScope
from . import gpa6_packages, packages
from .packages import MAX_PACKAGE_SIZE

SCHEMA = gpa6_packages.PROFILE_SCHEMA


def pack_config(config: ProfileConfig) -> bytes:
    """A portable profile always omits global settings, even from a full read."""
    validate(config)
    return gpa6_packages.pack(RestoreScope.APEX_PROFILE, config.freeze(), name=config.name)


def _validate_backup(config: ProfileConfig) -> None:
    validate(config)
    data = config.observed_global
    if (type(config.cfg_id) is not int or config.cfg_id != config.source["slot"]
            or data is None or data[:2] != bytes([1, config.cfg_id])):
        raise ValueError("A full Apex backup requires global settings from the original slot")
    global_config(data, config.source["format_versions"][0])


def pack_backup(config: ProfileConfig) -> bytes:
    _validate_backup(config)
    return gpa6_packages.pack(RestoreScope.APEX_FULL, config.freeze(), name=config.name)


def _config(document: gpa6_packages.Document, *, full: bool, cfg_id: int | None = None) -> ProfileConfig:
    expected = RestoreScope.APEX_FULL if full else RestoreScope.APEX_PROFILE
    if document.scope is not expected:
        raise ValueError("Expected an Apex controller backup" if full else "Expected an Apex profile package")
    validate_source(document.source)
    values = document.blocks
    result = ProfileConfig(values[5], values[4], values[6], document.source, name=document.name,
                           cfg_id=document.source["slot"] if full else cfg_id,
                           observed_global=values.get(1))
    if full:
        _validate_backup(result)
    else:
        validate(result)
    return result


def _portable(document: gpa6_packages.Document, cfg_id: int | None = None) -> ProfileConfig:
    """Validate all four blocks before extracting the portable part of a backup."""
    if document.scope.full:
        result = _config(document, full=True)
        result.observed_global = None
        result.cfg_id = result.mapping.cfg_id = cfg_id
        return result
    return _config(document, full=False, cfg_id=cfg_id)


def unpack_config(data: bytes | str, cfg_id: int | None = None, *, allow_backup: bool = False) -> ProfileConfig:
    document = gpa6_packages.decode(data)
    if allow_backup:
        return _portable(document, cfg_id)
    return _config(document, full=False, cfg_id=cfg_id)


def load_config(path: Path | str, *, allow_backup: bool = False) -> ProfileConfig:
    return unpack_config(packages.read(path), allow_backup=allow_backup)


def load_package(path: Path | str, *, allow_backup: bool = False) -> Package:
    return packages.capture(path, RestoreScope.APEX_PROFILE,
                            lambda raw: unpack_config(raw, allow_backup=allow_backup).freeze())


def unpack_backup(data: bytes | str) -> ProfileConfig:
    return _config(gpa6_packages.decode(data), full=True)


def load_backup(path: Path | str) -> ProfileConfig:
    return unpack_backup(packages.read(path))


def load_recovery(path: Path | str) -> Package:
    return packages.capture(path, RestoreScope.APEX_FULL, lambda raw: unpack_backup(raw).freeze())


def export_config(path: Path | str, config: ProfileConfig) -> None:
    packages.publish_bytes(path, pack_config(config))


def export_backup(path: Path | str, config: ProfileConfig) -> None:
    packages.publish_bytes(path, pack_backup(config))


def recovery_path() -> Path:
    return gpa6_packages.recovery_path("apex6")


def publish_recovery(before: ProfileConfig, *, path: Path | str | None = None) -> Path:
    """Keep automatic editor copies separate from the user's named library."""
    destination = recovery_path() if path is None else path
    return gpa6_packages.publish_recovery(destination, before, export=export_backup, load=load_backup)


class Library(gpa6_packages.Library[ProfileConfig]):
    def __init__(self, directory: Path | str | None = None) -> None:
        super().__init__(gpa6_packages.folder("apex6", "profiles") if directory is None else directory,
                         RestoreScope.APEX_PROFILE, project=_portable, pack_profile=pack_config)

    def add(self, config: ProfileConfig, *, name: str | None = None) -> str:
        return self._add(config, name)

    def publish_recovery(self, current: ProfileConfig, *, operation: str = "restore") -> str:
        """Store a full recovery file. Library previews and exports stay profile-only."""
        if operation not in ("restore", "switch"):
            raise ValueError("Unknown Apex recovery operation")
        entry = uuid.uuid4().hex
        before = current.copy()
        before.name = f"Before {operation} — profile {current.cfg_id + 1}"
        publish_recovery(before, path=self.path(entry))
        return entry
