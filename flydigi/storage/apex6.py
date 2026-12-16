# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable Apex profiles and explicit same-controller, same-slot recovery."""
from __future__ import annotations

from pathlib import Path
import uuid

from ..codecs.gpa6.profiles import DOMAINS, Gpa6Config, ProfileConfig, validate_source
from ..domain.gpa6_profile import RestoreScope
from . import gpa6_packages
from .packages import MAX_PACKAGE_SIZE

SCHEMA = gpa6_packages.PROFILE_SCHEMA


def _config(document: gpa6_packages.Document) -> ProfileConfig:
    validate_source(document.source)
    values = document.blocks
    return ProfileConfig(values[5], values[4], values[6], document.source, name=document.name,
                         cfg_id=document.source["slot"] if document.scope.full else None,
                         observed_global=values.get(1))


BACKUP = gpa6_packages.Backup(
    RestoreScope.APEX_FULL, ProfileConfig, "an Apex controller backup", _config,
    lambda config: config.name, family="apex6")
PROFILE = gpa6_packages.Portable(
    RestoreScope.APEX_PROFILE, ProfileConfig, "an Apex profile package", _config,
    lambda config: config.name, backup=BACKUP)

pack_config = PROFILE.pack
load_config = PROFILE.load
load_package = PROFILE.load_package
export_config = PROFILE.export
pack_backup = BACKUP.pack
unpack_backup = BACKUP.unpack
load_backup = BACKUP.load
load_recovery = BACKUP.load_package
export_backup = BACKUP.export
recovery_path = BACKUP.recovery_path


def unpack_config(data: bytes | str, cfg_id: int | None = None, *, allow_backup: bool = False) -> ProfileConfig:
    """The working slot can differ from the original capture recorded by the file."""
    result = PROFILE.unpack(data, allow_backup=allow_backup)
    result.cfg_id = result.mapping.cfg_id = cfg_id
    return result


def publish_recovery(before: ProfileConfig, *, path: Path | str | None = None) -> Path:
    """Keep automatic editor copies separate from the user's named library."""
    return BACKUP.publish_recovery(path, before)


class Library(gpa6_packages.Library[ProfileConfig, ProfileConfig]):
    profile = PROFILE

    def recover(self, before: Gpa6Config, operation: str, destination: Path | str | None) -> tuple[Path, str | None]:
        if destination is None and operation in ("switch", "restore"):
            entry = self.publish_recovery(self.backup.require(before), operation=operation)
            return self.path(entry), entry
        return super().recover(before, operation, destination)

    def publish_recovery(self, current: ProfileConfig, *, operation: str = "restore") -> str:
        """Store a full recovery file. Library previews and exports stay profile-only."""
        if operation not in ("restore", "switch"):
            raise ValueError("Unknown Apex recovery operation")
        entry = uuid.uuid4().hex
        before = current.copy()
        before.name = f"Before {operation} — profile {current.active_slot() + 1}"
        publish_recovery(before, path=self.path(entry))
        return entry
