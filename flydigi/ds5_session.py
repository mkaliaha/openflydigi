# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""One relay or Fusion owner per controller, identifiable after desktop restarts."""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
from enum import Enum, auto
import fcntl
import json
import os
from pathlib import Path
import re
import threading
import time

from . import registry
from .domain.devices import Driver, Operation, driver_for, feedback_driver, support, valid_uid
from .drivers import bus
from .drivers.access import observation


def full_selector(value, *, driver=None):
    if not re.fullmatch(r"uid:(?:[0-9a-f]{26}|[0-9a-f]{32})", value or "", re.I):
        return False
    return driver is None or valid_uid(value[4:].lower(), driver)


class Capability(Enum):
    AUTO_SELECT = auto()
    EXPERIMENTAL = auto()
    STANDARD_INPUT = auto()
    REPLAY_TRIGGERS = auto()
    EXCLUSIVE_HANDLE = auto()
    FUSION_TRIGGERS = auto()
    PLAYBACK = auto()
    STEREO_WAVEFORMS = auto()


@dataclass(frozen=True)
class RelayRoute:
    """A relay implementation. A route alone never authorizes output."""
    driver: Driver
    code: str
    products: tuple[str, ...]
    arguments: tuple[str, ...]
    capabilities: frozenset[Capability]

    def accepts(self, selector):
        return full_selector(selector, driver=self.driver)

    def validate(self, selector, *, fusion_triggers):
        if selector is None and Capability.AUTO_SELECT not in self.capabilities:
            raise ValueError("The experimental Apex 6 relay needs a selected controller")
        if selector is not None and not self.accepts(selector):
            raise ValueError("Choose an identified controller for this DualSense relay")
        if fusion_triggers and Capability.FUSION_TRIGGERS not in self.capabilities:
            raise ValueError("Shared Fusion triggers require the Apex 6 relay")


LEGACY = RelayRoute(Driver.LEGACY, "k5", ("0x37d7/0x2501",), (),
                    frozenset({Capability.AUTO_SELECT, Capability.STANDARD_INPUT, Capability.REPLAY_TRIGGERS}))
APEX6 = RelayRoute(Driver.APEX6, "k6", (*LEGACY.products, "0x37d7/0x2502"), ("--experimental-apex6",),
                   frozenset({Capability.EXPERIMENTAL, Capability.EXCLUSIVE_HANDLE, Capability.FUSION_TRIGGERS,
                              Capability.PLAYBACK, Capability.STEREO_WAVEFORMS}))
_ROUTES = {route.driver: route for route in (LEGACY, APEX6)}


@dataclass(frozen=True)
class RelayControls:
    can_start: bool = False
    input_conflict: bool = False
    playback_selector: str = ""
    can_play: bool = False


@dataclass(frozen=True)
class RelayTarget:
    selector: str = ""
    route: RelayRoute | None = None
    available: bool = False

    def feedback_capabilities(self, entry):
        """Keep both pages reachable while a session holds the controller."""
        owned = bool(self.route and entry.get("relay_only"))
        caps = {"dualsense_relay": self.available or owned}
        if self.route and Capability.PLAYBACK in self.route.capabilities:
            features = entry.get("features", {})
            caps.update({key: bool(features.get(key)) for key in ("trigger_haptic", "haptic_grip")})
            caps["feedback_active"] = owned
            caps["playback"] = entry.get("playback", {})
        return caps

    def controls(self, selected, *, third_party=False, playing=False):
        if self.route is None:
            return RelayControls()
        features = self.route.capabilities
        ready = self.available and selected == self.selector
        conflict = third_party and Capability.STANDARD_INPUT in features
        playback = Capability.PLAYBACK in features
        return RelayControls(can_start=ready and not conflict and not playing,
                             input_conflict=conflict, playback_selector=self.selector if playback else "",
                             can_play=ready and playback)


