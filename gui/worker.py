# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""GUI owner of a single ordered HID queue. Only typed values cross threads."""
from __future__ import annotations

from itertools import count
from threading import Event
from PySide6.QtCore import QObject, QThread, Signal, Slot

from flydigi.domain.devices import Driver
from flydigi.domain.dock import DockSelection
from .jobs import controller, devices, dock, library, live, profiles, reports, vader
from .jobs.base import Completion, Job, Progress, Target, Task
from .jobs.queue import OrderedQueue


class DeviceWorker(QObject):
    """Adapt model requests on the GUI thread. Unthreaded instances run inline in tests."""

    submitted = Signal(object)
    drain = Signal()
    relay_sessions = Signal(object, str)
    info_changed = Signal(dict)          # battery, connection
    # Immutable native snapshot or legacy bytes (mapping and macro store).
    profile_loaded = Signal(int, object, str)  # raw slot, profile, title
    library_finished = Signal(list, str)
    library_restored = Signal(str, object)  # selector and verified full profile
    profile_write_finished = Signal(object, object, bool)  # request, result, reload required
    vibration_test_finished = Signal()
    vibration_applied = Signal(str, str)       # game name, sides applied
    transport_changed = Signal(dict)     # third-party flag + who holds the pad
    third_party_written = Signal(bool)   # did the takeover flag land
    versions_changed = Signal(dict)      # the seven firmware components
    settings_finished = Signal(object)   # SettingsReply, including failures
    screen_progress = Signal(int, int)
    screen_finished = Signal(bool)
    lighting_loaded = Signal(bytes, str, int)  # legacy lighting, UID, exact bank
    lighting_written = Signal(int, bool, bytes, str, int, object)  # plus verified shared commit
    lighting_write_failed = Signal(bytes, str, int)
    legacy_lighting_uncertain = Signal(str)  # UID of the affected controller
    macro_recording_ready = Signal(object)  # original request, after pairing the input reader
    macro_recorded = Signal(object, object, str)  # request, steps or None, error
    active_changed = Signal(int)
    native_status = Signal(object)  # GPA6 A1, passive observation only.
    legacy_status = Signal(int)  # Exact raw slot, passive observation only.
    switch_copy_finished = Signal(object, object)    # LegacySwitchCopy, SwitchCopy or None
    profile_reset_finished = Signal(object, object)  # LegacyReset, ResetResult or None
    devices_changed = Signal(list)       # every device attached, probed
    scan_finished = Signal()             # also unblock discovery after a failed scan
    vader_snapshot_finished = Signal(str, str)  # original UUID, result
    vader_config_finished = Signal(object, object, str, bool)  # request, config or recording, message, reload required
    vader_recording_ready = Signal(object)  # original request, after pairing the input reader
    vader_library_finished = Signal(list, str)
    pad_selected = Signal(str)           # earlier requests have finished
    pad_unavailable = Signal()           # the selected handle needs a fresh info read
    backend_changed = Signal(str, str)   # open controller's device code and UID
    apex6_lighting_loaded = Signal(bytes, str, int)
    current_profile_loaded = Signal(object, object)
    apex6_lighting_written = Signal(object, str)  # EditResult, UID
    apex6_profile_written = Signal(object, object)  # ProfileWrite, verified Snapshot
    apex6_profile_write_failed = Signal(object)    # original ProfileWrite
    apex6_reload_required = Signal(str, int)  # original UUID and requested slot
    profile_write_refused = Signal(str)  # stale request; the current pad is still connected
    profile_load_failed = Signal(int)
    dock_state = Signal(object, dict)
    dock_switch = Signal(object, bool)
    dock_progress = Signal(object, float)
    dock_finished = Signal(object, bool, object)
    dock_failed = Signal(object, str)
    dock_status = Signal(object, str)
    status = Signal(str)
    failed = Signal(str)

    @Slot()
    def refresh_info(self):
        self._submit(controller.ReadInfo(), self._pad)

    @Slot()
    def refresh_transport(self):
        self._submit(controller.ReadTransport(), self._pad)

    @Slot()
    def refresh_status(self):
        self._submit(controller.ReadStatus(), self._pad)

    @Slot()
    def poll_profile_status(self):
        # Never build up polls behind a slow read, recording or upload.
        if not any(job.target is self._pad and not isinstance(job.task, controller.ReadInfo)
                   for job in self._pending.values()):
            self.refresh_status()

    @Slot(str)
    def select_pad(self, selector):
        self._replace_pad(selector)
        self._submit(controller.SelectPad(selector), None)

    @Slot(bool)
    def set_third_party(self, enabled):
        self._submit(controller.ChangeTakeover(enabled), self._pad)

    @Slot(dict)
    def apply_vibration(self, game):
        self._submit(controller.ApplyBinding(controller.GameBinding.capture(game)), self._pad)

    @Slot(int)
    def apply_profile(self, cfg_id):
        self._submit(controller.ActivateProfile(cfg_id), self._pad)

    @Slot(object)
    def settings_job(self, request):
        self._submit(controller.ControllerSettings(request), self._pad)

    @Slot()
    def refresh_sessions(self):
        self._submit(devices.ScanRelays(), None)

    @Slot()
    def refresh_devices(self):
        self._submit(devices.ScanDevices(), None)

    @Slot(str, str, str)
    def export_vader_snapshot(self, path, uid, destination):
        self._submit(devices.SaveDiagnostics(path, uid, destination), None)

    def _submit_dock(self, task):
        if not self._dock.selector or task.request.selection is not self._dock_selection:
            task.reject(lambda report: report.notify(self))
            return
        self._submit(task, self._dock)

    @Slot(object)
    def load_dock(self, request):
        self._submit_dock(dock.ReadDock(request))

    @Slot(object)
    def set_dock_switch(self, request):
        self._submit_dock(dock.ChangeDockSwitch(request))

    @Slot(object, object)
    def write_dock_lighting(self, request, wanted):
        self._submit_dock(dock.WriteDockLighting(request, wanted))

    @Slot(int)
    def load_profile(self, cfg_id):
        self._submit(profiles.ReadProfile(cfg_id), self._pad)

    @Slot(object)
    def load_current_profile(self, request):
        if isinstance(request, profiles.ApexSwitch):
            self._submit(profiles.SwitchApexProfile(request), self._pad)
        else:
            self._submit(profiles.ReadCurrentProfile(request), self._pad)

    @Slot(object)
    def reset_profile(self, request):
        self._submit(profiles.ResetProfile(request), self._pad)

    @Slot(object)
    def copy_to_switch(self, request):
        self._submit(profiles.CopyToSwitch(request), self._pad)

    @Slot(object, object)
    def write_profile(self, request, reviewed):
        self._submit(profiles.WriteLegacyProfile(request, reviewed), self._pad)

    @Slot(object)
    def write_apex6_profile(self, request):
        self._submit(profiles.WriteApexProfile(request), self._pad)

    @Slot()
    def load_lighting(self, slot=-1):
        self._submit(profiles.ReadLighting(slot), self._pad)

    @Slot(bytes, bytes, bool, str, int, object)
    def write_lighting(self, blob, previous, save, uid, slot, reviewed):
        self._submit(profiles.WriteLegacyLighting(blob, previous, save, uid, slot, reviewed), self._pad)

    @Slot(bytes, bytes, bool, str, int, object)
    def write_apex6_lighting(self, blob, previous, save, uid, slot, reviewed):
        self._submit(profiles.WriteApexLighting(blob, previous, save, uid, slot, reviewed), self._pad)

    @Slot(object)
    def vader_library(self, request):
        self._submit(library.LocalLibrary(Driver.VADER5, request), None)

    @Slot(object)
    def profile_library(self, request):
        if request.action in ("backup", "restore"):
            self._submit(library.ApexLibrary(request), self._pad)
        else:
            self._submit(library.LocalLibrary(Driver.APEX6, request), None)

    @Slot(object)
    def vader_config(self, request):
        self._submit(vader.ConfigureVader(request), None)

    @Slot(str, int, object)
    def test_vibration(self, selector, slot, stop):
        self._submit(live.TestFeedback(selector, slot, stop), self._pad)

    @Slot(float, str, int, object)
    def record_macro(self, seconds, selector, slot, stop):
        self._submit(live.RecordMacro(seconds, selector, slot, stop), self._pad)

    @Slot(list, int, bool, str, str)
    def upload_screen(self, frames, interval, restore, selector, code):
        self._submit(live.UploadScreen(tuple(bytes(frame) for frame in frames), interval, restore, selector, code), self._pad)

    def __init__(self, thread=None):
        super().__init__()
        self._generation = count(1)
        self._sequence = count(1)
        self._pending: dict[int, Job] = {}
        self._stopping = Event()
        self._pad = Target("", next(self._generation))
        self._dock_selection = DockSelection("")
        self._dock = Target(self._dock_selection.selector, next(self._generation))
        self._pad.ready.set()
        self._queue = OrderedQueue(self._stopping)
        if thread is not None:
            self._queue.moveToThread(thread)
            self.drain.connect(self._queue.close)
        self.submitted.connect(self._queue.execute)
        self._queue.progress.connect(self._progress)
        self._queue.completed.connect(self._complete)

    @property
    def executor(self):
        """For hardware-free fixtures that supply a fake handle before submission."""
        return self._queue.io

    def _retire(self, owner: Target):
        owner.retired.set()
        for job in tuple(self._pending.values()):
            if job.target is not owner:
                continue
            job.task.cancel()
            if not job.task.drain_on_retirement:
                # Close pending state while it still belongs to this editor.
                # A late rejection by UID and bytes could otherwise settle a
                # second, identical submission from a newer generation.
                del self._pending[job.sequence]
                job.task.reject(lambda report: report.notify(self))

    def _replace_pad(self, selector):
        previous = self._pad
        self._pad = Target(selector, next(self._generation))
        self._retire(previous)

    @Slot(bool)
    def set_pad_ready(self, ready):
        if ready:
            if self._pad.offline.is_set():
                self._replace_pad(self._pad.selector)
            self._pad.ready.set()
        elif self._pad.ready.is_set():
            self._replace_pad(self._pad.selector)

    @Slot(object)
    def select_dock(self, selection: DockSelection):
        if selection is not self._dock_selection:
            previous = self._dock
            self._dock_selection = selection
            self._dock = Target(selection.selector, next(self._generation))
            self._retire(previous)

    def _submit(self, task: Task, owner: Target | None):
        job = Job(next(self._sequence), task, owner)
        if self._stopping.is_set() or not job.eligible():
            task.reject(lambda report: report.notify(self))
            return
        if isinstance(task, (profiles.ReadProfile, profiles.ReadLighting, profiles.ReadCurrentProfile,
                             profiles.WriteLegacyLighting, profiles.WriteApexLighting)):
            # These Qt properties have a single pending operation per
            # editor. Supersede by submission identity, even for equal bytes.
            for old in tuple(self._pending.values()):
                if old.target is owner and type(old.task) is type(task):
                    old.superseded.set()
                    del self._pending[old.sequence]
        self._pending[job.sequence] = job
        self.submitted.emit(job)

    def _owns_target(self, job: Job) -> bool:
        return (not self._stopping.is_set()
                and (job.target is None or not job.target.retired.is_set()))

    def _current(self, job: Job) -> bool:
        return self._pending.get(job.sequence) is job and self._owns_target(job)

    @Slot(object)
    def _progress(self, update: Progress):
        if self._current(update.job):
            update.report.notify(self)

    @Slot(object)
    def _complete(self, result: Completion):
        job = result.job
        if self._pending.get(job.sequence) is not job:
            return
        del self._pending[job.sequence]
        # Signal delivery can synchronously switch the selection or quit.
        # Finish bookkeeping once, then recheck before each notification.
        if not self._owns_target(job):
            if not self._stopping.is_set():
                job.task.reject(lambda report: report.notify(self))
            return
        offline = False
        for report in result.reports:
            if isinstance(report, reports.PadUnavailable):
                offline = True
                continue
            if not self._owns_target(job):
                # Resource owners end with a terminal report. If retirement
                # overtakes it, release the existing guard without applying
                # the stale observation to a replacement device.
                if job.task.drain_on_retirement and not self._stopping.is_set():
                    job.task.reject(lambda item: item.notify(self))
                return
            report.notify(self)
        if offline and self._owns_target(job):
            self.pad_unavailable.emit()

    def request_stop(self):
        self._stopping.set()
        self._pad.retired.set()
        self._dock.retired.set()
        for job in tuple(self._pending.values()):
            job.task.cancel()


class DeviceThread:
    """Retain the thread, queue and open handle until the active operation settles."""

    STOP_TIMEOUT_MS = 10_000

    def __init__(self):
        self.thread = QThread()
        self.worker = DeviceWorker(self.thread)
        self.thread.start()

    def stop(self):
        self.worker.request_stop()
        self.worker.drain.emit()
        if not self.thread.wait(self.STOP_TIMEOUT_MS):
            # A dispatched operation can still be verifying or rolling back.
            # Closing the descriptor or deleting its QThread here is unsafe.
            self.thread.wait()
        return True
