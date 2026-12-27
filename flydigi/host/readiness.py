# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Convert an immutable snapshot into the same setup checklist for Qt and CLI."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterator, NamedTuple

OK = "ok"
FAIL = "fail"
SKIP = "skip"
UNKNOWN = "unknown"


class Check(NamedTuple):
    id: str
    label: str
    state: str
    detail: str
    fix: str | None = None
    removal_path: str | None = None


class RuleOverride(Enum):
    STOCK = "stock"
    MANUAL = "manual"


@dataclass(frozen=True)
class Rules:
    path: str
    expected: tuple[str, ...]
    installed: tuple[str, ...]
    obsolete: bool
    override: RuleOverride | None = None
    removable: bool = False

    @property
    def current(self) -> bool:
        return bool(self.expected) and self.installed == self.expected

    @property
    def bootloader(self) -> bool:
        # A previous installation can cover the screen tty but miss a pad PID.
        return any(line in self.installed for line in self.expected
                   if 'ATTRS{idVendor}=="ffaa"' in line and 'ATTRS{idProduct}=="5555"' in line)


@dataclass(frozen=True)
class Access:
    path: str
    denied: bool = False
    error: str | None = None

    @property
    def accessible(self) -> bool:
        return not self.denied and self.error is None


@dataclass(frozen=True)
class Screen:
    model: str
    supported: bool = False
    wired: bool = False
    error: str | None = None


@dataclass(frozen=True)
class Device:
    name: str
    access: Access
    screen: Screen | None = None


class Driver(Enum):
    ABSENT = "absent"
    AVAILABLE = "available"
    LOADED = "loaded"


@dataclass(frozen=True)
class Helper:
    local: bool
    detector_present: bool
    flatpak: bool
    version: int
    owner: str | None = None
    current: bool = False
    error: str | None = None
    detection_error: str | None = None
    running: bool | None = None

    @property
    def missing(self) -> bool:
        return self.owner is None and self.error is None


@dataclass(frozen=True)
class Desktop:
    path: str
    exists: bool
    current: bool
    stale_box: str | None = None


@dataclass(frozen=True)
class Autostart:
    # A missing entry or an explicit desktop opt-out has no active launcher.
    launcher: Desktop | None = None
    managed: bool = True

    @property
    def current(self) -> bool:
        return self.launcher is not None and self.launcher.current


@dataclass(frozen=True)
class Snapshot:
    packaged: bool
    rules: Rules
    pads: tuple[Device, ...]
    docks: tuple[Device, ...]
    vhci: Driver
    events: tuple[tuple[str, bool], ...]
    helper: Helper
    desktop: Desktop
    autostart: Autostart = Autostart()


def _access(key: str, label: str, access: Access) -> Check:
    if access.denied:
        return Check(key, label, FAIL, f"{access.path} needs read/write access", "install-rules")
    if access.error is not None:
        return Check(key, label, UNKNOWN, f"{access.path}: {access.error}")
    return Check(key, label, OK, access.path)


def _screen(path: str, screen: Screen, rules: Rules) -> Check:
    label = f"Screen upload · {screen.model}"
    key = f"screen:{path}"
    if screen.error is not None:
        return Check(key, label, UNKNOWN, f"{path}: {screen.error}")
    if not screen.supported:
        return Check(key, label, SKIP, f"{path}: no supported screen")
    if not screen.wired:
        return Check(key, label, SKIP, f"{path}: connect this controller by USB cable")
    if not rules.bootloader:
        return Check(key, label, FAIL, f"{path}: screen bootloader needs udev access", "install-rules")
    return Check(key, label, OK, f"{path}: wired controller and bootloader rules available")


def _hardware(snapshot: Snapshot) -> Iterator[Check]:
    for nodes, key, label in ((snapshot.pads, "hidraw", "Controller access"),
                              (snapshot.docks, "dock", "Charging dock access")):
        if not nodes:
            yield Check(key, label, SKIP, "No device attached or awake")
            if key == "hidraw":
                yield Check("screen", "Screen uploads", SKIP,
                            "Connect a screen-equipped controller by USB cable.")
        for node in nodes:
            path = node.access.path
            yield _access(f"{key}:{path}", f"{label} · {node.name}", node.access)
            if node.screen is not None and node.access.accessible:
                yield _screen(path, node.screen, snapshot.rules)

    label = "USB DualSense (vhci-hcd)"
    if snapshot.vhci is Driver.LOADED:
        yield Check("vhci", label, OK, "loaded")
    elif snapshot.vhci is Driver.AVAILABLE:
        yield Check("vhci", label, OK, "in this kernel, not loaded -- DualSense mode loads it when you turn it on")
    else:
        yield Check("vhci", label, FAIL, "Use a host kernel that provides vhci-hcd for USB DualSense")

    label = "DualSense input nodes"
    unreadable = [path for path, readable in snapshot.events if not readable]
    if not snapshot.events:
        yield Check("input", label, SKIP, "no DualSense present -- checked when the relay runs")
    elif unreadable:
        yield Check("input", label, FAIL, "unreadable: " + ", ".join(unreadable), "install-rules")
    else:
        yield Check("input", label, OK, f"{len(snapshot.events)} readable")


