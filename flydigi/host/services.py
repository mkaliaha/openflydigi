# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Adapters for the host systemd user manager and D-Bus activation table."""
from __future__ import annotations

import os
import subprocess

from .templates import SERVICE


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


def detector_state(query: str) -> bool:
    rc, detail = _systemctl(query, SERVICE)
    if detail in ("active", "enabled"):
        return True
    if detail in ("inactive", "failed", "activating", "deactivating", "disabled", "static"):
        return False
    raise RuntimeError(f"Could not read {SERVICE}: {detail or rc}")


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
