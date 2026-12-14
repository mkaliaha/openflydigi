# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Passive discovery and independent diagnostic exports."""
from __future__ import annotations

from dataclasses import dataclass
from flydigi import ds5_session, host_client, registry
from flydigi.drivers import vader5
from flydigi.storage import packages

from . import reports
from .base import Task
from .executor import DeviceExecutor


@dataclass(frozen=True)
class ScanRelays(Task):
    needs_ready = False

    def run(self, io: DeviceExecutor):
        try:
            io._sessions = host_client.sessions()
            io._session_error = ""
        except host_client.HelperError as exc:
            io._session_error = str(exc)
        io.publish(reports.RelaySessions(io._sessions, io._session_error))


@dataclass(frozen=True)
class ScanDevices(Task):
    """Probe the whole bus and hand the result to the picker.

    On this thread because it is one exchange per device -- three, since it
    asks for uids and nicknames as well -- and the picker needs those: a
    selector may be a nickname, and two identical pads are told apart by
    nothing else.

    Never routed through `_attempt`. There is no handle to go stale, and a
    retry would double the traffic on a bus that is being polled anyway. A
    device that will not answer comes back as an entry saying so, which is
    what the list should show.
    """
    needs_ready = False

    def run(self, io: DeviceExecutor):
        try:
            ScanRelays().run(io)
            sessions = io._sessions
            playback = ds5_session.playback_sessions()
            entries = registry.list_devices(deep=True, skip_busy=bool(sessions or playback or io._session_error))
            # The launcher holds the HID claim. Keep a read-only row for Stop
            # and Auto, without authorizing editor writes to a recycled node.
            for key, owner in playback.items():
                entry = next((e for e in entries if registry.key(e) == key or
                              (not e.get("uid") and e["path"] == owner["path"])), None)
                if entry is None:
                    continue
                entry.update(uid=key[4:], code="k6", dialect="gpa6", model=entry.get("model") or "Apex 6",
                             features=owner.get("features", {}), playback=owner, relay_only=True,
                             error="xHaptics active")
            # A native relay owns the vendor interface for its whole grip
            # session. Keep it selectable for Stop, including after app restart.
            for key, session in sessions.items():
                info = session.get("pad", {})
                match = next((e for e in entries if registry.key(e) == key), None)
                if match is not None:
                    if session["native"] or session.get("hide_physical"):
                        match["relay_only"] = True
                    continue
                # An exclusive grip session can leave only an unidentified
                # node in this scan. The relay row can stop emulation, never
                # grant access to settings on a potentially reused path.
                match = next((e for e in entries if not e.get("uid")
                              and e["path"] == info.get("path")), None)
                if match is None:
                    match = {}
                    entries.append(match)
                match.update(kind="pad", uid=key[4:], path=info.get("path") or key,
                             code=info.get("code") or ("k6" if session["native"] else ""),
                             nickname=info.get("nickname"), model=info.get("model") or "DualSense relay",
                             error="DualSense emulation active", relay_only=True)
        except OSError as exc:
            io.publish(reports.Failed(f"looking for devices: {exc}"))
        else:
            io.publish(reports.DevicesChanged(entries))
        finally:
            io.publish(reports.ScanFinished())


@dataclass(frozen=True)
class SaveDiagnostics(Task):
    """Use a separate, verified handle without changing the open editor."""
    path: str
    uid: str
    destination: str
    needs_ready = False

    def run(self, io: DeviceExecutor):
        path, uid, destination = self.path, self.uid, self.destination
        try:
            data = vader5.snapshot_at(path, expected_uid=uid)
            packages.publish(destination, data)
            message = f"Saved profile {data['active_slot'] + 1} diagnostics to {destination}."
        except FileExistsError:
            message = "That file already exists. Choose a new name."
        except Exception as exc:
            message = f"Could not save the diagnostic snapshot. {exc}"
        io.publish(reports.VaderSnapshotFinished(uid, message))
