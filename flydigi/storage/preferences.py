# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Serialized field updates for the games.json shared by Auto and the desktop."""
from __future__ import annotations

from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import tempfile
from typing import Iterable

VERSION = 1


def _unique(items: list) -> dict:
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate key")
    return obj


def empty() -> dict:
    return {"version": VERSION, "games": {}}


def read(path: Path) -> dict:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        if path.is_symlink():
            raise
        return empty()
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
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
    except (ValueError, RecursionError) as exc:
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
    with path.with_name(path.name + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = read(path)
        for change in changes:
            change.apply(data)
        temp = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False)
        try:
            with temp:
                json.dump(data, temp, indent=2, sort_keys=True)
                temp.write("\n")
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp.name, path)
        except BaseException:
            Path(temp.name).unlink(missing_ok=True)
            raise
        return data
