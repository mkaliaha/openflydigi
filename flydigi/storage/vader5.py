# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Full same-controller, same-slot recovery documents for GPA6 Vader 5."""
from __future__ import annotations

from pathlib import Path

from ..domain.gpa6_profile import RestoreScope
from ..domain.vader5 import Config, validate, validate_source
from . import gpa6_packages

SCHEMA = gpa6_packages.BACKUP_SCHEMA


def _config(document: gpa6_packages.Document) -> Config:
    validate_source(document.source)
    return Config(document.blocks, document.source)


BACKUP = gpa6_packages.Format(RestoreScope.VADER_FULL, Config, "a Vader 5 Pro GPA6 backup",
                              _config, lambda config: f"Profile {config.cfg_id + 1}", validate=validate)

pack_config = BACKUP.pack
from_document = BACKUP.from_document
unpack_config = BACKUP.unpack
load_config = BACKUP.load
load_package = BACKUP.load_package
export_config = BACKUP.export


def recovery_path() -> Path:
    return gpa6_packages.recovery_path("vader5")


def publish_recovery(path: Path | str, before: Config) -> Path:
    return gpa6_packages.publish_recovery(path, before, export=export_config, load=load_config)
