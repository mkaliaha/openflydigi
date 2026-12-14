# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Serialized field updates for the games.json shared by Auto and the desktop."""
from __future__ import annotations

from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import stat
import tempfile
from typing import Iterable

from . import files

VERSION = 1
# Several orders of magnitude larger than the normal per-game toggles.
MAX_PREFERENCES_SIZE = 4 * 1024 * 1024


def empty() -> dict:
    return {"version": VERSION, "games": {}}


def _validate(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    # Early releases wrote {} before the first edit.
    version = data.setdefault("version", VERSION)
    if type(version) is not int or version != VERSION:
        raise ValueError("unsupported schema version")
    if not isinstance(data.setdefault("games", {}), dict):
        raise ValueError("invalid games")
    if not isinstance(data.get("primary_pad", ""), str):
        raise ValueError("invalid primary controller")
    for key, entry in data["games"].items():
        if (not isinstance(entry, dict)
                or not isinstance(entry.get("auto", False), bool)
                or not isinstance(entry.get("route", ""), str)):
            raise ValueError(f"invalid game {key!r}")
    return data


def read(path: Path) -> dict:
    try:
        raw = files.read(path, maximum=MAX_PREFERENCES_SIZE, label="preferences")
        return _validate(files.decode(raw, maximum=MAX_PREFERENCES_SIZE, label="preferences"))
    except FileNotFoundError:
        if path.is_symlink():
            raise
        return empty()
    except ValueError as exc:
        raise OSError(f"Cannot read preferences in {path}: {exc}") from exc


@dataclass(frozen=True)
class Change:
    game: str | None
    field: str
    value: str | bool | None

    def apply(self, data: dict) -> None:
        entry = data if self.game is None else data["games"].setdefault(self.game, {})
        if self.value is None:
            entry.pop(self.field, None)
            if self.game is not None and not entry:
                del data["games"][self.game]
        else:
            entry[self.field] = self.value


def update(path: Path, changes: Iterable[Change]) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Lock a stable inode across replacement, including the initial creation.
    with open(path.with_name(path.name + ".lock"), "a", opener=files.nonblocking) as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise OSError("Preference lock must be a regular file")
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = read(path)
        for change in changes:
            change.apply(data)
        try:
            raw = files.encode(_validate(data), maximum=MAX_PREFERENCES_SIZE,
                               label="preferences", sort_keys=True, ensure_ascii=True)
        except ValueError as exc:
            raise OSError(f"Cannot save preferences in {path}: {exc}") from exc
        temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with temp:
                temp.write(raw)
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp.name, path)
        except BaseException:
            Path(temp.name).unlink(missing_ok=True)
            raise
        return data
