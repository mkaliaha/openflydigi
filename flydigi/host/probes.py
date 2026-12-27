# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Read host and hardware facts without changing setup or starting a detector."""
from __future__ import annotations

import configparser
from dataclasses import replace
import glob
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
from typing import Iterator

from .. import device, host_client, identity, registry, usbip
from ..drivers import bus
from . import commands, environment, readiness, templates


def _unit_installed() -> bool:
    try:
        return (all(path.read_text() == text for path, text in environment.registration_files().items())
                and all((environment.CURRENT / "tools" / name).is_file() for name in commands.HOST_SCRIPTS))
    except (OSError, UnicodeError):
        return False


def _helper() -> readiness.Helper:
    flatpak = environment.is_flatpak()
    try:
        local = not flatpak and environment.HELPER_UNIT.read_text().startswith(templates.GENERATED)
    except (OSError, UnicodeError):
        local = False
    helper = readiness.Helper(local, environment.UNIT_PATH.exists(), flatpak, host_client.VERSION)
    try:
        owner = host_client.info()
    except host_client.MissingHelper:
        return helper
    except host_client.HelperError as exc:
        return replace(helper, error=str(exc))
    helper = replace(helper, owner=owner, current=local and not environment.PACKAGED and _unit_installed())
    try:
        running, _ = host_client.detection()
    except host_client.HelperError as exc:
        return replace(helper, detection_error=str(exc))
    return replace(helper, running=running)


def _desktop_entry(content: bytes) -> configparser.SectionProxy:
    data = configparser.ConfigParser(interpolation=None)
    data.read_string(content.decode())
    return data["Desktop Entry"]


