# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bounded profile documents and atomic publication to new paths."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Iterator

MAX_PACKAGE_SIZE = 64 * 1024
_ENTRY = re.compile(r"[0-9a-f]{32}")


def read(path: Path | str) -> bytes:
    """One bounded read, including one sentinel byte for overlength inputs."""
    with open(path, "rb") as stream:
        return stream.read(MAX_PACKAGE_SIZE + 1)


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate profile JSON key: {key}")
        result[key] = value
    return result


def decode(data: bytes | str, *, label: str = "profile package") -> Any:
    if len(data) > MAX_PACKAGE_SIZE:
        raise ValueError(f"{label} is too large")
    try:
        return json.loads(data, object_pairs_hook=unique_object)
    except (RecursionError, UnicodeError) as exc:
        raise ValueError(f"malformed {label}") from exc


def digest(doc: object) -> str:
    payload = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def publish(path: Path | str, data: object) -> None:
    """Publish a complete JSON document without replacing a file or symlink."""
    path = Path(path)
    content = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".flydigi-snapshot-", delete=False) as out:
            temporary = out.name
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            os.unlink(temporary)


class Library:
    """A directory of immutable UUID-named entries. Each family validates its own schema."""
    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory)

    def path(self, entry_id: str) -> Path:
        if not isinstance(entry_id, str) or not _ENTRY.fullmatch(entry_id):
            raise ValueError("library ID must be 32 lowercase hexadecimal characters")
        return self.directory / (entry_id + ".json")

    def entries(self) -> Iterator[tuple[str, Path]]:
        for path in sorted(self.directory.glob("*.json")):
            if _ENTRY.fullmatch(path.stem):
                yield path.stem, path

    def remove(self, entry_id: str) -> None:
        self.path(entry_id).unlink()
