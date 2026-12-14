# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable native Vader profile documents and immutable local entries."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any
import uuid

from ..codecs.gpa6.blocks import RAM_BLOCKS
from ..domain.native import Package, RestoreScope
from ..domain.vader5 import Config
from ..domain.vader5_profile import Profile
from . import packages, vader5

SCHEMA = "openflydigi.vader5.profile.v1"
DOMAINS = {ram: RAM_BLOCKS[ram] for ram in (5, 4, 6)}


def export_config(path: Path | str, profile: Profile) -> None:
    profile.validate()
    blocks = {DOMAINS[ram]: raw.hex() for ram, raw in profile.blocks().items()}
    doc = {"schema": SCHEMA, "source": profile.source, "name": profile.name, "blocks": blocks}
    doc["sha256"] = packages.digest(doc)
    packages.publish_bytes(path, packages.encode(doc))


def unpack_config(raw: bytes | str, *, allow_backup: bool = False) -> Profile:
    """Only explicit imports can extract a portable profile from a full backup."""
    doc = packages.decode(raw, label="Vader profile")
    if allow_backup and isinstance(doc, dict) and doc.get("schema") == vader5.SCHEMA:
        return Profile.from_config(vader5.from_document(doc))
    if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA or
            set(doc) != {"schema", "source", "name", "blocks", "sha256"}):
        raise ValueError("Expected a Vader 5 Pro GPA6 profile package.")
    try:
        if doc.pop("sha256") != packages.digest(doc):
            raise ValueError("Vader profile checksum mismatch")
        blocks = vader5.decode_blocks(doc["blocks"], DOMAINS)
        return Profile(blocks, doc["source"], doc["name"])
    except (TypeError, KeyError, RecursionError, UnicodeError) as exc:
        raise ValueError("Malformed Vader profile package.") from exc


def load_config(path: Path | str, *, allow_backup: bool = False) -> Profile:
    return unpack_config(packages.read(path), allow_backup=allow_backup)


def load_package(path: Path | str, *, allow_backup: bool = False) -> Package:
    return packages.capture(path, RestoreScope.VADER_PROFILE,
                            lambda raw: unpack_config(raw, allow_backup=allow_backup).freeze())


class Library(packages.Library):
    def __init__(self, directory: Path | str | None = None) -> None:
        if directory is None:
            root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
            directory = root / "openflydigi/vader5/profiles"
        super().__init__(directory)

    def add(self, config: Config | Profile, *, name: str | None = None) -> str:
        if isinstance(config, Profile):
            profile = config.copy()
            if name is not None:
                profile.name = name
            profile.validate()
        else:
            profile = Profile.from_config(config, name)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = uuid.uuid4().hex
        export_config(self.path(entry), profile)
        return entry

    def get(self, entry_id: str) -> Profile:
        return load_config(self.path(entry_id))

    def list(self, *, include_playback: bool = False) -> list[dict[str, Any]]:
        result = []
        for entry_id, path in self.entries():
            try:
                profile = load_config(path)
                entry = {"id": entry_id, **profile.describe()}
                if include_playback:
                    entry["playback_warnings"] = profile.playback_warnings()
                result.append(entry)
            except (OSError, ValueError) as exc:
                result.append({"id": entry_id, "error": str(exc)})
        return result

    def import_file(self, path: Path | str, *, name: str | None = None) -> str:
        return self.add(load_config(path, allow_backup=True), name=name)

    def export(self, entry_id: str, path: Path | str) -> None:
        export_config(path, self.get(entry_id))
