# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Explicit host setup actions shared by the CLI and desktop."""
from __future__ import annotations

from contextlib import suppress
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from typing import Callable

from .. import host_client
from . import commands, environment, privilege, probes, readiness, runtime, services, templates


def _write(path: Path, content: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(content)
            temp.flush()
            os.fchmod(temp.fileno(), mode)
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def _owned_files() -> dict[Path, bytes | None]:
    """Snapshot the bytes to restore before switching generations."""
    if environment.is_flatpak():
        raise RuntimeError("Run the OpenFlydigi host helper installer on the host.")
    before = {}
    for path in (environment.UNIT_PATH, environment.HELPER_UNIT, environment.ACTIVATION):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise RuntimeError(f"Use the installer or package manager that owns {path}.")
        data = path.read_bytes() if path.exists() else None
        if data is not None and not data.startswith(templates.GENERATED.encode()):
            raise RuntimeError(f"Use the installer or package manager that owns {path}.")
        before[path] = data
    return before


def _restore_registration(before: dict[Path, bytes | None], changed: list[Path]) -> None:
    failures = []
    for path in changed:
        try:
            content = before[path]
            if content is None:
                path.unlink(missing_ok=True)
            else:
                _write(path, content)
        except OSError as exc:
            failures.append(f"{path}: {exc}")
    # Best effort when the manager itself caused the registration failure.
    with suppress(OSError, RuntimeError):
        services.systemctl("daemon-reload")
    with suppress(OSError, RuntimeError):
        services.reload_activation()
    with suppress(OSError, RuntimeError):
        action = "restart" if before[environment.HELPER_UNIT] is not None else "stop"
        services.systemctl(action, templates.HELPER_SERVICE)
    if failures:
        raise RuntimeError("Could not restore the previous service files: " + ", ".join(failures))


def install_unit() -> str:
    """Switch the runtime, units and activation file as a single installation."""
    with runtime.locked():
        before = _owned_files()
        previous = runtime.selected()
        if before[environment.HELPER_UNIT] is None:
            try:
                owner = host_client.info()
            except host_client.MissingHelper:
                pass
            else:
                raise RuntimeError(f"A host helper is already installed. {owner}")
        files = environment.registration_files()
        changed = []
        restart_detector = False
        try:
            with runtime.publish():
                for path, content in files.items():
                    changed.append(path)
                    _write(path, content.encode())
                services.systemctl("daemon-reload")
                services.reload_activation()
                services.systemctl("restart", templates.HELPER_SERVICE)
                host_client.info()
                # try-restart can stop an active detector before failing to start
                # its replacement. Only restore a confirmed running predecessor.
                if before[environment.UNIT_PATH] is not None:
                    with suppress(OSError, RuntimeError):
                        restart_detector = services.detector_active()
                services.systemctl("try-restart", templates.SERVICE)
        except BaseException:
            if changed:
                _restore_registration(before, changed)
                if restart_detector and runtime.selected() == previous:
                    services.systemctl("restart", templates.SERVICE)
            raise
    return str(environment.HELPER_UNIT)


def remove_unit() -> None:
    with runtime.locked():
        before = _owned_files()
        previous = runtime.selected()
        if before[environment.UNIT_PATH] is not None:
            services.systemctl("disable", "--now", templates.SERVICE)
        environment.ACTIVATION.unlink(missing_ok=True)
        if before[environment.HELPER_UNIT] is not None:
            services.systemctl("stop", templates.HELPER_SERVICE)
        for path in (environment.UNIT_PATH, environment.HELPER_UNIT):
            path.unlink(missing_ok=True)
        services.systemctl("daemon-reload")
        services.reload_activation()
        runtime.remove(previous)


def _launcher_command(*, tray: bool) -> str:
    if not probes.desktop_target_runs_the_app():
        if environment.APPIMAGE:
            raise RuntimeError(f"Cannot launch the AppImage at {environment.APPIMAGE}. Check its path and permissions.")
        raise RuntimeError(
            "Cannot install the launcher because python3 could not import PySide6. "
            "Install the GUI dependencies here or run setup where the app runs.")
    return environment.desktop_exec(tray=tray)


def install_desktop() -> str:
    """Write a launcher in the shared home only if its interpreter can run Qt."""
    environment.require_source_install()
    command = _launcher_command(tray=False)
    text = templates.desktop_text(command, templates.named_container(command))
    _write(Path(environment.DESKTOP_PATH), text.encode(), 0o755)
    if environment.STALE_DESKTOP != environment.DESKTOP_PATH:
        with suppress(OSError):
            os.unlink(environment.STALE_DESKTOP)
    # KDE notices the file on its own. Other launchers may cache it.
    with suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(("update-desktop-database", environment.DESKTOP_DIR), capture_output=True, timeout=30)
    return environment.DESKTOP_PATH


def set_login(enabled: bool) -> bool:
    """Manage desktop autostart independently of the detector and menu."""
    path = environment.TRAY_PATH
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError(f"Cannot manage the login entry at {path}.")
    before = path.read_bytes() if path.exists() else None
    if before is not None and not before.startswith(templates.TRAY_HEADER.encode()):
        raise RuntimeError(f"Use your desktop's Autostart settings to manage {path}.")
    if enabled:
        content = templates.tray_text(_launcher_command(tray=True)).encode()
        _write(path, content, 0o644)
        try:
            services.remove_legacy_login()
        except (OSError, RuntimeError):
            if before is None:
                path.unlink(missing_ok=True)
            else:
                _write(path, before, 0o644)
            raise
    else:
        # A surviving legacy link would recreate the entry on the next launch.
        services.remove_legacy_login()
        path.unlink(missing_ok=True)
    return probes.autostart().current


def migrate_login() -> None:
    """Replace the old systemd login link once. Respect desktop overrides."""
    if services.legacy_login_link() is not None:
        if os.path.lexists(environment.TRAY_PATH):
            services.remove_legacy_login()
        else:
            set_login(True)


def start_detection() -> None:
    if not host_client.set_detection(True):
        raise RuntimeError("Game detection did not start.")


def apply_launch_preference(start_on_launch: bool) -> None:
    """Attempt both independent startup actions, reporting either or both errors."""
    errors = []
    if start_on_launch:
        try:
            start_detection()
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(str(exc))
    try:
        migrate_login()
    except (OSError, RuntimeError, ValueError) as exc:
        errors.append(f"Could not migrate desktop autostart: {exc}")
    if errors:
        raise RuntimeError(" ".join(errors))


def remove_desktop() -> None:
    environment.require_source_install()
    for path in (environment.DESKTOP_PATH, environment.STALE_DESKTOP):
        with suppress(OSError):
            os.unlink(path)


def _require_stock_override() -> None:
    if not environment.PACKAGED or probes.rules().override is not readiness.RuleOverride.STOCK:
        raise RuntimeError("Cannot switch to packaged rules. Check the override in Setup on the host.")


def _require_removable_rules() -> None:
    environment.require_source_install()
    if not probes.rules().removable:
        raise RuntimeError(f"No unmodified OpenFlydigi rules to remove at {environment.RULES_TARGET}. "
                           "Review any custom file or symlink manually.")


def request_rules(*, capture: bool, action: str = "install-rules",
                  announce: Callable[[str], None] | None = None) -> subprocess.CompletedProcess[str]:
    """Leave terminal authentication prompts visible for an interactive CLI."""
    if action == "use-packaged-rules":
        _require_stock_override()
    elif action == "remove-rules":
        _require_removable_rules()
    elif action == "install-rules":
        environment.require_source_install()
    else:
        raise ValueError(f"Unknown rule action: {action}")
    with privilege.command(action) as argv:
        if announce:
            announce(shlex.join(argv))
        try:
            return subprocess.run(argv, capture_output=capture, text=True, timeout=300 if capture else None)
        except (OSError, subprocess.TimeoutExpired) as exc:
            message = f"Could not run {shlex.join(argv)}: {exc}"
            if action == "install-rules" and not environment.APPIMAGE:
                tool = os.path.join(environment.ROOT, "tools", commands.SETUP)
                message += "\nRun on the host instead: " + shlex.join(["sudo", tool, action])
            raise RuntimeError(message) from exc
