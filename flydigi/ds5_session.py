# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""One relay or Fusion owner per controller, identifiable after desktop restarts."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import threading
import time

from . import registry
from .domain.devices import Driver, Operation, driver_for, feedback_driver, support, valid_uid
from .drivers.access import observation


def full_selector(value, *, driver=None):
    if not re.fullmatch(r"uid:(?:[0-9a-f]{26}|[0-9a-f]{32})", value or "", re.I):
        return False
    return driver is None or valid_uid(value[4:].lower(), driver)


def require_relay(entry, driver):
    """Check a discovery row on selection and reconnect, before opening evdev."""
    obs = observation(entry)
    decision = support(obs, Operation.RELAY)
    if not decision.available:
        raise registry.DeviceNotFound(decision.reason)
    if driver_for(obs) is not driver:
        raise registry.DeviceNotFound("Selected controller requires a different DualSense relay")
    return registry.key(entry)


def target(selector, *, native=False):
    """Resolve CLI nicknames, paths and the single-pad default once, before serving."""
    driver = Driver.APEX6 if native else Driver.LEGACY
    if full_selector(selector):
        # A sleeping pad can start from its saved UUID. The input link must
        # still qualify the actual pad on discovery and on its open handle.
        if not full_selector(selector, driver=driver):
            raise registry.DeviceNotFound("Invalid controller UUID for this DualSense relay")
        return selector.lower()
    if selector is not None:
        if not selector.strip():
            raise registry.DeviceNotFound("Empty device selector")
        entry = registry.find(selector, registry.KIND_PAD, skip_busy=True)
    else:
        if native:
            raise registry.DeviceNotFound("The Apex 6 relay needs an explicit controller")
        pads = [e for e in registry.list_devices(registry.KIND_PAD, deep=True, skip_busy=True)
                if e["supported"] and feedback_driver(e.get("code")) is driver]
        if not pads:
            raise registry.DeviceNotFound("No supported legacy controller is attached")
        entry = pads[0]
    return require_relay(entry, driver)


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
def claim(selector, *, native=False, motors=False, usb=True, logged=False, hide_physical=False,
          fusion_triggers=False, playback=None):
    """Publish ownership while holding the lock, including through sleep and cleanup."""
    if not full_selector(selector):
        raise ValueError("A relay needs a full controller UUID")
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
                    native=native, motors=motors, usb=usb, logged=logged, hide_physical=hide_physical,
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