def relay_target(entry):
    """Resolve the implementation and eligibility once for the selection.

    A session row keeps the original relay addressable for Stop, even if its
    physical device is asleep. Only a separate, live observation permits Start.
    """
    route = _ROUTES.get(feedback_driver(entry.get("code")))
    if route is None or not route.accepts(registry.key(entry)):
        return RelayTarget()
    observed = observation(entry)
    if not observed.owns_session and driver_for(observed) is not route.driver:
        return RelayTarget()
    return RelayTarget(registry.key(entry), route, support(observed, Operation.RELAY).available)


def require_relay(entry, driver):
    """Check a discovery row on selection and reconnect, before opening evdev."""
    obs = observation(entry)
    decision = support(obs, Operation.RELAY)
    if not decision.available:
        raise registry.DeviceNotFound(decision.reason)
    if driver_for(obs) is not driver:
        raise registry.DeviceNotFound("Selected controller requires a different DualSense relay")
    return registry.key(entry)


def target(selector, *, route=LEGACY):
    """Resolve CLI nicknames, paths and the single-pad default once, before serving."""
    if full_selector(selector):
        # A sleeping pad can start from its saved UUID. The input link must
        # still qualify the actual pad on discovery and on its open handle.
        if not route.accepts(selector):
            raise registry.DeviceNotFound("Invalid controller UUID for this DualSense relay")
        return selector.lower()
    if selector is not None:
        if not selector.strip():
            raise registry.DeviceNotFound("Empty device selector")
        entry = registry.find(selector, registry.KIND_PAD, skip_busy=True)
    else:
        if Capability.AUTO_SELECT not in route.capabilities:
            raise registry.DeviceNotFound("The Apex 6 relay needs an explicit controller")
        pads = [e for e in registry.list_devices(registry.KIND_PAD, deep=True, skip_busy=True)
                if e["supported"] and feedback_driver(e.get("code")) is route.driver]
        if not pads:
            raise registry.DeviceNotFound("No supported legacy controller is attached")
        entry = pads[0]
    return require_relay(entry, route.driver)


def _directory():
    # pkexec strips XDG variables. Both sides need the invoking user's same
    # directory, even when the desktop runs inside a distrobox.
    runtime = Path("/run/user") / str(os.getuid())
    return (runtime if runtime.is_dir() else Path.home() / ".cache") / "flydigi-relays"


def _start_time(pid):
    # Field 22 of /proc/PID/stat. The command in parentheses can contain spaces.
    stat = (Path("/proc") / str(pid) / "stat").read_bytes()
    return int(stat.rsplit(b")", 1)[1].split()[19])


