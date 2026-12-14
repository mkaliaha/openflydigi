# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Read host and hardware facts without changing setup or starting a detector."""
from __future__ import annotations

from dataclasses import replace
import glob
import os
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
        running, enabled = host_client.detection()
    except host_client.HelperError as exc:
        return replace(helper, detection_error=str(exc))
    return replace(helper, running=running, enabled=enabled)


def _desktop_exec_line(path: str) -> str:
    try:
        with open(path) as fh:
            for line in fh:
                if line.startswith("Exec="):
                    return line[len("Exec="):].strip()
    except (OSError, UnicodeError):
        pass
    return ""


def _container_exists(name: str) -> bool:
    # Do not recommend replacing the launcher just because podman is missing.
    try:
        proc = subprocess.run(("podman", "container", "exists", name), capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return proc.returncode == 0


def desktop() -> readiness.Desktop:
    path = environment.DESKTOP_PATH
    if environment.PACKAGED and not os.path.lexists(path):
        path = templates.PACKAGE_DESKTOP
    line = _desktop_exec_line(path)
    exists = os.path.exists(path)
    if environment.PACKAGED or environment.APPIMAGE:
        return readiness.Desktop(path, exists, line == environment.desktop_exec())
    if not line.endswith(environment.shell_command()):
        return readiness.Desktop(path, exists, False)
    box = templates.named_container(line)
    if box is None:
        return readiness.Desktop(path, exists, True)
    here = environment.container_name()
    matches = box == here if here is not None else _container_exists(box)
    return readiness.Desktop(path, exists, matches, None if matches else box)


def desktop_installed() -> bool:
    return desktop().current


def desktop_target_runs_the_app() -> bool:
    """Check native PySide6 availability. Named boxes skip the import probe."""
    if environment.APPIMAGE or environment.container_name():
        return True
    try:
        subprocess.run((shutil.which("python3") or environment.host_python(), "-c", "import PySide6"),
                       capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError):
        return False
    return True


def rule_lines(path: str) -> tuple[str, ...]:
    try:
        with open(path) as fh:
            return tuple(templates.effective_rules(fh.read()))
    except (OSError, UnicodeError):
        return ()


def installed_rules_path() -> str:
    # A symlink in /etc (including a mask or dangling override) still wins.
    if os.path.lexists(environment.host_path(environment.RULES_TARGET)):
        return environment.RULES_TARGET
    for base in ("/run", "/usr/local/lib", "/usr/lib"):
        path = os.path.join(base, "udev/rules.d", templates.RULES_NAME)
        if os.path.lexists(environment.host_path(path)):
            return path
    return environment.RULES_TARGET


def rules() -> readiness.Rules:
    path = installed_rules_path()
    return readiness.Rules(path, rule_lines(environment.RULES_SOURCE), rule_lines(environment.host_path(path)),
                           os.path.exists(environment.host_path(environment.STALE_RULES)))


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


def uhid() -> readiness.Uhid:
    # A root-only static node can exist before the kernel driver registers.
    if not os.path.isdir("/sys/class/misc/uhid"):
        return readiness.Uhid(readiness.Driver.AVAILABLE if usbip.module_installed("uhid") else readiness.Driver.ABSENT)
    path = "/dev/uhid"
    return readiness.Uhid(readiness.Driver.LOADED, _access(path) if os.path.exists(path) else None)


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


def collect(*, include_uhid: bool = True) -> readiness.Snapshot:
    return readiness.Snapshot(
        packaged=environment.PACKAGED,
        rules=rules(),
        pads=tuple(_devices(device.FAMILY_PAD)),
        docks=tuple(_devices(device.FAMILY_DOCK)),
        uhid=uhid() if include_uhid else None,
        vhci=_vhci(),
        events=tuple(_events()),
        helper=_helper(),
        desktop=desktop(),
    )


def checks(*, include_uhid: bool = True) -> list[readiness.Check]:
    return readiness.checks(collect(include_uhid=include_uhid))
