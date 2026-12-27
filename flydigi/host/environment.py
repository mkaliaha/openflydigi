# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Discover this installation, host paths and launch environment. Never change host state."""
from __future__ import annotations

import os
from pathlib import Path
import shutil

from ..storage import paths
from . import commands, templates

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACKAGED = Path(ROOT) == templates.PACKAGE_ROOT
# An unrelated AppImage (e.g. the terminal) can also export APPIMAGE.
_appdir = os.environ.get("APPDIR")
APPIMAGE = None
if _appdir and Path(ROOT) == Path(_appdir) / templates.PACKAGE_ROOT.relative_to("/"):
    APPIMAGE = os.environ.get("APPIMAGE") or str(Path(_appdir) / "AppRun")

UNIT_DIR = paths.config_home() / "systemd/user"
UNIT_PATH = UNIT_DIR / templates.SERVICE
HELPER_UNIT = UNIT_DIR / templates.HELPER_SERVICE
DATA_HOME = paths.data_home()
ACTIVATION = DATA_HOME / "dbus-1/services" / templates.ACTIVATION_NAME
DESKTOP_DIR = str(DATA_HOME / "applications")
DESKTOP_PATH = os.path.join(DESKTOP_DIR, templates.DESKTOP_NAME)
TRAY_PATH = paths.config_home() / "autostart" / templates.TRAY_NAME
STALE_DESKTOP = os.path.join(DESKTOP_DIR, "flydigi-apex5.desktop")
RULES_SOURCE = os.path.join(ROOT, "udev", templates.RULES_NAME)
RULES_TARGET = os.path.join("/etc/udev/rules.d", templates.RULES_NAME)
PACKAGE_RULES = os.path.join("/usr/lib/udev/rules.d", templates.RULES_NAME)
# A file here would still override the package after moving the /etc copy.
INTERMEDIATE_RULES = tuple(os.path.join(base, "udev/rules.d", templates.RULES_NAME)
                           for base in ("/run", "/usr/local/lib"))
STALE_RULES = os.path.join("/etc/udev/rules.d", "99-flydigi-apex5.rules")
HELPER_UPDATE = ("Install the latest OpenFlydigi package." if PACKAGED else
                 f"Reinstall the host helper from Setup or run tools/{commands.SETUP} install-unit.")

# The user service runs on the host even when setup runs inside a container.
HOST_PYTHON_CANDIDATES = ("/usr/bin/python3", "/usr/local/bin/python3", "/bin/python3")


def require_source_install() -> None:
    if PACKAGED:
        raise RuntimeError("The host package manager owns this installation.")


def is_flatpak() -> bool:
    return bool(os.environ.get("FLATPAK_ID")) or os.path.exists("/.flatpak-info")


def is_container() -> bool:
    """True inside distrobox/toolbox/podman, which podman marks with this file."""
    return os.path.exists("/run/.containerenv") or os.path.exists("/.dockerenv")


HOST_ROOT = "/run/host"


def host_path(path: str) -> str:
    """Read-side translation for a host path when we are inside a container.

    The container has its own /etc, so reading /etc/udev/rules.d from the
    distrobox reported the rules missing while they were installed on the host
    all along -- and would have sent the app asking for root to fix nothing.
    Both distrobox and Flatpak mount the host root at /run/host.

    Writing needs no equivalent: install_rules() only ever runs on the host,
    under pkexec, where the plain path is the right one.
    """
    if (is_container() or is_flatpak()) and os.path.isdir(os.path.join(HOST_ROOT, "etc")):
        return os.path.join(HOST_ROOT, path.lstrip("/"))
    return path


def host_python() -> str:
    """An interpreter that exists on the host, checked rather than assumed.

    From inside a container the candidates are testable through /run/host, so
    this is a real check and not a guess. Falls back to whatever `python3`
    resolves to when running natively.
    """
    for candidate in HOST_PYTHON_CANDIDATES:
        if os.path.exists(host_path(candidate)):
            return candidate
    return shutil.which("python3") or HOST_PYTHON_CANDIDATES[0]


def container_name() -> str | None:
    """The distrobox we are inside, or None.

    podman writes it into /run/.containerenv, so the launcher does not have to
    be told which box the app lives in -- and does not silently keep pointing
    at one that has been renamed or replaced.
    """
    try:
        with open("/run/.containerenv") as fh:
            for line in fh:
                if line.startswith("name="):
                    return line.split("=", 1)[1].strip().strip('"') or None
    except OSError:
        return None
    return None


def on_host(*cmd: str) -> list[str]:
    """Cross the container boundary before creating the relay's private sockets."""
    if is_flatpak() and shutil.which("flatpak-spawn"):
        return ["flatpak-spawn", "--host", *cmd]
    if is_container():
        for helper in ("host-spawn", "distrobox-host-exec"):
            if shutil.which(helper):
                return [helper, *cmd]
    return list(cmd)


def enter_command(box: str) -> str:
    """How the host re-enters this container, for the launcher's Exec line.

    distrobox and toolbox spell it differently and do not share a marker file
    worth trusting: this distrobox has /run/.toolboxenv too, because the image
    it is built from is a toolbox one. What distrobox does leave inside is its
    own helper, so that is what is asked about.
    """
    distrobox, toolbox = templates.container_commands(box)
    if shutil.which("distrobox-host-exec") or os.path.exists("/usr/bin/distrobox-enter"):
        return distrobox
    return toolbox


def legacy_login_link() -> Path:
    return UNIT_DIR / "default.target.wants" / templates.SERVICE


def shell_command(*, tray: bool = False) -> str:
    return templates.shell_command(ROOT, APPIMAGE, tray=tray)


def desktop_exec(*, tray: bool = False) -> str:
    """Re-enter a named box before changing directory and launching the GUI."""
    if PACKAGED:
        return templates.PACKAGE_LAUNCHER + (" " + templates.TRAY_ARG if tray else "")
    command = shell_command(tray=tray)
    box = None if APPIMAGE else container_name()
    return f"{enter_command(box)} {command}" if box else command


RUNTIME_DIR = Path.home() / ".local/lib/openflydigi"
CURRENT = RUNTIME_DIR / "current"


def registration_files() -> dict[Path, str]:
    """The same host paths are used for registration and freshness checks."""
    python = host_python()
    helper = CURRENT / "tools" / commands.SERVICE
    return {
        UNIT_PATH: templates.unit_text(python, CURRENT / "tools" / commands.DAEMON),
        HELPER_UNIT: templates.helper_unit_text(python, helper),
        ACTIVATION: templates.activation_text(python, helper),
    }