@contextlib.contextmanager
def claim(selector, *, route=LEGACY, motors=False, usb=True, logged=False, hide_physical=False,
          fusion_triggers=False, playback=None):
    """Publish ownership while holding the lock, including through sleep and cleanup."""
    if not full_selector(selector):
        raise ValueError("A relay needs a full controller UUID")
    route.validate(selector, fusion_triggers=fusion_triggers)
    directory = _directory()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / selector[4:].lower()
    with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), "r+") as record:
        # _owner briefly takes a shared lock on unowned files. Give an
        # overlapping probe time to close. Never publish without the exclusive
        # lock, even if a writer has yet to publish its PID or start time.
        for attempt in range(3):
            try:
                fcntl.flock(record, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                owner = _owner(selector)
                if not owner and attempt < 2:
                    time.sleep(.005)
                    continue
                if playback or owner.get("playback"):
                    raise ValueError(f"Stop DualSense or xHaptics playback on {selector} first") from None
                raise RuntimeError(f"DualSense emulation is already running for {selector}") from None
        info = dict(pid=os.getpid(), start=_start_time(os.getpid()),
                    native=route.driver is Driver.APEX6, motors=motors, usb=usb, logged=logged, hide_physical=hide_physical,
                    fusion_triggers=fusion_triggers)

        if playback:
            info["usb"] = None  # Older relay listings must skip both USB and HID controls.
            info["playback"] = playback
        write_lock = threading.Lock()

        def publish(entry=None, *, masked=None):
            with write_lock:
                if masked is not None:
                    info["masked"] = masked
                if entry:
                    info["pad"] = {k: entry.get(k) for k in ("path", "model", "nickname", "code")}
                # A single short write. A trailing newline delimits the record if
                # the next update is shorter. Keep the locked inode across runs.
                record.seek(0)
                record.write(json.dumps(info) + "\n")
                record.flush()

        publish()
        yield publish


def _owner(selector):
    """A dead relay leaves an unlocked file. Its old PID must never be signalled."""
    if not full_selector(selector):
        return {}
    try:
        with (_directory() / selector[4:].lower()).open() as record:
            try:
                fcntl.flock(record, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                info = json.loads(record.readline())
                if _start_time(info["pid"]) == info["start"]:
                    return info
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        pass
    return {}


def current(selector):
    record = _owner(selector)
    return {} if record.get("playback") else record


def playback_sessions():
    result = {}
    for file in _directory().glob("*"):
        selector = "uid:" + file.name
        playback = _owner(selector).get("playback")
        if playback:
            result[selector] = playback
    return result


PUBLIC_FLAGS = ("usb", "native", "motors", "logged", "hide_physical", "masked", "fusion_triggers")


def public_status(record: dict) -> dict:
    """Version 1 relay status for both local readers and D-Bus.

    A previous helper or a still-running older relay may lack optional
    flags. Keep the PID start time private to the ownership checks.
    """
    return {
        **{key: bool(record.get(key)) for key in PUBLIC_FLAGS},
        "pid": record["pid"],
        "pad": {k: v for k, v in record.get("pad", {}).items() if v},
    }


def active_sessions(*, include_hid=False):
    sessions = {}
    for file in _directory().glob("*"):
        selector = "uid:" + file.name
        record = current(selector)
        if record.get("usb") or (include_hid and record.get("usb") is False):
            sessions[selector] = record
    return sessions


def usb_sessions():
    return active_sessions()


def _session_route(record):
    """Decode the version 1 status bit only at the ownership boundary."""
    return APEX6 if record.get("native") else LEGACY


def _owned_row(entries, selector, path):
    # Never replace the identity of a different controller at a reused path.
    pads = [row for row in entries if row["kind"] == registry.KIND_PAD]
    return next((row for row in pads if registry.key(row) == selector), None) or next(
        (row for row in pads if not row.get("uid") and row["path"] == path), None)


def discover(sessions, *, helper_error=False):
    """Project running owners into discovery without granting device access."""
    skip_busy = bool(sessions or helper_error or playback_sessions())
    entries = registry.list_devices(deep=True, skip_busy=skip_busy)
    # A player can claim a controller while an earlier scan is in flight.
    for selector, owner in playback_sessions().items():
        if not APEX6.accepts(selector) or not bus.visible(owner.get("path", "")):
            continue
        row = _owned_row(entries, selector, owner.get("path"))
        if row is None:
            # Keep Stop reachable until the player exits, even if the node
            # vanished or now belongs to a different controller.
            row = dict(kind=registry.KIND_PAD, path=selector)
            entries.append(row)
        row.update(uid=selector[4:], code=APEX6.code, dialect="gpa6",
                   model=row.get("model") or owner.get("model") or "Apex 6",
                   features=owner.get("features", {}), playback=owner, relay_only=True,
                   error="xHaptics active")
    for selector, record in sessions.items():
        route = _session_route(record)
        if not route.accepts(selector):
            continue
        info = record.get("pad", {})
        row = _owned_row(entries, selector, info.get("path"))
        if row is not None and row.get("uid"):
            if Capability.EXCLUSIVE_HANDLE in route.capabilities or record.get("hide_physical"):
                row["relay_only"] = True
            continue
        # A sleeping controller or a relay holding the whole HID interface
        # still needs a Stop action after the desktop is restarted.
        if row is None:
            row = {}
            entries.append(row)
        row.update(kind="pad", uid=selector[4:], path=info.get("path") or selector,
                   code=route.code, nickname=info.get("nickname"), model=info.get("model") or "DualSense relay",
                   error="DualSense emulation active", relay_only=True)
    return entries
