# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable named Apex profiles. Diagnostics and global settings are separate."""
from __future__ import annotations

import copy
import hashlib
import os
from pathlib import Path
from typing import Any
import uuid

from ..codecs.gpa6.profiles import DOMAINS, ProfileConfig, integer, validate, validate_source
from ..codecs.gpa6.wire import MAX_RAM_SIZE
from ..domain.native import Package, RestoreScope
from . import packages
from .packages import MAX_PACKAGE_SIZE

SCHEMA = "openflydigi.apex6.profile.v1"


def _document(config: ProfileConfig) -> dict[str, Any]:
    validate(config)
    blocks = config.blocks()
    return {"schema": SCHEMA, "name": config.name, "source": copy.deepcopy(config.source),
            "blocks": {name: {"length": len(blocks[ram]),
                              "sha256": hashlib.sha256(blocks[ram]).hexdigest(),
                              "data_hex": blocks[ram].hex()} for name, ram in DOMAINS.items()}}


def pack_config(config: ProfileConfig) -> bytes:
    """Pack a complete profile into one portable, versioned bytes value."""
    return packages.encode(_document(config), sort_keys=True)


def unpack_config(data: bytes | str, cfg_id: int | None = None) -> ProfileConfig:
    """Validate the whole package before it can reach any write operation."""
    try:
        doc = packages.decode(data)
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            raise ValueError("not an OpenFlydigi Apex 6 profile package (snapshots and legacy backups are not restorable here)")
        if set(doc) != {"schema", "name", "source", "blocks"} or set(doc["blocks"]) != set(DOMAINS):
            raise ValueError("unexpected or missing profile package fields")
        validate_source(doc["source"])
        blocks = {}
        for name, ram in DOMAINS.items():
            block = doc["blocks"][name]
            if not isinstance(block, dict) or set(block) != {"length", "sha256", "data_hex"}:
                raise ValueError("invalid profile block fields")
            if (not integer(block["length"], 1, MAX_RAM_SIZE)
                    or not isinstance(block["data_hex"], str)
                    or len(block["data_hex"]) != block["length"] * 2):
                raise ValueError("profile block length mismatch")
            raw = bytes.fromhex(block["data_hex"])
            if len(raw) != block["length"] or hashlib.sha256(raw).hexdigest() != block["sha256"]:
                raise ValueError("profile block checksum mismatch")
            blocks[ram] = raw
        result = ProfileConfig(blocks[5], blocks[4], blocks[6], doc["source"], name=doc["name"], cfg_id=cfg_id)
        validate(result)
        return result
    except (KeyError, TypeError, UnicodeError, RecursionError) as exc:
        raise ValueError("malformed Apex 6 profile package") from exc


def load_config(path: Path | str) -> ProfileConfig:
    return unpack_config(packages.read(path))


def load_package(path: Path | str) -> Package:
    return packages.capture(path, RestoreScope.APEX_PROFILE, lambda raw: unpack_config(raw).freeze())


def export_config(path: Path | str, config: ProfileConfig) -> None:
    """Reuse atomic, no-overwrite snapshot publication for portable packages."""
    packages.publish_bytes(path, pack_config(config))


def publish_recovery(before: ProfileConfig) -> Path:
    """Keep automatic editor copies separate from the user's named library."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    folder = data / "openflydigi/apex6/recovery"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / (uuid.uuid4().hex + ".json")
    export_config(path, before)
    recovered = load_config(path)
    if recovered.source != before.source or recovered.blocks() != before.blocks():
        raise ValueError(f"Apex recovery backup did not verify at {path}")
    return path


class Library(packages.Library):
    """Named immutable entries, each a self-contained portable profile file."""

    def __init__(self, directory: Path | str | None = None) -> None:
        if directory is None:
            data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
            directory = data / "openflydigi/apex6/profiles"
        super().__init__(directory)

    def get(self, entry_id: str) -> ProfileConfig:
        return load_config(self.path(entry_id))

    def add(self, config: ProfileConfig, *, name: str | None = None) -> str:
        config = config.copy()
        if name is not None:
            config.name = name
        content = pack_config(config)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry_id = uuid.uuid4().hex
        packages.publish_bytes(self.path(entry_id), content)
        return entry_id

    def publish_recovery(self, current: ProfileConfig, *, operation: str = "restore") -> str:
        """The verified recovery entry stays portable and excludes global settings."""
        if operation not in ("restore", "switch"):
            raise ValueError("Unknown Apex recovery operation")
        entry = self.add(current, name=f"Before {operation} — profile {current.cfg_id + 1}")
        recovered = self.get(entry)
        if recovered.source != current.source or recovered.blocks() != current.blocks():
            raise ValueError(f"Apex recovery backup did not verify at {self.path(entry)}")
        return entry

    def list(self, *, include_playback: bool = False, include_packages: bool = False) -> list[dict[str, Any]]:
        result = []
        for entry_id, path in self.entries():
            try:
                package = load_package(path)
                config = ProfileConfig.thaw(package.contents)
                entry = {"id": entry_id, **config.describe()}
                if include_packages:
                    entry["package"] = package
                if include_playback:
                    entry["playback_warnings"] = config.playback_warnings()
                result.append(entry)
            except (OSError, ValueError) as exc:
                result.append({"id": entry_id, "error": str(exc)})
        return result

    def import_file(self, path: Path | str, *, name: str | None = None) -> str:
        return self.add(load_config(path), name=name)

    def export(self, entry_id: str, path: Path | str) -> None:
        export_config(path, self.get(entry_id))