def _rules(rules: Rules, packaged: bool) -> Check:
    # Removing a local installation is optional, never a repair for missing access.
    removal_path = rules.path if rules.removable and not packaged else None
    if packaged and rules.override is not None:
        detail = f"{rules.path} takes precedence over the packaged rules."
        if rules.override is RuleOverride.STOCK:
            return Check("rules", "udev rules", FAIL,
                         detail + " Future changes to device permissions in the package won’t apply.",
                         "use-packaged-rules")
        detail += " Review the override manually."
        if rules.obsolete:
            detail += " The obsolete 99- rules are also installed."
    elif rules.obsolete:
        detail = "The obsolete 99- rules are still installed."
    elif rules.current:
        return Check("rules", "udev rules", OK, rules.path, removal_path=removal_path)
    elif rules.installed:
        detail = f"The installed rules at {rules.path} differ from this version."
    else:
        detail = "The rules for controller, dock and bootloader access are missing."
    return Check("rules", "udev rules", FAIL, detail, None if packaged else "install-rules", removal_path)


def _unit(helper: Helper, packaged: bool) -> Check:
    fix = None if packaged or helper.flatpak else "install-unit"
    if helper.missing:
        present = helper.local or packaged or helper.detector_present
        if packaged:
            detail = "D-Bus could not activate the packaged host helper."
        elif present:
            detail = "Reinstall to upgrade the existing service."
        else:
            detail = "Install the OpenFlydigi host helper to use game detection."
        return Check("unit", "Host helper", FAIL if present else SKIP, detail, fix)
    if not helper.local:
        fix = None
    if helper.error is not None:
        return Check("unit", "Host helper", FAIL, helper.error, fix)
    if helper.local and (packaged or not helper.current):
        detail = ("A per-user helper overrides the package. Remove it from the source checkout."
                  if packaged else "Reinstall to refresh the service files.")
        return Check("unit", "Host helper", FAIL, detail, fix)
    return Check("unit", "Host helper", OK, f"API {helper.version}. {helper.owner}", fix)


def _stale_target(entry: Desktop) -> str:
    return (f"points at the '{entry.stale_box}' container, which is not there any more"
            if entry.stale_box else "points somewhere else")


def _desktop(entry: Desktop, packaged: bool) -> Check:
    if entry.current:
        return Check("desktop", "Menu entry", OK, entry.path)
    if packaged:
        return Check("desktop", "Menu entry", FAIL, f"Check the launcher at {entry.path}.")
    if not entry.exists:
        return Check("desktop", "Menu entry", SKIP, "not installed — start it from a terminal instead",
                     "install-desktop")
    return Check("desktop", "Menu entry", FAIL, _stale_target(entry) + " — reinstall it from where the app runs",
                 "install-desktop")


def autostart_check(entry: Autostart) -> Check:
    label = "OpenFlydigi at login"
    fix = "enable" if entry.managed else None
    if entry.launcher is not None and not entry.current:
        repair = ("enable it again from this installation" if entry.managed
                  else "check your desktop’s Autostart settings")
        return Check("enabled", label, FAIL, _stale_target(entry.launcher) + " — " + repair, fix)
    detail = "start in tray" if entry.current else "off"
    if not entry.managed:
        detail += " — managed in your desktop’s Autostart settings"
    return Check("enabled", label, OK if entry.current else SKIP, detail, fix)


def checks(snapshot: Snapshot) -> list[Check]:
    """Absent hardware is optional. Only offer actions available to this installation."""
    out = list(_hardware(snapshot))
    if snapshot.packaged:
        out = [c._replace(fix=None, detail=c.detail + ". Reconnect the device and check seat access.")
               if c.fix == "install-rules" else c for c in out]
    out.append(_rules(snapshot.rules, snapshot.packaged))
    helper = snapshot.helper
    out.append(_unit(helper, snapshot.packaged))
    if helper.detection_error is not None:
        out.append(Check("detection", "Game detection", FAIL, helper.detection_error))
    out.append(_desktop(snapshot.desktop, snapshot.packaged))
    out.append(autostart_check(snapshot.autostart))
    if helper.running is None:
        out.append(Check("running", "Game detection now", SKIP if helper.missing else UNKNOWN,
                         "Helper required" if helper.missing else "Status unavailable"))
    else:
        out.append(Check("running", "Game detection now", OK if helper.running else SKIP,
                         "active" if helper.running else "stopped", "start"))
    return out