def _container_exists(name: str) -> bool:
    # Do not recommend replacing the launcher just because podman is missing.
    try:
        proc = subprocess.run(("podman", "container", "exists", name), capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return proc.returncode == 0


def _launcher(path: str, line: str, *, tray: bool) -> readiness.Desktop:
    if environment.PACKAGED or environment.APPIMAGE:
        current = line == environment.desktop_exec(tray=tray) and desktop_target_runs_the_app()
        return readiness.Desktop(path, True, current)
    command = environment.shell_command(tray=tray)
    if line == command:
        return readiness.Desktop(path, True, True)
    box = templates.named_container(line)
    if not box or not any(line == f"{prefix} {command}" for prefix in templates.container_commands(box)):
        return readiness.Desktop(path, True, False)
    here = environment.container_name()
    matches = box == here if here is not None else _container_exists(box)
    return readiness.Desktop(path, True, matches, None if matches else box)


def desktop() -> readiness.Desktop:
    path = environment.DESKTOP_PATH
    if environment.PACKAGED and not os.path.lexists(path):
        path = templates.PACKAGE_DESKTOP
    try:
        line = _desktop_entry(Path(path).read_bytes())["Exec"]
    except (OSError, ValueError, KeyError, configparser.Error):
        return readiness.Desktop(path, os.path.exists(path), False)
    return _launcher(path, line, tray=False)


def autostart() -> readiness.Autostart:
    """Respect desktop opt-outs and check the same target as the menu entry."""
    path = environment.TRAY_PATH
    if not os.path.lexists(path):
        return readiness.Autostart()
    managed = False
    try:
        content = path.read_bytes() if path.is_file() else b""
        managed = not path.is_symlink() and content.startswith(templates.TRAY_HEADER.encode())
        entry = _desktop_entry(content)
        if entry.getboolean("Hidden", False) or not entry.getboolean("X-GNOME-Autostart-enabled", True):
            return readiness.Autostart(managed=managed)
        line = entry["Exec"] if entry.get("Type") == "Application" else ""
    except (OSError, ValueError, KeyError, configparser.Error):
        line = ""
    return readiness.Autostart(_launcher(str(path), line, tray=True), managed)


def desktop_installed() -> bool:
    return desktop().current


def desktop_target_runs_the_app() -> bool:
    """Check native PySide6 availability. Named boxes skip the import probe."""
    if environment.APPIMAGE:
        return os.path.isfile(environment.APPIMAGE) and os.access(environment.APPIMAGE, os.X_OK)
    if environment.PACKAGED or environment.container_name():
        return True
    try:
        subprocess.run((shutil.which("python3") or environment.host_python(), "-c", "import PySide6"),
                       capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError):
        return False
    return True


def rule_lines(path: str) -> tuple[str, ...]:
    if not os.path.isfile(path):
        return ()
    try:
        with open(path) as fh:
            return tuple(templates.effective_rules(fh.read()))
    except (OSError, UnicodeError):
        return ()


def installed_rules_path() -> str:
    # A symlink (including a mask or dangling override) still wins.
    for path in (environment.RULES_TARGET, *environment.INTERMEDIATE_RULES, environment.PACKAGE_RULES):
        if os.path.lexists(environment.host_path(path)):
            return path
    return environment.RULES_TARGET


# v0.1.0-beta.1 through beta.4 shipped the same file. Compare the entire
# file, including comments, to leave even small local edits for review.
_BETA_RULES_SHA256 = "36b216d63997ef4708c9a40b63900752a4055bdf1265e042e14bfc883d1e6747"


def stock_rules_file(local: Path) -> bool:
    """Recognize unmodified copies both before and after the move."""
    source = Path(environment.RULES_SOURCE)
    if local.is_symlink() or not local.is_file():
        return False
    try:
        if environment.PACKAGED:
            package = Path(environment.PACKAGE_RULES)
            if package.is_symlink() or not package.is_file() or not package.samefile(source):
                return False
        data = local.read_bytes()
        return data == source.read_bytes() or hashlib.sha256(data).hexdigest() == _BETA_RULES_SHA256
    except OSError:
        return False


def rules() -> readiness.Rules:
    path = installed_rules_path()
    installed = environment.host_path(path)
    expected = rule_lines(environment.RULES_SOURCE)
    obsolete = os.path.exists(environment.host_path(environment.STALE_RULES))
    override = None
    if environment.PACKAGED and path != environment.PACKAGE_RULES and os.path.lexists(installed):
        override = readiness.RuleOverride.MANUAL
        if (path == environment.RULES_TARGET and expected and not obsolete
                and not environment.is_container() and not environment.is_flatpak()
                and not any(os.path.lexists(p) for p in environment.INTERMEDIATE_RULES)
                and stock_rules_file(Path(installed))):
            override = readiness.RuleOverride.STOCK
    removable = (not environment.PACKAGED and path == environment.RULES_TARGET
                 and bool(expected) and stock_rules_file(Path(installed)))
    return readiness.Rules(path, expected, rule_lines(installed), obsolete, override, removable)


def rules_installed() -> bool:
    return rules().current


def _access(path: str) -> readiness.Access:
    if not bus.is_mock(path):
        try:
            fd = os.open(path, os.O_RDWR)
            os.close(fd)
        except PermissionError:
            return readiness.Access(path, denied=True)
        except OSError as exc:
            return readiness.Access(path, error=exc.strerror or str(exc))
    return readiness.Access(path)


def _screen(path: str) -> readiness.Screen:
    pad = registry.probe(path, registry.KIND_PAD, skip_busy=True)
    name = pad.get("model") or path
    if not pad.get("info"):
        return readiness.Screen(name, error=pad.get("error") or "no controller info")
    supported = pad.get("features", {}).get("screen") or identity.can(pad["code"], "screen")
    return readiness.Screen(name, bool(supported), pad.get("connect_type") == "wired")


def _devices(family: int) -> Iterator[readiness.Device]:
    for path in bus.find_nodes(family):
        name = device.hid_name(os.path.basename(path)) or path
        access = _access(path)
        screen = _screen(path) if family == device.FAMILY_PAD and access.accessible else None
        yield readiness.Device(name, access, screen)


def _events() -> Iterator[tuple[str, bool]]:
    # Motion and touchpad nodes often have different permissions than buttons.
    for path in sorted(glob.glob("/sys/class/input/event*")):
        try:
            with open(os.path.join(path, "device", "name")) as fh:
                name = fh.read().strip()
        except OSError:
            continue
        if name.startswith("Wireless Controller"):
            node = os.path.join("/dev/input", os.path.basename(path))
            yield node, os.access(node, os.R_OK)


def _vhci() -> readiness.Driver:
    if usbip.module_loaded():
        return readiness.Driver.LOADED
    return readiness.Driver.AVAILABLE if usbip.module_available() else readiness.Driver.ABSENT


def collect() -> readiness.Snapshot:
    return readiness.Snapshot(
        packaged=environment.PACKAGED,
        rules=rules(),
        pads=tuple(_devices(device.FAMILY_PAD)),
        docks=tuple(_devices(device.FAMILY_DOCK)),
        vhci=_vhci(),
        events=tuple(_events()),
        helper=_helper(),
        desktop=desktop(),
        autostart=autostart(),
    )


def checks() -> list[readiness.Check]:
    return readiness.checks(collect())
