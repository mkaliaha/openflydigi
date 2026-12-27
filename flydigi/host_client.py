# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""The per-user host helper's D-Bus contract, shared by the GUI and CLI."""
import json
import os
import subprocess

from . import ds5_session
from .host import environment, templates

NAME = templates.DBUS_NAME
PATH = "/org/openflydigi/HostHelper"
VERSION = 1
INTERFACE = NAME + str(VERSION)
UPDATE = "Update the OpenFlydigi host helper with its installer or package manager."


class HelperError(RuntimeError):
    pass


class MissingHelper(HelperError):
    pass


def _call(interface, method, *args, timeout=8):
    # The first call after an idle exit includes D-Bus activation. Starting
    # the helper alone can take over three seconds in a software-emulated VM.
    # Using busctl keeps the client independent of Python GI bindings.
    # An explicit address also works with private session buses.
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    bus = f"--address={address}" if address else "--user"
    argv = ["busctl", bus, "--json=short", f"--timeout={timeout}s",
            "call", NAME, PATH, interface, method, *args]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout + 1,
                              env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HelperError(f"Could not contact the OpenFlydigi host helper for {method}: {exc}") from exc
    if proc.returncode:
        reason = proc.stderr.strip()
        if ("was not provided by any .service files" in reason
                or "is not activatable" in reason):
            raise MissingHelper("Install the OpenFlydigi host helper from Setup.")
        if any(text in reason.lower() for text in
               ("unknown method", "no such interface", "unknown interface", "no such method")):
            raise HelperError(info() if interface != NAME else UPDATE)
        raise HelperError(f"{reason} ({method})" if reason else f"Host helper call {method} failed.")
    return json.loads(proc.stdout)["data"] if proc.stdout.strip() else []


def info():
    version, owner = _call(NAME, "GetInfo")
    if version != VERSION:
        raise HelperError(f"Host helper API {version}, expected {VERSION}. {owner}")
    return owner


def detection():
    """Runtime state and legacy detector enablement, in that order."""
    return _call(INTERFACE, "GetGameDetection")


def set_detection(running):
    return _call(INTERFACE, "SetGameDetection", "b", str(bool(running)).lower(), timeout=20)[0]


def set_login(enabled):
    """Legacy v1 call. New helpers only support clearing old enablement."""
    return _call(INTERFACE, "SetStartAtLogin", "b", str(bool(enabled)).lower(), timeout=20)[0]


def sessions():
    try:
        relays, = _call(INTERFACE, "ListRelays")
    except MissingHelper:
        # A checkout can still run a standalone authenticated relay before
        # Setup is installed. Distrobox shares its records and PID namespace.
        if environment.is_flatpak():
            raise
        records = ds5_session.active_sessions()
    else:
        records = {uid: {key: variant["data"] for key, variant in fields.items()}
                   for uid, fields in relays.items()}
        # An installed v1 helper may know only the proxy. Use the attached
        # client's settings only when the locked local record matches it.
        if not environment.is_flatpak():
            for uid, record in records.items():
                if ("adjustable_triggers" in record or not record.get("usb")
                        or record.get("native") or not ds5_session.LEGACY.accepts(uid)):
                    continue
                local = ds5_session.current(uid)
                if (local.get("pid") == record.get("pid") and local.get("client_pid")
                        and record.get("client_pid", local["client_pid"]) == local["client_pid"]
                        and "adjustable_triggers" in local):
                    records[uid] = local
    return {uid: ds5_session.public_status(record) for uid, record in records.items()}


def stop_relay(selector):
    if not ds5_session.full_selector(selector):
        raise ValueError("Choose a full controller UUID (uid: followed by its hex digits).")
    try:
        return _call(INTERFACE, "StopRelay", "s", selector.lower())[0]
    except MissingHelper:
        from . import dsmode
        if environment.is_flatpak():
            raise
        return dsmode.stop_pad(selector)
