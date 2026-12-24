# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bounded reads, atomic file replacement and portable JSON."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import stat
import tempfile
from typing import Any, Iterator


def nonblocking(name: str, flags: int) -> int:
    """Open before inspecting the file type, without waiting on a pipe."""
    return os.open(name, flags | os.O_NONBLOCK, 0o600)


@contextmanager
def editing(path: Path, *, label: str) -> Iterator[None]:
    """Lock a stable inode across read and replacement, including initial creation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a", opener=nonblocking) as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise OSError(f"{label} lock must be a regular file")
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def write_atomic(path: Path | str, data: bytes) -> None:
    """Publish a complete file in one rename, leaving the old one intact on failure."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
    try:
        with temp:
            temp.write(data)
        os.replace(temp.name, target)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def read(path: Path | str, *, maximum: int, label: str) -> bytes:
    with open(path, "rb", opener=nonblocking) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"Select a regular {label} file.")
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError(f"{label} is too large ({maximum}-byte limit)")
    return data


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _validate(value: object, depth: int = 0) -> None:
    # Fields from future versions also have to survive copying, display
    # and re-encoding. json.loads can accept more nesting than deepcopy.
    if depth > 64:
        raise ValueError("JSON nesting exceeds 64 levels")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON keys must be strings")
            key.encode()
            _validate(item, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _validate(item, depth + 1)
    elif isinstance(value, str):
        value.encode()  # reject unpaired surrogate escapes
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite JSON number")


def decode(data: bytes | str, *, maximum: int, label: str) -> Any:
    try:
        if len(data) > maximum or (isinstance(data, str) and len(data.encode()) > maximum):
            raise ValueError(f"{label} is too large")
        result = json.loads(data, object_pairs_hook=_unique)
        _validate(result)
        return result
    except (RecursionError, UnicodeError) as exc:
        raise ValueError(f"malformed {label}") from exc


def encode(document: object, *, maximum: int, label: str,
           sort_keys: bool = False, ensure_ascii: bool = False) -> bytes:
    """Check the final byte count including indentation and escaped text."""
    _validate(document)
    encoder = json.JSONEncoder(indent=2, sort_keys=sort_keys, ensure_ascii=ensure_ascii, allow_nan=False)
    raw = bytearray()
    for chunk in encoder.iterencode(document):
        raw.extend(chunk.encode())
        if len(raw) >= maximum:  # reserve the trailing newline
            raise ValueError(f"{label} is too large ({maximum}-byte limit)")
    raw.append(10)
    return bytes(raw)
