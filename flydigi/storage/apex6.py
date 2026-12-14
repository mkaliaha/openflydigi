# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable Apex profiles and explicit same-controller, same-slot recovery."""
from __future__ import annotations

from pathlib import Path
import uuid

from ..codecs.gpa6.blocks import global_config
from ..codecs.gpa6.profiles import DOMAINS, Gpa6Config, ProfileConfig, validate, validate_source
from ..domain.gpa6_profile import RestoreScope
from . import gpa6_packages
from .packages import MAX_PACKAGE_SIZE

SCHEMA = gpa6_packages.PROFILE_SCHEMA


def _validate_backup(config: ProfileConfig) -> None:
    validate(config)
    data = config.observed_global
    if (type(config.cfg_id) is not int or config.cfg_id != config.source["slot"]
            or data is None or data[:2] != bytes([1, config.cfg_id])):
        raise ValueError("A full Apex backup requires global settings from the original slot")
    global_config(data, config.source["format_versions"][0])


def _config(document: gpa6_packages.Document) -> ProfileConfig:
    validate_source(document.source)
    values = document.blocks
    return ProfileConfig(values[5], values[4], values[6], document.source, name=document.name,
                         cfg_id=document.source["slot"] if document.scope.full else None,
                         observed_global=values.get(1))


def _extract(document: gpa6_packages.Document) -> ProfileConfig:
    result = BACKUP.from_document(document)
    result.observed_global = None
    result.cfg_id = result.mapping.cfg_id = None
    return result


BACKUP = gpa6_packages.Format(RestoreScope.APEX_FULL, ProfileConfig, "an Apex controller backup",
                              _config, lambda config: config.name, validate=_validate_backup)
PROFILE = gpa6_packages.Format(RestoreScope.APEX_PROFILE, ProfileConfig, "an Apex profile package",
                               _config, lambda config: config.name, validate=validate, extract=_extract)

pack_config = PROFILE.pack
load_config = PROFILE.load
load_package = PROFILE.load_package
export_config = PROFILE.export
pack_backup = BACKUP.pack
unpack_backup = BACKUP.unpack
load_backup = BACKUP.load
load_recovery = BACKUP.load_package
export_backup = BACKUP.export


def unpack_config(data: bytes | str, cfg_id: int | None = None, *, allow_backup: bool = False) -> ProfileConfig:
    """The working slot can differ from the original capture recorded by the file."""
    result = PROFILE.unpack(data, allow_backup=allow_backup)
    result.cfg_id = result.mapping.cfg_id = cfg_id
    return result


def recovery_path() -> Path:
    return gpa6_packages.recovery_path("apex6")


def publish_recovery(before: ProfileConfig, *, path: Path | str | None = None) -> Path:
    """Keep automatic editor copies separate from the user's named library."""
    destination = recovery_path() if path is None else path
    return gpa6_packages.publish_recovery(destination, before, export=export_backup, load=load_backup)


class Library(gpa6_packages.Library[ProfileConfig, ProfileConfig]):
    profile = PROFILE
    backup = BACKUP

    def __init__(self, directory: Path | str | None = None) -> None:
        super().__init__(directory, family="apex6", thaw=ProfileConfig.thaw, portable=lambda config: config)

    def recover(self, before: Gpa6Config, operation: str, destination: Path | str | None) -> tuple[Path, str | None]:
        current = self.backup.require(before)
        if destination is None and operation in ("switch", "restore"):
            entry = self.publish_recovery(current, operation=operation)
            return self.path(entry), entry
        return publish_recovery(current, path=destination), None

    def publish_recovery(self, current: ProfileConfig, *, operation: str = "restore") -> str:
        """Store a full recovery file. Library previews and exports stay profile-only."""
        if operation not in ("restore", "switch"):
            raise ValueError("Unknown Apex recovery operation")
        entry = uuid.uuid4().hex
        before = current.copy()
        before.name = f"Before {operation} — profile {current.active_slot() + 1}"
        publish_recovery(before, path=self.path(entry))
        return entry
