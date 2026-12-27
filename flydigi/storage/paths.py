# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""XDG locations and first-use migration from the old flydigi directories."""
from __future__ import annotations

from contextlib import suppress
import fcntl
from functools import cache
import logging
import os
from pathlib import Path
import re
import stat
from typing import Iterator

APP_DIR = "openflydigi"


def _home(variable: str, fallback: str) -> Path:
    return Path(os.environ.get(variable) or Path.home() / fallback)


def config_home() -> Path:
    return _home("XDG_CONFIG_HOME", ".config")


def data_home() -> Path:
    return _home("XDG_DATA_HOME", ".local/share")


def data_dir() -> Path:
    return data_home() / APP_DIR


def config_dir() -> Path:
    """Resolve the destination even when migration fails and Auto must pause."""
    return config_home() / APP_DIR


def settings_dir() -> Path:
    """Prepare the settings before any reader can assume first-run defaults."""
    root = config_dir()
    migrate_config(root)
    return root


def state_dir() -> Path:
    root = _home("XDG_STATE_HOME", ".local/state") / APP_DIR
    _migrate_logs(root)
    return root


@cache
def _migrate_logs(root: Path) -> None:
    # Old logs are optional. A failed move must not stop new diagnostics.
    try:
        _migrate(root, state=True)
    except OSError as exc:
        logging.getLogger(__name__).warning("Could not move previous relay logs: %s", exc)


@cache
def migrate_config(root: Path) -> None:
    _migrate(root, state=False)


def _entries(old: Path, state: bool) -> Iterator[Path]:
    if state:
        for path in old.iterdir():
            if re.fullmatch(r"ds5-relay(?:-(?:[0-9a-f]{26}|[0-9a-f]{32}))?\.log", path.name):
                yield path
        return

    for name in ("games.json", "apex5-triggers.json"):
        yield old / (name + ".lock")
        yield old / name
    profiles = old / "xhaptics"
    if profiles.is_symlink():
        raise OSError(f"Cannot move settings through a symbolic link: {profiles}")
    for name in (".lock", "global.json", "auto.json", "racing.json"):
        yield profiles / name
    for folder in ("games", "custom", "saved"):
        group = profiles / folder
        if group.is_symlink():
            raise OSError(f"Cannot move settings through a symbolic link: {group}")
        if group.is_dir():
            yield from (path for path in group.iterdir() if path.suffix == ".json")
            with suppress(OSError):
                group.rmdir()
    with suppress(OSError):
        profiles.rmdir()


def _move(source: Path, target: Path) -> None:
    try:
        mode = source.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISREG(mode):
        raise OSError(f"Expected a regular file for migration: {source}")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        # Publish only complete files, retaining permissions and any live lock.
        # If both versions exist the new one wins and the old one stays intact.
        os.link(source, target, follow_symlinks=False)
    except FileExistsError:
        return
    source.unlink()


def _migrate(root: Path, *, state: bool) -> None:
    """Serialize desktop and daemon startup. Failed attempts can be retried."""
    old = root.with_name("flydigi")
    try:
        fd = os.open(old, os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if not old.exists():  # Another process finished while we waited.
            return
        for source in _entries(old, state):
            _move(source, root / source.relative_to(old))
        with suppress(OSError):
            old.rmdir()
    finally:
        os.close(fd)
