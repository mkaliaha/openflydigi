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

from . import files

MAX_PACKAGE_SIZE = 64 * 1024
_ENTRY = re.compile(r"[0-9a-f]{32}")


def read(path: Path | str, *, maximum: int = MAX_PACKAGE_SIZE,
         label: str = "profile package") -> bytes:
    return files.read(path, maximum=maximum, label=label)


def decode(data: bytes | str, *, label: str = "profile package") -> Any:
    return files.decode(data, maximum=MAX_PACKAGE_SIZE, label=label)


def digest(doc: object) -> str:
    payload = json.dumps(doc, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(payload).hexdigest()


def encode(document: object, *, sort_keys: bool = False, ensure_ascii: bool = False) -> bytes:
    """Only publish portable files that the bounded reader can reopen."""
    return files.encode(document, maximum=MAX_PACKAGE_SIZE, label="profile package",
                        sort_keys=sort_keys, ensure_ascii=ensure_ascii)


def publish(path: Path | str, data: object) -> None:
    """Diagnostic snapshots can contain decoded detail beyond the package limit."""
    publish_bytes(path, (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode())


def publish_bytes(path: Path | str, content: bytes) -> None:
    """Publish a complete file without replacing a file or symlink."""
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".flydigi-snapshot-", delete=False) as out:
            temporary = out.name
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            os.unlink(temporary)
    # A recovery copy must be reachable by its final name before dispatch.
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def publish_recovery(path: Path, content: bytes, *, label: str) -> bytes:
    """Reopen the durable private copy before allowing any controller mutation."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    publish_bytes(path, content)
    observed = read(path, label=label)
    if observed != content:
        raise ValueError(f"{label} did not verify at {path}")
    return observed


class Library:
    """A directory of immutable UUID-named entries. Each family validates its own schema."""
    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory)

    def path(self, entry_id: str) -> Path:
        if not isinstance(entry_id, str) or not _ENTRY.fullmatch(entry_id):
            raise ValueError("library ID must be 32 lowercase hexadecimal characters")
        return self.directory / (entry_id + ".json")

    def contains_path(self, path: Path | str) -> bool:
        """Recognize only a direct entry path in this library, without following aliases."""
        source = Path(path).absolute()
        return bool(_ENTRY.fullmatch(source.stem) and self.path(source.stem).absolute() == source)

    def entries(self) -> Iterator[tuple[str, Path]]:
        for path in sorted(self.directory.glob("*.json")):
            if _ENTRY.fullmatch(path.stem):
                yield path.stem, path

    def remove(self, entry_id: str) -> None:
        self.path(entry_id).unlink()
