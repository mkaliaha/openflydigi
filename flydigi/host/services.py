# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Adapters for the host systemd user manager and D-Bus activation table."""
from __future__ import annotations

from contextlib import suppress
import os
from pathlib import Path
import subprocess

from . import environment, templates


def _systemctl(*args: str) -> tuple[int | None, str]:
    """Run `systemctl --user ...`. Returns (rc, stdout); rc is None if absent.

    `systemctl --user is-system-running` reports "offline" from inside the
    container even though every operation below works there, so unit state is
    read per-unit and that summary is not consulted.
    """
    try:
        proc = subprocess.run(("systemctl", "--user") + args,
                              capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None, "Could not reach the systemd user manager"
    return proc.returncode, (proc.stdout or proc.stderr).strip()


def systemctl(*args: str) -> None:
    rc, detail = _systemctl(*args)
    if rc != 0:
        raise RuntimeError(f"systemctl --user {' '.join(args)}: {detail or 'failed'}")


def detector_active() -> bool:
    rc, detail = _systemctl("is-active", templates.SERVICE)
    if detail == "active":
        return True
    if detail in ("inactive", "failed", "activating", "deactivating"):
        return False
    raise RuntimeError(f"Could not read {templates.SERVICE}: {detail or rc}")


def legacy_login_link() -> Path | None:
    """Recognize only the registration created by the old WantedBy directive."""
    link = environment.legacy_login_link()
    if not link.is_symlink():
        return None
    target = Path(os.path.abspath(link.parent / link.readlink()))
    if target == templates.PACKAGE_UNIT:
        target = Path(environment.host_path(str(target)))
    elif target != environment.UNIT_PATH:
        return None
    if target.is_symlink() or not target.is_file():
        return None
    with target.open("rb") as unit:
        return link if unit.readline().startswith(templates.GENERATED.encode()) else None


def remove_legacy_login() -> None:
    # systemctl disable also removes aliases and other targets' dependencies.
    link = legacy_login_link()
    if link is not None:
        link.unlink()
        # The next session reads the new state even if the manager is offline.
        with suppress(RuntimeError):
            systemctl("daemon-reload")


def reload_activation() -> None:
    # A running dbus-broker may have started before the user's services
    # directory existed. Refresh its activation table after changing the file.
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    bus = f"--address={address}" if address else "--user"
    argv = ["busctl", bus, "--timeout=5s", "call", "org.freedesktop.DBus",
            "/org/freedesktop/DBus", "org.freedesktop.DBus", "ReloadConfig"]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=6)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Timed out reloading D-Bus service registrations.") from exc
    if proc.returncode:
        raise RuntimeError(f"Could not reload D-Bus service registrations: {proc.stderr.strip()}")
