# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Passive discovery and independent diagnostic exports."""
from __future__ import annotations

from dataclasses import dataclass
from flydigi import ds5_session, host_client
from flydigi.drivers import vader5
from flydigi.runtime import inventory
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
    nodes_only: bool = False

    def run(self, io: DeviceExecutor):
        try:
            if self.nodes_only:
                remaining = io.nodes.removals()
                if remaining is not None:
                    io.publish(reports.DevicesChanged(remaining))
                return
            ScanRelays().run(io)
            entries = ds5_session.discover(io._sessions, helper_error=io._session_error)
            io.nodes = inventory.NodeWatch(entries)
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
