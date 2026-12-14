# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Full same-controller, same-slot recovery documents for GPA6 Vader 5."""
from __future__ import annotations

from ..domain.gpa6_profile import RestoreScope
from ..domain.vader5 import Config, validate, validate_source
from . import gpa6_packages

SCHEMA = gpa6_packages.BACKUP_SCHEMA


def _config(document: gpa6_packages.Document) -> Config:
    validate_source(document.source)
    return Config(document.blocks, document.source)


BACKUP = gpa6_packages.Backup(
    RestoreScope.VADER_FULL, Config, "a Vader 5 Pro GPA6 backup", _config,
    lambda config: f"Profile {config.cfg_id + 1}", validate=validate, family="vader5", thaw=Config.thaw)

pack_config = BACKUP.pack
from_document = BACKUP.from_document
unpack_config = BACKUP.unpack
load_config = BACKUP.load
load_package = BACKUP.load_package
export_config = BACKUP.export
recovery_path = BACKUP.recovery_path
publish_recovery = BACKUP.publish_recovery
