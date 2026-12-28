# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GUI-thread discovery, verified selection and device polling."""
from functools import partial

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from flydigi.application.screens import AfterUpload, panel_for

INFO_INTERVAL_MS = 30_000
SEARCH_INTERVAL_MS = 2_000
DEVICES_INTERVAL_MS = 10_000


class Selection(QObject):
    dispatchReady = Signal(bool)
    readyChanged = Signal()
    selectionChanged = Signal()
    resetEditors = Signal(str, str)
    reconnect = Signal()
    retired = Signal()
    requestInfo = Signal()
    requestProfileStatus = Signal()
    requestDevices = Signal()
    requestNodes = Signal()
    requestSettings = Signal()
    requestScreenUpload = Signal(list, int, bool, str, str)

    def __init__(self, devices, device, dock, settings, screen, vader5, xhaptics):
        super().__init__()
        self._devices = devices
        self._device = device
        self._dock = dock
        self._deferred_dock = ""
        devices.dockSelected.connect(self.select_dock)
        self._settings = settings
        self._screen = screen
        self._vader5 = vader5
        self.controllers = ()
        self._xhaptics = xhaptics
        self.attached = False
        self.generation = 0
        self.info_timer = QTimer(self)
        self.info_timer.timeout.connect(self.poll_pad)
        self.devices_timer = QTimer(self)
        self.devices_timer.setInterval(DEVICES_INTERVAL_MS)
        self.devices_timer.timeout.connect(self.scan_devices)
        self.nodes_timer = QTimer(self)
        self.nodes_timer.setInterval(SEARCH_INTERVAL_MS)
        self.nodes_timer.timeout.connect(self.check_nodes)
        self._devices.refreshRequested.connect(partial(self.scan_devices, explicit=True))
        self.scan_pending = False
        self._scan_again = False
        self._scan_target = None
        self.polling = False
        self._active = True
        self._resume_info = False
        # Our own copy, because `connectedChanged` is not an edge: both
        # `infoReceived` and `failed` emit it unconditionally so that `summary`
        # re-evaluates, which makes it "the pad reported in" rather than "the
        # pad's connectedness moved".
        self._was_connected = False
        self.ready = False
        self.requested_pad = ""
        self.pending_selections = 0
        self.backend_key = None
        vader5.targetChanged.connect(self.vader_target_changed)
        device.connectedChanged.connect(self.connection_changed)
        settings.screenObserved.connect(screen.statusReceived)
        settings.transportObserved.connect(device.transportReceived)
        settings.failed.connect(self.settings_failed)

    def connect_worker(self, worker):
        self.attached = True
        worker.set_pad_ready(self.ready)
        self.requestProfileStatus.connect(worker.poll_profile_status)
        self.requestNodes.connect(worker.check_nodes)
        self.dispatchReady.connect(worker.set_pad_ready)
        self._device.thirdPartyRequested.connect(worker.set_third_party)
        self._screen.uploadRequested.connect(self.screen_upload_starting)
        self._screen.settingRequested.connect(self._settings.setScreenSetting)
        worker.scan_finished.connect(self.scan_finished)
        self._devices.snapshotRequested.connect(worker.export_vader_snapshot)
        worker.vader_snapshot_finished.connect(self._devices.snapshotFinished)
        self._devices.padSelected.connect(self.pad_requested)
        self._devices.padSelected.connect(lambda selector: worker.select_pad(selector, self._devices.selected_target()))
        worker.pad_selected.connect(self.pad_selected)
        worker.backend_changed.connect(self.backend_changed)
        worker.pad_unavailable.connect(self.pad_unavailable)
        worker.info_changed.connect(self.info_received)
        worker.failed.connect(self._device.failed)
        worker.transport_changed.connect(self._device.transportReceived)
        worker.third_party_written.connect(self._device.thirdPartyFinished)
        worker.versions_changed.connect(self._device.versionsReceived)
        worker.screen_progress.connect(self._screen.progressReceived)
        worker.screen_finished.connect(self.screen_finished)
        worker.devices_changed.connect(self._devices.devicesReceived)

    def selected_pad(self):
        return self.requested_pad if self.ready else ""

    def stop(self):
        self.attached = False
        self.polling = False
        self.info_timer.stop()
        self.devices_timer.stop()
        self.nodes_timer.stop()
        self.set_ready(False)

    @Slot()
    def beginPolling(self):
        """Start watching the pad, which is also how the first read happens.

        Separate from `start` for the same reason `start` is separate from the
        constructor: a test builds the graph, puts a fake pad behind the worker,
        and only then lets anything be asked of a real one.

        There is no startup read apart from this. Asking for the info and
        letting the answer drive the rest means a pad that was there all along
        and a pad plugged in later come down one path -- the path that gets
        exercised on every launch, rather than one that only runs when something
        has gone missing and so is the first thing to rot.
        """
        self.polling = True
        self.resume_discovery(refresh=True)

    @Slot(bool)
    def setWindowActive(self, active):
        """Watch for removals without querying controllers while a game has focus."""
        if self._active == active:
            return
        if active and self.nodes_timer.isActive():
            # A brief unplug can recreate the same path between timer ticks.
            # Retire the old handle before probing the returning controller.
            self.check_nodes()
        self._active = active
        if self.polling:
            self._resume_info = active
            self.resume_discovery()

    def resume_discovery(self, *, refresh=False):
        if not self._active:
            self.info_timer.stop()
            self.devices_timer.stop()
            self._scan_again = False
            if not self._screen.busy:
                self.nodes_timer.start()
            return
        self.nodes_timer.stop()
        if self._screen.busy:
            return
        self.resume_polling()
        self.devices_timer.start()
        if refresh or self._resume_info:
            self._devices.refresh()

    def check_nodes(self):
        if self.attached and not self._active and not self.scan_pending and not self._screen.busy:
            self.scan_pending = True
            self.requestNodes.emit()

    def select_dock(self, selector):
        # A missing dock keeps its editor but loses all pending requests.
        self._deferred_dock = selector if not self._active or self._resume_info else ""
        self._dock.setSelector("" if self._deferred_dock else selector, wanted=self._devices.dock)

    def scan_devices(self, *, explicit=False):
        # A legacy timeout followed by a GPA6 receiver probe can take
        # longer than the search interval. Both timers share one request.
        # Keep a manual refresh made during a scan so it sees new hotplugs.
        if not self.attached or not self._active:
            return
        if self.scan_pending:
            if explicit:
                self._scan_again = True
            return
        self.scan_pending = True
        # A manual scan or resume also verifies an unchanged receiver. If
        # discovery moves the target, targetChanged already starts a read.
        self._scan_target = self._devices.selected_target() if explicit else None
        self.requestDevices.emit()

    @Slot()
    def scan_finished(self):
        self.scan_pending = False
        before, self._scan_target = self._scan_target, None
        if not self._active:
            return
        if self._scan_again:
            self._scan_again = False
            self.scan_devices(explicit=True)
            return
        # Reconcile the picker first. The old handle may have gone away or
        # been taken by playback. New selections request their own info.
        if self._resume_info:
            self._resume_info = False
            if self._deferred_dock:
                self.select_dock(self._deferred_dock)
            if self.requested_pad and not self.pending_selections:
                self.poll_pad()
        # A dock read can see an unplug and replug between two identical
        # snapshots. Reopen only the still-selected, unambiguous dock.
        if not self._dock.selector and self._devices.available_dock:
            self.select_dock(self._devices.available_dock)
        if before and before == self._devices.selected_target():
            self.poll_profile(full=True)

    def vader_target_changed(self):
        if self._vader5.available:
            self._device.clearFailure()
        if self.polling:
            self.resume_polling()

    def poll_pad(self, *, explicit=False):
        if not self._active or self.pending_selections or self._xhaptics.running:
            return
        if self.requested_pad:
            self.requestInfo.emit()
            # A cached GPA6 handle includes the active slot in its info poll.
            if explicit or not self.active_controller():
                self.poll_profile(full=explicit)
        elif self.active_controller():
            self.poll_profile(full=explicit)
        else:
            self.scan_devices(explicit=explicit)

    def active_controller(self):
        return next((controller for controller in self.controllers if controller.connected), None)

    def poll_profile(self, *, full=False):
        # GPA6 editors both start with A1. Only a change or an outstanding
        # verification needs a full read of the active slot.
        if (not self.polling or not self._active or self.pending_selections
                or self._devices.currentIsDock or self._screen.busy or self._xhaptics.running):
            return
        owner = self.active_controller()
        if owner is not None:
            owner.revalidate(slot_only=not full)
        elif self.ready and self.backend_key and not full:
            self.requestProfileStatus.emit()

    def resume_polling(self):
        """(Re)start the info poll at whichever interval the state calls for.

        Never while a screen upload is running: the pad spends minutes bridging
        to its screen chip, and a poll landing in the middle of that would at
        best contend with the upload for the node and at worst bury its own
        progress under a failure every two seconds. The upload's end calls this
        again.

        """
        if self._screen.busy or not self._active:
            return
        connected = self._device.connected or self._vader5.available
        self.info_timer.start(INFO_INTERVAL_MS if connected else SEARCH_INTERVAL_MS)

    def connection_changed(self):
        """Hunt for the pad while it is gone, and read it whole when it returns.

        The poll only ever asked for device info, so a pad that arrived after
        startup got a header saying "Apex 5" over pages that had never been
        filled -- no active profile, no lighting, no device settings, nothing
        until someone pressed Reload. Coming back is precisely the moment when
        everything is worth re-reading; unsaved edits are what it must not cost.
        """
        connected = self._device.connected
        if connected == self._was_connected:
            return
        self._was_connected = connected
        if self.polling:
            self.resume_polling()
        if connected and (self.polling or self.requested_pad):
            self.reconnect.emit()

    @property
    def switching(self):
        """The picker already names a different pad, but its predecessor's
        editors must wait for the worker to drain any outstanding replies.
        An unplug keeps the same selected UUID and its existing draft.
        """
        return bool(self.pending_selections and self.backend_key
                    and self._devices.pad != f"uid:{self.backend_key[1]}")

    def set_ready(self, ready):
        if not ready:
            self._settings.retire()
        if ready == self.ready:
            return
        self.ready = ready
        self.dispatchReady.emit(ready)
        if not ready:
            self.generation += 1
            self.retired.emit()
        self.readyChanged.emit()

    @Slot()
    def pad_unavailable(self):
        self.set_ready(False)
        # A missing hidraw node is an offline transition even when no
        # failure banner follows. Resume discovery on the short interval.
        self._device.connected = False

    @Slot(str)
    def pad_requested(self, selector):
        self.generation += 1
        # Both GPA6 editors own a selected handle. Only the main device
        # model requests separate telemetry and publishes legacy readiness.
        target = self._devices.selected_target()
        self.requested_pad = selector if target and target.driver.uses_device_info else ""
        self.pending_selections += 1
        self.set_ready(False)
        self.selectionChanged.emit()
        self._device.connected = False

    @Slot(str)
    def pad_selected(self, selector):
        # Worker replies are ordered. Wait for every queued switch, even if
        # the picker has gone A -> B -> A before the first reply arrived.
        self.pending_selections -= 1
        if self.pending_selections:
            return
        # All replies for the previous handle have arrived. Keep its drafts
        # across an unplug, but clear them when the picker wants another pad,
        # even if that pad subsequently fails to open.
        if self.backend_key and self._devices.pad != f"uid:{self.backend_key[1]}":
            self.backend_key = None
            self.resetEditors.emit(self._devices.currentCode, "")
        self.selectionChanged.emit()
        if self.requested_pad and self._active:
            self.requestInfo.emit()
        elif self._vader5.available:
            # The worker may have reported an old handle's failure while
            # draining its queue, after the new controller was selected.
            self._device.clearFailure()

    @Slot(dict)
    def info_received(self, info):
        if (not self.attached or self.pending_selections
                or (self.polling and not self.requested_pad)):
            return
        if self.backend_key:
            self._settings.bind(*self.backend_key)
        self.set_ready(True)
        self._screen.infoReceived(info)
        self._device.infoReceived(info)

    def backend_changed(self, code, uid):
        if self.polling and self.requested_pad != f"uid:{uid}":
            return
        key = (code, uid)
        if self.backend_key == key:
            return
        self.backend_key = key
        self.resetEditors.emit(code, uid)
        if not self.polling and not self.requested_pad:
            # Standalone pages can request a reload before the first handle opens.
            self.requestSettings.emit()

    def screen_upload_starting(self, frames, interval, restore):
        if not self.backend_key:
            self._screen.uploadFinished(False)
            self._device.error = "Select a controller before uploading."
            return
        code, uid = self.backend_key
        self.info_timer.stop()
        self.devices_timer.stop()
        self.nodes_timer.stop()
        self.requestScreenUpload.emit(frames, interval, restore, f"uid:{uid}", code)

    def settings_failed(self, message, disconnected):
        if disconnected:
            self.pad_unavailable()
            self._device.failed(message)
        else:
            self._device.error = message

    def screen_finished(self, ok):
        """Let the info poll resume, and re-read the screen state.

        The poll is stopped for the upload rather than left to fail: the pad is
        busy bridging to its screen chip for minutes, and a 30-second `Get info`
        landing in the middle would report a healthy pad as broken.
        """
        self._screen.uploadFinished(ok)
        if self.polling:
            self.resume_discovery()
        if (ok and self.backend_key
                and panel_for(self.backend_key[0]).after_upload is AfterUpload.REFRESH_SETTINGS):
            self.requestSettings.emit()

    @Slot()
    def refreshSettings(self):
        """A standalone page can have a bound handle before its first info reply.

        With discovery running, wait for the selected handle. Its connection
        callback already requests settings when the device becomes available.
        """
        owner = self.active_controller()
        if owner is not None and owner.loaded:
            owner.settings.refresh()
        elif self.ready or (not self.polling and self.backend_key):
            self.requestSettings.emit()
