# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Source installation for the host runtime, shared by the GUI and setup CLI."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shutil
import tempfile

from . import games

ROOT = Path(__file__).resolve().parents[1]
BASE = Path.home() / ".local/lib/openflydigi"
CURRENT = BASE / "current"
TOOLS = ("openflydigi-host", "flydigid", "flydigi-monitor", "flydigi-forza", "flydigi-dsx", "flydigi-apex6")


@contextmanager
def locked():
    BASE.mkdir(parents=True, exist_ok=True)
    with (BASE / ".installer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def runtime():
    """Only manage generations created by this source installer."""
    if CURRENT.is_symlink():
        target = Path(os.readlink(CURRENT))
        if (len(target.parts) == 1 and target.name.startswith("runtime-")
                and (BASE / target / ".source-install").is_file()):
            return BASE / target
    if CURRENT.is_symlink() or CURRENT.exists():
        raise RuntimeError(f"Use the installer or package manager that owns {CURRENT}.")
    return None


def _select(directory):
    link = directory / ".current"
    link.symlink_to(directory.name)
    os.replace(link, CURRENT)


def _import_downloads():
    # Publish only complete files and preserve newer per-user downloads.
    for source in [ROOT / "gamelist.json", *(ROOT / "configs").glob("**/*.json")]:
        dest = games.DATA_DIR / source.relative_to(ROOT)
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


@contextmanager
def install():
    """Publish a complete runtime and roll back if service registration fails."""
    previous = runtime()
    directory = Path(tempfile.mkdtemp(prefix="runtime-", dir=BASE))
    try:
        shutil.copytree(ROOT / "flydigi", directory / "flydigi",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (directory / "tools").mkdir()
        for name in TOOLS:
            shutil.copy2(ROOT / "tools" / name, directory / "tools" / name)
        renderer = ROOT / "bin/xhaptics-render"
        if renderer.is_file():
            (directory / "bin").mkdir()
            shutil.copy2(renderer, directory / "bin" / renderer.name)
            runtime_lib = renderer.with_name("libonnxruntime.so.1")
            if runtime_lib.is_file():
                shutil.copy2(runtime_lib, directory / "bin" / runtime_lib.name)
        (directory / ".source-install").touch()
        _import_downloads()
        _select(directory)
        try:
            yield
        except BaseException:
            if previous:
                _select(previous)
            else:
                CURRENT.unlink()
            raise
    except BaseException:
        shutil.rmtree(directory)
        raise
    if previous:
        shutil.rmtree(previous)
