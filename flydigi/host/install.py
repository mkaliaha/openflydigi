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
                        restart_detector = services.detector_state("is-active")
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


def install_desktop() -> str:
    """Write a launcher in the shared home only if its interpreter can run Qt."""
    environment.require_source_install()
    if not probes.desktop_target_runs_the_app():
        raise RuntimeError(
            "Cannot install the launcher because python3 could not import PySide6. "
            "Install the GUI dependencies here or run setup where the app runs.")
    command = environment.desktop_exec()
    text = templates.desktop_text(command, templates.named_container(command))
    _write(Path(environment.DESKTOP_PATH), text.encode(), 0o755)
    if environment.STALE_DESKTOP != environment.DESKTOP_PATH:
        with suppress(OSError):
            os.unlink(environment.STALE_DESKTOP)
    # KDE notices the file on its own. Other launchers may cache it.
    with suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(("update-desktop-database", environment.DESKTOP_DIR), capture_output=True, timeout=30)
    return environment.DESKTOP_PATH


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
