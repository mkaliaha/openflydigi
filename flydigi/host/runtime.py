# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Manage generations of the private, per-user host runtime."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shutil
import tempfile
from typing import Iterator

from .. import games
from . import commands, environment


@contextmanager
def locked() -> Iterator[None]:
    environment.require_source_install()
    base = environment.RUNTIME_DIR
    base.mkdir(parents=True, exist_ok=True)
    with (base / ".installer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def selected() -> Path | None:
    """Refuse to replace or remove generations owned by another installer."""
    current = environment.CURRENT
    if current.is_symlink():
        target = Path(os.readlink(current))
        directory = current.parent / target
        marker = directory / ".source-install"
        if (len(target.parts) == 1 and target.name.startswith("runtime-")
                and not directory.is_symlink() and not marker.is_symlink() and marker.is_file()):
            return directory
    if current.is_symlink() or current.exists():
        raise RuntimeError(f"Use the installer or package manager that owns {current}.")
    return None


def _select(directory: Path) -> None:
    link = directory / ".current"
    link.symlink_to(directory.name)
    try:
        os.replace(link, environment.CURRENT)
    finally:
        link.unlink(missing_ok=True)


def _import_downloads(root: Path) -> None:
    # Publish only complete files and preserve newer per-user downloads.
    for source in [root / "gamelist.json", *(root / "configs").glob("**/*.json")]:
        dest = games.DATA_DIR / source.relative_to(root)
        if source.is_file() and not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=dest.parent) as temp:
                with source.open("rb") as src:
                    shutil.copyfileobj(src, temp)
                temp.flush()
                try:
                    os.link(temp.name, dest)
                except FileExistsError:
                    pass


def _stage(directory: Path) -> None:
    root = Path(environment.ROOT)
    shutil.copytree(root / "flydigi", directory / "flydigi",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (directory / "tools").mkdir()
    for name in commands.HOST_SCRIPTS:
        shutil.copy2(root / "tools" / name, directory / "tools" / name)
    renderer = root / "bin" / commands.RENDERER
    if renderer.is_file():
        (directory / "bin").mkdir()
        shutil.copy2(renderer, directory / "bin" / renderer.name)
        library = renderer.with_name(commands.VOICE_LIB)
        if library.is_file():
            shutil.copy2(library, directory / "bin" / library.name)
    (directory / ".source-install").touch()
    _import_downloads(root)


@contextmanager
def publish() -> Iterator[None]:
    """Under the installer lock, expose the new generation through registration."""
    environment.require_source_install()
    previous = selected()
    directory = Path(tempfile.mkdtemp(prefix="runtime-", dir=environment.RUNTIME_DIR))
    current = environment.CURRENT
    try:
        _stage(directory)
        _select(directory)
        yield
    except BaseException:
        if current.is_symlink() and os.readlink(current) == directory.name:
            if previous:
                _select(previous)
            else:
                current.unlink()
        shutil.rmtree(directory, ignore_errors=True)
        raise
    if previous:
        # Registration has committed. A locked obsolete file cannot roll back
        # the service files while leaving the new generation selected.
        shutil.rmtree(previous, ignore_errors=True)


def remove(previous: Path | None) -> None:
    """Remove only the generation still selected after stopping its services."""
    environment.require_source_install()
    generation = selected()
    if generation != previous:
        raise RuntimeError("The host runtime changed while stopping its services.")
    if generation:
        environment.CURRENT.unlink()
        shutil.rmtree(generation)
