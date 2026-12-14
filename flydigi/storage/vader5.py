# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Full same-controller, same-slot recovery documents for GPA6 Vader 5."""
from __future__ import annotations

from pathlib import Path

from ..domain.gpa6_profile import Package, RestoreScope
from ..domain.vader5 import Config, validate, validate_source
from . import gpa6_packages, packages

SCHEMA = gpa6_packages.BACKUP_SCHEMA


def pack_config(config: Config) -> bytes:
    validate(config)
    return gpa6_packages.pack(RestoreScope.VADER_FULL, config.freeze(), name=f"Profile {config.cfg_id + 1}")


def from_document(document: gpa6_packages.Document) -> Config:
    """Validate the entire backup, including files imported into the library."""
    if document.scope is not RestoreScope.VADER_FULL:
        raise ValueError("Expected a Vader 5 Pro GPA6 backup")
    validate_source(document.source)
    config = Config(document.blocks, document.source)
    validate(config)
    return config


def unpack_config(data: bytes | str) -> Config:
    return from_document(gpa6_packages.decode(data))


def load_config(path: Path | str) -> Config:
    return unpack_config(packages.read(path))


def load_package(path: Path | str) -> Package:
    return packages.capture(path, RestoreScope.VADER_FULL, lambda raw: unpack_config(raw).freeze())


def export_config(path: Path | str, config: Config) -> None:
    packages.publish_bytes(path, pack_config(config))


def recovery_path() -> Path:
    return gpa6_packages.recovery_path("vader5")


def publish_recovery(path: Path | str, before: Config) -> Path:
    return gpa6_packages.publish_recovery(path, before, export=export_config, load=load_config)
