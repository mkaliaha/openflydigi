# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vader operations each open one verified native handle."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial

from flydigi import gpa6, identity, registry
from flydigi.application.restore import preview
from flydigi.domain.devices import Driver
from flydigi.drivers import vader5
from flydigi.storage.catalog import Catalog

from . import gpa6 as jobs, reports
from .gpa6_sessions import VaderSession
from .base import Task
from .executor import DeviceExecutor
from .requests import VaderRequest


def _operation(request):
    """Resolve auxiliary actions before opening a handle."""
    action = request.action
    if action in ("backup", "library-backup"):
        return jobs.Read()
    if action == "restore":
        review = request.preview
        if review is None or review.plan.before != request.baseline:
            raise ValueError("Restore destination or scope changed. Review the current profile.")
        return jobs.Restore(review)
    if action in ("record", "vibration"):
        if request.baseline is None or request.baseline.uid != request.uid:
            raise identity.WrongDevice("Reload the selected controller before continuing.")
        return jobs.Record(request.baseline.slot) if action == "record" else jobs.Vibration(request.baseline.slot)
    raise ValueError("Unknown Vader 5 Pro operation.")


def _backup(catalog, request, snapshot):
    slot = request.baseline.slot if request.baseline is not None else None
    if request.action == "library-backup":
        catalog.add(snapshot, expected_slot=slot, name=request.filename or None)
        return f"Added profile {snapshot.slot + 1} to the Vader library."
    catalog.export(request.filename, snapshot, full=True, expected_slot=slot)
    return f"Backed up profile {snapshot.slot + 1} and controller settings to {request.filename}."


@contextmanager
def handle_session(request, *, publish=None, ready=None, verify_global=False):
    """Lend a single restricted Vader handle for this request only."""
    if not request.path:
        raise ValueError("Missing selected Vader controller path.")
    with registry.open_pad(request.path) as ctrl:
        session = VaderSession(
            vader5.Gpa6Vader5(ctrl, request.uid), cancelled=request.cancelled,
            dispatched=request.dispatched, publish_recovery=publish, stop=request.stop,
            ready=ready, verify_global=verify_global)
        yield session


def editor_session(io, request, recovery):
    publish = None
    if request.mutates:
        action = "switch" if isinstance(request.operation, jobs.Switch) else "edit"
        publish = recovery.track(Catalog(request.driver).publisher(action))
    return handle_session(request, publish=publish, verify_global=request.uid in io._unverified_profiles)


def _vader_config(io, request):
    if request.cancelled.is_set() or io.stopping.is_set():
        return
    catalog = Catalog(Driver.VADER5)
    publish = None
    action = request.action
    result = None
    message = ""
    reload_required = False
    try:
        if action in ("preview", "library-preview"):
            if action == "preview":
                package = catalog.load_backup(request.filename)
            else:
                package = catalog.load_entry(request.filename)
            result = preview(package, request.baseline)
        else:
            operation = _operation(request)
            if request.mutates:
                io._require_verified_native(request.uid)
                publish = catalog.publisher(action)
            ready = partial(io.publish, reports.VaderRecordingReady(request))
            with handle_session(request, publish=publish, ready=ready) as session:
                if request.cancelled.is_set():
                    return
                reply = jobs.dispatch(jobs.NativeRequest(Driver.VADER5, request.uid, operation), session)
            if isinstance(reply, jobs.Effect):
                result = reply.steps
                if action == "vibration":
                    message = "Vibration test finished."
                elif result is None:
                    message = "Recording cancelled before capture started."
            else:
                result = reply.snapshot
                if isinstance(operation, jobs.Read):
                    if request.cancelled.is_set():
                        return
                    message = _backup(catalog, request, result)
                else:
                    message = "Restored to RAM. Read-back matched. Check playback on the controller."
    except FileExistsError:
        message = "That file already exists. Choose a new name."
    except Exception as exc:
        if action not in ("backup", "library-backup"):
            result = None
        reload_required = isinstance(exc, (gpa6.ReloadRequired, identity.WrongDevice))
        message = f"Vader 5 Pro {action} failed. {exc}"
    if publish is not None and publish.path is not None:
        message += f" Recovery copy at {publish.path}"
    return result, message, reload_required


@dataclass(frozen=True)
class ConfigureVader(Task):
    """One verified handle per live request. Never repeat a mutation."""
    request: VaderRequest
    needs_ready = False

    def cancel(self):
        if not (self.request.dispatched.is_set() or self.request.done.is_set()):
            self.request.cancelled.set()
            self.request.stop.set()

    def reject(self, publish):
        self.request.done.set()
        publish(reports.VaderConfigFinished(self.request, None, "", False))

    def run(self, io: DeviceExecutor):
        request = self.request
        try:
            outcome = _vader_config(io, request)
        finally:
            # Shutdown must also wait for a queued write or rollback if the
            # GUI can no longer process the queued result.
            request.done.set()
        # A detached request may have been cancelled before transmission.
        # Notify the model so it can retire the write without using its data.
        io.publish(reports.VaderConfigFinished(request, *(outcome or (None, "", False))))
