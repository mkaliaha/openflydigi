# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Full same-controller, same-slot recovery documents for native Vader 5."""
from __future__ import annotations

from pathlib import Path

from ..domain.native import Package, RestoreScope
from ..domain.vader5 import Config, validate, validate_source
from . import native, packages

SCHEMA = native.BACKUP_SCHEMA


def pack_config(config: Config) -> bytes:
    validate(config)
    return native.pack(RestoreScope.VADER_FULL, config.freeze(), name=f"Profile {config.cfg_id + 1}")


def from_document(document: native.Document) -> Config:
    """Validate the entire backup, including files imported into the library."""
    if document.scope is not RestoreScope.VADER_FULL:
        raise ValueError("Expected a Vader 5 Pro GPA6 backup")
    validate_source(document.source)
    config = Config(document.blocks, document.source)
    validate(config)
    return config


def unpack_config(data: bytes | str) -> Config:
    return from_document(native.decode(data))


def load_config(path: Path | str) -> Config:
    return unpack_config(packages.read(path))


def load_package(path: Path | str) -> Package:
    return packages.capture(path, RestoreScope.VADER_FULL, lambda raw: unpack_config(raw).freeze())


def export_config(path: Path | str, config: Config) -> None:
    packages.publish_bytes(path, pack_config(config))


def recovery_path() -> Path:
    return native.recovery_path("vader5")


def publish_recovery(path: Path | str, before: Config) -> Path:
    return native.publish_recovery(path, before, export=export_config, load=load_config)
