# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Owns the models and the device thread, and wires them together.

This is what used to be `MainWindow.__init__` minus the widgets. Keeping it
apart from `main.py` means the whole application graph can be built and driven
in a test without a QML engine, a window or a display.

QML constructs this, as the `App` singleton of the Apex5 module -- which is why
opening the device is a separate `start()` rather than something `__init__`
does. A test needs a window in between: build the graph, put a fake pad behind
the worker, and only then let it talk to anything.

**Scope is every Flydigi device attached, not "the pad".** `devices` is the list
behind the picker; `device` and the pages under it are whichever pad is chosen,
and `dock` is whichever charging dock is. Two selections, because a pad and a
dock are not alternatives -- see `gui/models/devices.py`.
"""
from functools import partial
from threading import Event

from PySide6.QtCore import Property, QObject, QThread, QTimer, Signal, Slot
from PySide6.QtQml import QmlElement, QmlSingleton

from flydigi import games
from flydigi.application.legacy_profiles import Destination
from flydigi.codecs import legacy

from .models import (DeviceModel, DevicesModel, DockModel, DsModeModel,
                     GameFilterModel, GameListModel, LightingModel,
                     ProfileLibraryModel, ProfileModel, ScreenModel, SettingsModel, SetupModel,
                     Vader5Model, XHapticsModel)
from .worker import DeviceThread
from .models.macros import RECORD_SECONDS

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1

PROFILE_COUNT = 4
# Two intervals for the same poll, because it does two different jobs. Against a
# connected pad it is watching battery and charge, which move slowly and cost an
# exchange to ask about. Against a missing one it is *looking* for the pad -- and
# a pad that has gone to sleep has left the USB bus entirely, so "missing" is the
# ordinary state of a pad nobody is holding rather than a fault. Waiting thirty
# seconds to notice one that was just woken reads as never noticing it.
INFO_INTERVAL_MS = 30_000
SEARCH_INTERVAL_MS = 2_000
# How often the whole bus is re-enumerated, as opposed to the selected pad being
# asked how it is. Slower than either, and for a different reason: this is three
# exchanges with *every* attached device, so it is a hotplug check rather than a
# poll. The pad's own info poll is what notices the selected pad coming and
# going, and it runs every two seconds while one is missing.
DEVICES_INTERVAL_MS = 10_000


class FetchThread(QThread):
    """Downloading the game list blocks; keep it off the UI thread.

    Its own thread rather than the device worker's: that one is busy with
    blocking HID traffic, and a slow download would sit behind a config read.
    """

    done = Signal(object, str)

    def run(self):
        try:
            self.done.emit(games.fetch_gamelist(), "")
        except Exception as exc:              # network, JSON, permissions
            self.done.emit(None, str(exc))


@QmlElement
@QmlSingleton
class App(QObject):
    """The application graph: models, worker thread, and the wiring between."""

    # Requests go to the worker as signals, never as direct calls: calling a
    # slot on an object living in another thread just runs it on this one,
    # which would put blocking HID traffic back on the UI thread.
    requestInfo = Signal()
    requestDevices = Signal()
    requestStatus = Signal()
    requestRelaySessions = Signal()
    requestLighting = Signal()
    requestTransport = Signal()
    requestScreenUpload = Signal(list, int, bool, str, str)
    requestSettings = Signal()
    requestVibration = Signal(dict)
    requestVibrationTest = Signal(str, object)
    vibrationTestChanged = Signal()
    requestMacroRecording = Signal(float, str, object)
    macroRecordingChanged = Signal()
    fetchingChanged = Signal()
    padReadyChanged = Signal()
    padSelectionChanged = Signal()
    dsModeChanged = Signal()
    confirmPadRequested = Signal(str, bool)
    confirmTrayQuitRequested = Signal()
    trayQuitConfirmed = Signal(int)
    draftRevisionChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None
        self._fetch = None
        self._vibration_stop = None
        self._macro_stop = None
        self._macro_recipient = None
        self._macro_ready = False
        # Game rules and the daemon controller share one preferences file.
        # Saving either must retain the latest changes to the other.
        self._games = GameListModel(self)
        self._devices = DevicesModel(self, settings=self._games.prefs())
        self._vader5 = Vader5Model(self._devices)
        self._dock = DockModel(self)
        self._device = DeviceModel(self)
        self._profile = ProfileModel(self)
        self._library = ProfileLibraryModel(self)
        self._lighting = LightingModel(self)
        self._draft_revision = 0
        self._devices.padChanged.connect(self._draft_changed)
        self._vader5.changed.connect(self._draft_changed)
        self._profile.editsChanged.connect(self._draft_changed)
        self._profile.loadedChanged.connect(self._draft_changed)
        self._lighting.dirtyChanged.connect(self._draft_changed)
        self._reset_lighting = None
        self._reviewed_lighting_reload = False
        self._profile.resetRequested.connect(self._review_reset_lighting)
        self._lighting.dirtyChanged.connect(self._lighting_edited)
        self._games_view = GameFilterModel(self._games, self)
        self._screen = ScreenModel(self)
        self._settings = SettingsModel(self)
        self._setup = SetupModel(self)
        self._xhaptics = XHapticsModel(self)
        self._xhaptics.refreshDevices.connect(self._devices.refresh)
        self._xhaptics.playbackChanged.connect(self._select_relay)
        self._dsmodels = {}
        self._sessions = {}
        self._session_error = ""
        self._session_request = False
        self._dsmode = self._relay_model("", False)
        # A failed setup action is the same kind of news as a failed device
        # one, so it goes to the same inline message rather than a second
        # channel the user has to learn to look at.
        self._setup.failed.connect(self._setup_failed)
        self._devices.preferenceFailed.connect(self._setup_failed)
        self._games.preferenceFailed.connect(self._setup_failed)
        self._devices.preferencesSaved.connect(self._games.refresh)
        self._games.preferencesSaved.connect(self._devices.refreshDaemonPads)
        # A macro the pad cannot hold, or a recording that caught nothing, is
        # the same kind of news -- it goes to the same banner.
        self._profile.macros.refused.connect(self._setup_failed)
        self._profile.saveRefused.connect(self._setup_failed)
        self._profile.restoreFailed.connect(self._setup_failed)
        self._profile.macros.recordRequested.connect(self._record_legacy_macro)

        self._profile.setSlotCount(PROFILE_COUNT)
        self._games.load()

        # The picker feeding the worker, and the worker feeding it back. The
        # dock model asks for its own reads, because which dock it is showing
        # is its own state and nothing else needs to know.
        #
        # The pad's re-read is deliberately *not* hung off the picker's signal:
        # see `worker.select_pad`. It is hung off the worker's reply, in
        # `start()`, so the reads are queued behind a switch that has happened.
        self._devices.dockSelected.connect(self._dock.setSelector)

        self._info_timer = QTimer(self)
        self._info_timer.timeout.connect(self._poll_pad)
        self._devices_timer = QTimer(self)
        self._devices_timer.setInterval(DEVICES_INTERVAL_MS)
        self._devices_timer.timeout.connect(self._scan_devices)
        self._devices.refreshRequested.connect(partial(self._scan_devices, explicit=True))
        self._scan_pending = False
        self._scan_again = False
        self._scan_vader = None
        self._polling = False
        self._window_visible = True
        # Our own copy, because `connectedChanged` is not an edge: both
        # `infoReceived` and `failed` emit it unconditionally so that `summary`
        # re-evaluates, which makes it "the pad reported in" rather than "the
        # pad's connectedness moved".
        self._was_connected = False
        self._pad_ready = False
        self._requested_pad = ""
        self._pending_selections = 0
        self._pad_actions = ()
        self._backend_key = None
        self._lighting_profile = -1
        self._native_refresh_pending = None
        self._devices.relayTargetChanged.connect(self._select_relay)
        self._vader5.targetChanged.connect(self._vader_target_changed)
        self.padReadyChanged.connect(self._select_relay)
        self._device.connectedChanged.connect(self._connection_changed)
        self._profile.cfgIdChanged.connect(self._guard_lighting)
        self._profile.writingChanged.connect(self._guard_lighting)
        self._profile.cfgIdChanged.connect(self._profile_loading)
        self._profile.loadedChanged.connect(self._cancel_macro_recording)

    # -- lifecycle ---------------------------------------------------------

    @Slot()
    @Slot(bool)
    def start(self, poll=True):
        """Open the device and wire the worker up. Idempotent.

        Called from QML once the window is up. A test calls it first, with
        `poll=False`, so it can swap in a fake pad before anything is asked of
        the real one -- the second call from QML then does nothing.
        """
        if self.thread is not None:
            return
        self.thread = DeviceThread()
        worker = self.thread.worker

        # -- requests out ---------------------------------------------------
        self._library.requested.connect(worker.profile_library)
        worker.library_finished.connect(self._library.finished)
        worker.library_restored.connect(self._library_restored)
        self.requestRelaySessions.connect(worker.refresh_sessions)
        worker.relay_sessions.connect(self._relay_sessions)
        self.requestInfo.connect(worker.refresh_info)
        self.requestStatus.connect(worker.refresh_status)
        self.requestLighting.connect(worker.load_lighting)
        self.requestTransport.connect(worker.refresh_transport)
        self.requestScreenUpload.connect(worker.upload_screen)
        self.requestVibrationTest.connect(worker.test_vibration)
        self.requestMacroRecording.connect(worker.record_macro)
        worker.vibration_test_finished.connect(self._vibration_test_finished)
        self.requestSettings.connect(self._settings.refresh)
        self._settings.readRequested.connect(worker.settings_job)
        # Connect these only while info from the chosen handle is on screen.
        # Loading a profile belongs here too: it can change the running slot.
        self._pad_actions = (
            (self._device.thirdPartyRequested, worker.set_third_party),
            (self.requestVibration, worker.apply_vibration),
            (self._profile.loadRequested, worker.load_profile),
            (self._profile.loadCurrentRequested, worker.load_current_profile),
            (self._profile.writeRequested, worker.write_profile),
            (self._profile.apex6WriteRequested, worker.write_apex6_profile),
            (self._profile.resetRequested, worker.reset_profile),
            (self._profile.switchCopyRequested, worker.copy_to_switch),
            (self._lighting.writeRequested, worker.write_lighting),
            (self._lighting.apex6WriteRequested, worker.write_apex6_lighting),
            (self._settings.writeRequested, worker.settings_job),
            (self._screen.uploadRequested, self._screen_upload_starting),
            (self._screen.settingRequested, self._settings.setScreenSetting),
        )
        self.requestDevices.connect(worker.refresh_devices)
        worker.scan_finished.connect(self._scan_finished)
        self._devices.snapshotRequested.connect(worker.export_vader_snapshot)
        worker.vader_snapshot_finished.connect(self._devices.snapshotFinished)
        self._vader5.library.requested.connect(worker.vader_library)
        worker.vader_library_finished.connect(self._vader5.library.finished)
        self._vader5.requested.connect(worker.vader_config)
        worker.vader_recording_ready.connect(self._vader5.recordingReady)
        worker.vader_config_finished.connect(self._vader5.finished)
        self._devices.padSelected.connect(self._pad_requested)
        self._devices.padSelected.connect(worker.select_pad)
        worker.pad_selected.connect(self._pad_selected)
        worker.backend_changed.connect(self._backend_changed)
        worker.pad_unavailable.connect(self._pad_unavailable)
        self._dock.refreshRequested.connect(worker.load_dock)
        self._dock.switchRequested.connect(worker.set_dock_switch)
        self._dock.lightingRequested.connect(worker.write_dock_lighting)

        # -- replies in -----------------------------------------------------
        worker.info_changed.connect(self._info_received)
        worker.failed.connect(self._device.failed)
        worker.status.connect(self._status)
        worker.active_changed.connect(self._active_changed)
        worker.profile_loaded.connect(self._profile.profileLoaded)
        worker.apex6_current_profile_loaded.connect(self._current_profile_loaded)
        worker.profile_load_failed.connect(self._profile.loadFailed)
        worker.profile_reset_finished.connect(self._profile_reset_finished)
        worker.switch_copy_finished.connect(self._switch_copy_finished)
        worker.profile_write_finished.connect(self._profile_write_finished)
        worker.apex6_profile_written.connect(self._apex6_profile_written)
        worker.apex6_profile_write_failed.connect(self._profile.apex6WriteFailed)
        worker.apex6_reload_required.connect(self._apex6_reload_required)
        worker.profile_write_refused.connect(self._setup_failed)
        worker.macro_recording_ready.connect(self._macro_recording_ready)
        worker.macro_recorded.connect(self._macro_recorded)
        worker.transport_changed.connect(self._device.transportReceived)
        worker.third_party_written.connect(self._device.thirdPartyFinished)
        worker.versions_changed.connect(self._device.versionsReceived)
        worker.lighting_loaded.connect(self._legacy_lighting_loaded)
        worker.lighting_written.connect(self._lighting_written)
        worker.lighting_write_failed.connect(self._lighting.writeFailed)
        worker.legacy_lighting_uncertain.connect(self._legacy_lighting_uncertain)
        worker.apex6_lighting_loaded.connect(self._apex6_lighting_loaded)
        worker.apex6_lighting_written.connect(self._apex6_lighting_written)
        worker.vibration_applied.connect(self._vibration_applied)
        worker.settings_finished.connect(self._settings.finished)
        self._settings.observed.connect(self._settings_observed)
        self._settings.failed.connect(self._settings_failed)
        self._settings.status.connect(self._status)
        worker.screen_progress.connect(self._screen.progressReceived)
        worker.screen_finished.connect(self._screen_finished)
        worker.devices_changed.connect(self._devices.devicesReceived)
        worker.dock_state.connect(self._dock.readFinished)
        worker.dock_failed.connect(self._dock.failed)
        worker.dock_status.connect(self._dock.reportStatus)
        self._dock.status.connect(self._status)
        worker.dock_switch.connect(self._dock.switchFinished)
        worker.dock_progress.connect(self._dock.progressReceived)
        worker.dock_finished.connect(self._dock.writeFinished)

        if poll:
            self.beginPolling()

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
        self._polling = True
        self._resume_polling()
        # Discovery restores or adopts a UUID. Its worker acknowledgement
        # triggers the first info read, including on a single-pad bus.
        if self._window_visible:
            self._devices_timer.start()
            self._devices.refreshRequested.emit()

    @Slot(bool)
    def setWindowVisible(self, visible):
        """Pause background HID discovery without stopping tray services."""
        if self._window_visible == visible:
            return
        self._window_visible = visible
        if not visible:
            self._info_timer.stop()
            self._devices_timer.stop()
        elif self._polling and not self._screen.busy:
            self._resume_polling()
            self._devices_timer.start()
            self._devices.refresh()
            if self._requested_pad:
                self._poll_pad()

    def _scan_devices(self, *, explicit=False):
        # A legacy timeout followed by a native receiver probe can take
        # longer than the search interval. Both timers share one request.
        # Keep a manual refresh made during a scan so it sees new hotplugs.
        if self.thread is None:
            return
        if self._scan_pending:
            if explicit:
                self._scan_again = True
            return
        self._scan_pending = True
        # A manual scan or resume also verifies an unchanged receiver. If
        # discovery moves the target, targetChanged already starts a read.
        self._scan_vader = self._devices.vader5_target() if explicit else None
        self.requestDevices.emit()

    @Slot()
    def _scan_finished(self):
        self._scan_pending = False
        if self._scan_again:
            self._scan_again = False
            self._scan_devices(explicit=True)
        elif (self._scan_vader and self._scan_vader == self._devices.vader5_target()
              and self._window_visible and self._polling):
            self._vader5.revalidate()

    def _vader_target_changed(self):
        if self._vader5.available:
            self._device.clearFailure()
        if self._polling:
            self._resume_polling()

    def _poll_pad(self, *, explicit=False):
        if self._pending_selections or self._xhaptics.running:
            return
        if self._vader5.available:
            self._vader5.revalidate(slot_only=not explicit)
        elif self._requested_pad:
            self.requestInfo.emit()
        else:
            self._scan_devices(explicit=explicit)

    @Slot()
    def shutdown(self):
        self._settings.retire()
        self._xhaptics.shutdown()
        self.stopVibrationTest()
        self._cancel_macro_recording()
        if self.thread is not None:
            self._vader5.shutdown()
        if self._polling:
            self._polling = False
            self._info_timer.stop()
            self._devices_timer.stop()
        # Same reason as the fetch thread below: a running QThread that loses
        # its last reference is a qFatal, and installing rules can be sitting
        # on an authentication prompt when someone closes the window.
        self._setup.wait(5000)
        # The relay is deliberately not stopped: it is a device the system has
        # now, and closing this window is no reason to take a pad away from a
        # game. Only the model's own short-lived thread is waited for.
        for model in self._dsmodels.values():
            # Includes the D-Bus deadline and the standalone relay grace period.
            model.wait(15000)
        # The picture encode, for the same reason. It is the one most likely to
        # be running when a window closes -- it starts on every crop gesture --
        # and this is the path that has to stop it, not `aboutToQuit`: nothing
        # here quits Qt, and `tests/qml_harness.py` and `tests/test_shell.py`
        # both bring the app down through this call and nothing else.
        self._screen.wait(5000)
        if self._fetch is not None:
            # The network timeout can exceed the old five-second wait. During
            # shutdown Qt may no longer deliver finished, so join here too.
            self._fetch.wait()
            self._fetch = None
        if self.thread is not None:
            # Keep the reference when the thread did not finish. Dropping it
            # destroys a running QThread, which Qt turns into qFatal and a core
            # dump -- an ugly way to end an otherwise ordinary quit.
            if self.thread.stop():
                self._set_pad_ready(False)
                self._pad_actions = ()
                self.thread = None

    # -- staying in touch with the pad -------------------------------------

    def _resume_polling(self):
        """(Re)start the info poll at whichever interval the state calls for.

        Never while a screen upload is running: the pad spends minutes bridging
        to its screen chip, and a poll landing in the middle of that would at
        best contend with the upload for the node and at worst bury its own
        progress under a failure every two seconds. The upload's end calls this
        again.

        Note the vendor node does *not* go away: command 31 adds a CDC
        interface beside the gamepad rather than replacing the pad with a
        bootloader, and the `37d7:2501` hidraw nodes stay enumerated
        throughout (PROTOCOL.md). What is unmeasured is whether the firmware
        still answers on them mid-bridge, which is reason enough not to ask.
        """
        if self._screen.busy or not self._window_visible:
            return
        connected = self._device.connected or self._vader5.available
        self._info_timer.start(INFO_INTERVAL_MS if connected else SEARCH_INTERVAL_MS)

    def _connection_changed(self):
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
        if self._polling:
            self._resume_polling()
        if connected and (self._polling or self._requested_pad):
            self._read_the_rest(keep_edits=True)

    # -- what QML binds to -------------------------------------------------

    @Property(bool, notify=padReadyChanged)
    def padReady(self):
        return self._pad_ready

    @Property(bool, notify=padSelectionChanged)
    def switchingPad(self):
        """The picker already names a different pad, but its predecessor's
        editors must wait for the worker to drain any outstanding replies.
        An unplug keeps the same selected UUID and still allows local edits.
        """
        return bool(self._pending_selections and self._backend_key
                    and self._devices.pad != f"uid:{self._backend_key[1]}")

    def _set_pad_ready(self, ready):
        if not ready:
            self._settings.retire()
        if ready == self._pad_ready:
            return
        self._pad_ready = ready
        if not ready:
            self._profile.cancelSelection()
            self._cancel_macro_recording()
        for signal, slot in self._pad_actions:
            if ready:
                signal.connect(slot)
            else:
                signal.disconnect(slot)
        self.padReadyChanged.emit()

    @Slot()
    def _pad_unavailable(self):
        self._set_pad_ready(False)

    @Property(Vader5Model, constant=True)
    def vader5(self):
        return self._vader5

    @Property(DevicesModel, constant=True)
    def devices(self):
        """Everything attached, and which pad and dock are selected."""
        return self._devices

    def _draft_changed(self):
        self._draft_revision += 1
        self.draftRevisionChanged.emit()

    @Property(int, notify=draftRevisionChanged)
    def draftRevision(self):
        return self._draft_revision

    @Property(bool, notify=draftRevisionChanged)
    def stagedChanges(self):
        return not self._profile.apex6 and (self._profile.saveNeeded or self._lighting.saveNeeded)

    @Property(bool, notify=draftRevisionChanged)
    def needsDiscard(self):
        return self._vader5.dirty or self._profile.dirty or self._lighting.dirty or self.stagedChanges

    @Slot(int, bool)
    def selectDevice(self, row, configure):
        """All desktop pickers share the same guard, including while a dock is open."""
        selector = self._devices.replacement_pad(row)
        if selector and self._vader5.writing:
            self._device.error = "Wait for the Vader 5 Pro write to finish before switching controllers."
            return
        if selector and self.needsDiscard:
            self.confirmPadRequested.emit(selector, configure)
            return
        self._select_device(row, configure)

    @Slot(str, bool, int)
    def confirmPad(self, selector, configure, revision):
        if (revision != self.draftRevision or self._vader5.busy
                or self._profile.writing or self._lighting.writing):
            return
        row = self._devices.selectable_pad_row(selector)
        if row < 0:
            self._device.error = "Cannot identify the chosen controller. Your edits have been kept."
            return
        self._select_device(row, configure)

    def _select_device(self, row, configure):
        self._devices.select(row)
        if configure and self._vader5.available:
            self._vader5.revalidate()
            self._vader5.openRequested.emit()

    @Property(DockModel, constant=True)
    def dock(self):
        """The charging dock the dock pages are showing, if one is selected."""
        return self._dock

    @Property(DeviceModel, constant=True)
    def device(self):
        return self._device

    @Property(ProfileModel, constant=True)
    def profile(self):
        return self._profile

    @Property(ProfileLibraryModel, constant=True)
    def library(self):
        return self._library

    @Slot(str, int)
    def _library_restored(self, selector, slot):
        if (self.padReady and self._requested_pad == selector and self._profile.cfgId == slot
                and not (self._profile.dirty or self._lighting.dirty
                         or self._profile.writing or self._lighting.writing)):
            self.reload()

    @Property(LightingModel, constant=True)
    def lighting(self):
        return self._lighting

    @Property(GameFilterModel, constant=True)
    def games(self):
        return self._games_view

    @Property(ScreenModel, constant=True)
    def screen(self):
        return self._screen

    @Property(SettingsModel, constant=True)
    def settings(self):
        return self._settings

    @Property(SetupModel, constant=True)
    def setup(self):
        return self._setup

    def _refresh_sessions(self):
        if self.thread is not None and not self._session_request:
            self._session_request = True
            self.requestRelaySessions.emit()

    def backgroundChangePending(self):
        return self._setup.changingService or any(model.busy for model in self._dsmodels.values())

    @Slot(object, str)
    def _relay_sessions(self, sessions, error):
        self._session_request = False
        self._sessions, self._session_error = sessions, error
        for model in list(self._dsmodels.values()):
            model.update_sessions(sessions, error)

    def _relay_model(self, selector, native):
        key = selector, native
        if key not in self._dsmodels:
            model = DsModeModel(self, selector=selector, native=native)
            model.failed.connect(lambda message: self._setup_failed(
                f"{selector}: {message}" if model is not self._dsmode else message))
            model.refreshRequested.connect(self._refresh_sessions)
            model.update_sessions(self._sessions, self._session_error)
            model.note.connect(self._status)
            model.sessionChanged.connect(self._devices.refresh)
            self._dsmodels[key] = model
        return self._dsmodels[key]

    def _select_relay(self):
        selector, code, supported = self._devices.relay_target()
        model = self._relay_model(selector, code == "k6")
        if model is not self._dsmode:
            self._dsmode.polling = False
            self._dsmode.set_can_start(False)
            self._dsmode = model
            model._repoll()
            self.dsModeChanged.emit()
        ready = bool(supported and self.padReady and self._requested_pad == selector)
        self._xhaptics.target(selector if code == "k6" else "", self._devices.capabilities, ready)
        model.set_can_start(ready and not self._xhaptics.running)

    @Property(XHapticsModel, constant=True)
    def xhaptics(self):
        return self._xhaptics

    @Property(DsModeModel, notify=dsModeChanged)
    def dsmode(self):
        return self._dsmode

    # -- actions -----------------------------------------------------------

    @Slot()
    def refreshSettings(self):
        """A standalone page can have a bound handle before its first info reply.

        With discovery running, wait for the selected handle. Its connection
        callback already requests settings when the device becomes available.
        """
        if self.padReady or (not self._polling and self._backend_key):
            self.requestSettings.emit()

    @Slot()
    def reload(self):
        """Re-read from the pad: info now, and the open profile on demand.

        Other profiles stay unread until opened, because each read makes the
        pad audibly re-seat its trigger motors.
        """
        if self._polling and not self.padReady:
            self._poll_pad(explicit=True)
            return
        if not self._profile.apex6:
            if self._profile.reloadRequired:
                self._reviewed_lighting_reload = True
            else:
                self._lighting.clear(reloading=True)
        self.requestInfo.emit()
        self._read_the_rest(keep_edits=False)

    def _read_the_rest(self, keep_edits):
        """Everything the window shows apart from the device info.

        Apart, because the two callers arrive differently. The Reload button
        asks for the info along with the rest; a reconnect is *triggered* by an
        info reply, and asking again there would be putting a question to the
        pad it has just answered.

        `keep_edits` is the other difference. Pressing Reload is someone asking
        for the pad's version of the truth, so it wins over anything unsaved. A
        pad falling asleep on a half-finished remap and being woken again is not
        anyone asking for anything, and answering it by dropping the remap would
        be the app losing work nobody told it to lose -- and the pad does sleep,
        in minutes, while an editing session touches it not at all.
        """
        if self._profile.apex6:
            # Reconnecting during an explicit reload must not cancel the
            # current-profile read requested by the user.
            if not keep_edits or (self._native_refresh_pending is None
                                  and not (self._lighting.dirty or self._profile.dirty
                                           or self._profile.writing or self._lighting.writing)):
                self._native_refresh_pending = (self.draftRevision, keep_edits)
            self.requestStatus.emit()
            self.requestTransport.emit()
            self.requestSettings.emit()
            return
        self.requestStatus.emit()
        self.requestTransport.emit()
        # One read for both: the screen's two toggles are two bits of the
        # device-settings block, so asking for the block fills the Screen page
        # as well and the pad is not asked the same question twice. Never held
        # back for edits: every device setting is written the moment it is
        # toggled, so there is no unsaved version of it to lose.
        self.requestSettings.emit()
        # Vader 5 Pro reads lighting with the profile. A separate slot-zero
        # read would discard staged macros on every other slot.
        if self._profile.reloadRequired:
            # A status poll or reconnect cannot confirm a previous Save.
            # The worker reads both baselines on the explicit profile reload.
            if not keep_edits:
                self._profile.forget()
            return
        if self._profile.modelCode != "f5" and not (keep_edits and (
                self._lighting.dirty or self._lighting.writing)):
            self.requestLighting.emit()
        if not (keep_edits and (self._profile.dirty or self._profile.writing)):
            self._profile.forget()

    @Property(bool, notify=vibrationTestChanged)
    def vibrationTesting(self):
        return self._vibration_stop is not None

    @Slot()
    def startVibrationTest(self):
        if not (self.padReady and self._profile.apex6 and self._requested_pad) or self.vibrationTesting:
            return
        self._vibration_stop = Event()
        self.vibrationTestChanged.emit()
        self.requestVibrationTest.emit(self._requested_pad, self._vibration_stop)

    @Slot()
    def stopVibrationTest(self):
        if self._vibration_stop is not None:
            self._vibration_stop.set()

    @Slot()
    def _vibration_test_finished(self):
        self._vibration_stop = None
        self.vibrationTestChanged.emit()

    @Property(bool, notify=macroRecordingChanged)
    def macroRecording(self):
        return self._macro_stop is not None

    @Property(bool, notify=macroRecordingChanged)
    def macroRecordingReady(self):
        return self._macro_ready

    @Slot(object)
    def _macro_recording_ready(self, request):
        if request is self._macro_stop and not request.is_set():
            self._macro_ready = True
            self.macroRecordingChanged.emit()

    @Slot(float)
    def _record_legacy_macro(self, seconds):
        self._start_macro_recording(seconds, self._profile.macros.recorded)

    @Slot()
    def recordNativeMacro(self):
        editor = self._profile.nativeMacros
        if editor.canAdd and not self.macroRecording:
            self._start_macro_recording(RECORD_SECONDS, partial(editor.recorded, editor.layer, editor.nextId))

    def _start_macro_recording(self, seconds, recipient):
        if not self.padReady or not self._requested_pad or self.macroRecording:
            recipient(None)
            return
        self._macro_stop = Event()
        self._macro_recipient = recipient
        self.requestMacroRecording.emit(seconds, self._requested_pad, self._macro_stop)
        self.macroRecordingChanged.emit()

    @Slot()
    def stopMacroRecording(self):
        if self._macro_stop is not None:
            if self._macro_ready:
                self._macro_stop.set()
            else:
                self._cancel_macro_recording()

    def _cancel_macro_recording(self):
        if self._macro_stop is not None:
            self._macro_stop.set()
            self._macro_recorded(self._macro_stop, None, "")

    @Slot(object, object, str)
    def _macro_recorded(self, request, steps, error):
        # A late result belongs to its original pad, profile and editor.
        if request is not self._macro_stop:
            return
        recipient = self._macro_recipient
        self._macro_stop = self._macro_recipient = None
        self._macro_ready = False
        recipient(steps)
        if error:
            self._device.error = error
        self.macroRecordingChanged.emit()

    @Slot(int)
    def applyGamePreset(self, row):
        """Load one game's rumble-to-trigger preset onto the pad."""
        game = self._games_view.game(row)
        if game is not None:
            self.requestVibration.emit(game)

    @Slot(result=bool)
    def refreshGameList(self):
        """Re-read the cached gamelist from disk."""
        return self._games.load()

    @Property(bool, notify=fetchingChanged)
    def fetchingGames(self):
        return self._fetch is not None

    @Slot()
    def fetchGameList(self):
        """Download the game list from Flydigi's public API.

        The only time this application contacts them, and only when asked.
        """
        if self._fetch is not None:
            return
        self._fetch = FetchThread()
        self._fetch.done.connect(self._fetched)
        self._fetch.finished.connect(self._fetch_finished)
        self._fetch.start()
        self.fetchingChanged.emit()

    @Slot()
    def _fetch_finished(self):
        if self.sender() is self._fetch:
            self._fetch = None
            self.fetchingChanged.emit()

    @Slot(object, str)
    def _fetched(self, entries, error):
        if self.sender() is not None and self.sender() is not self._fetch:
            return
        if error:
            self._device.error = f"Could not update the game list: {error}"
            return
        self._games.setGames(entries or [])
        self._device.status = f"Game list updated: {self._games.count} games"

    # -- worker replies that need a sentence rather than a model ------------

    @Slot(str)
    def _pad_requested(self, selector):
        self.stopVibrationTest()
        self._requested_pad = selector
        self._pending_selections += 1
        self._set_pad_ready(False)
        self.padSelectionChanged.emit()
        self._device.connected = False

    @Slot(str)
    def _pad_selected(self, selector):
        # Worker replies are ordered. Wait for every queued switch, even if
        # the picker has gone A -> B -> A before the first reply arrived.
        self._pending_selections -= 1
        if self._pending_selections:
            return
        # All replies for the previous handle have arrived. Keep its drafts
        # across an unplug, but clear them when the picker wants another pad,
        # even if that pad subsequently fails to open.
        if self._backend_key and self._devices.pad != f"uid:{self._backend_key[1]}":
            self._backend_key = None
            self._clear_pad_editors(self._devices.currentCode)
        self.padSelectionChanged.emit()
        if selector:
            self.requestInfo.emit()
        elif self._vader5.available:
            # The worker may have reported an old handle's failure while
            # draining its queue, after the new controller was selected.
            self._device.clearFailure()

    @Slot(dict)
    def _info_received(self, info):
        if (self.thread is None or self._pending_selections
                or (self._polling and not self._requested_pad)):
            return
        if self._backend_key:
            self._settings.bind(*self._backend_key)
        self._set_pad_ready(True)
        self._screen.infoReceived(info)
        self._device.infoReceived(info)

    def _backend_changed(self, code, uid):
        if self._polling and self._requested_pad != f"uid:{uid}":
            return
        key = (code, uid)
        if self._backend_key == key:
            return
        self._backend_key = key
        self._clear_pad_editors(code, uid)
        if not self._polling and not self._requested_pad:
            # Standalone pages can request a reload before the first handle opens.
            self.requestSettings.emit()

    def _clear_pad_editors(self, code, uid=""):
        self._native_refresh_pending = None
        self._profile.clear(uid)
        self._profile.modelCode = code
        self._lighting.clear(code == "k6")
        self._settings.bind(code, uid)
        self._screen.clearStatus()
        self._device.versionsReceived({})
        self._device.transportReceived({})

    def _guard_lighting(self):
        self._lighting.setProfileBlocked(self._profile.writing or self._profile.reloadRequired)

    def _profile_loading(self):
        if self._profile.reloadRequired:
            # Keep the draft but revoke its write target. The next verified
            # profile read must refresh lighting even on the same slot.
            self._lighting.setActive(-1)
            if self._profile.apex6:
                self._lighting_profile = -1
            return
        slot = self._profile.cfgId
        if slot != self._lighting_profile and (self._profile.apex6 or self._profile.modelCode == "f5"):
            self._lighting.clear(apex6=self._profile.apex6)
        self._lighting_profile = slot

    @Slot(str, int)
    def _apex6_reload_required(self, uid, slot):
        if self._backend_key == ("k6", uid) and self._profile.requireReload(slot):
            self._native_refresh_pending = None

    def _active_changed(self, slot):
        if not self.padReady:
            return
        # A status poll identifies a slot without reading its contents.
        if not self._profile.reloadRequired:
            self._lighting.setActive(slot)
        if self._profile.apex6 and self._native_refresh_pending is not None:
            revision, keep_edits = self._native_refresh_pending
            self._native_refresh_pending = None
            # Editing is already possible while the status reply is queued.
            # Even an explicit discard only covers the draft reviewed then.
            if (revision == self.draftRevision and not (self._profile.writing or self._lighting.writing)
                    and not (keep_edits and (self._profile.dirty or self._lighting.dirty))):
                if not keep_edits and not self._profile.reloadRequired:
                    self._lighting.clear(apex6=True, reloading=True)
                self._profile.reloadActive(slot)
                return
        if not self._profile.reloadRequired:
            self._profile.setActive(slot)

    def _review_reset_lighting(self, request):
        self._reset_lighting = request

    def _lighting_edited(self):
        # A later edit was never included in the discard confirmation.
        self._reset_lighting = None
        self._reviewed_lighting_reload = False

    @Slot(object, object)
    def _profile_reset_finished(self, request, result):
        discard = self._reset_lighting is request
        if not self._profile.finishReset(request, result):
            return
        self._reset_lighting = None
        if discard and self._backend_key == ("f5", request.uid):
            presets = self._devices.capabilities.get("factory_lighting_slots", ())
            if request.all_slots or request.cfg_id in presets:
                self._lighting.clear()
        self._active_changed(result.slot)

    @Slot(str)
    def _legacy_lighting_uncertain(self, uid):
        if self._backend_key == (self._profile.modelCode, uid):
            self._profile.requireReload(self._profile.cfgId)

    def _legacy_lighting_loaded(self, blob, uid, slot):
        if (self._backend_key != (self._profile.modelCode, uid)
                or self._profile.reloadRequired or self._lighting.writing
                or (self._lighting.dirty and not self._reviewed_lighting_reload)
                or (slot >= 0 and legacy.logical_slot(slot) != self._profile.cfgId)):
            return  # a newer selection or an edit preserved across reconnect
        self._lighting.configLoaded(blob, uid, slot)

    def _current_profile_loaded(self, request, config):
        # Accept the slot, mapping and lighting as one snapshot. A cancelled
        # read must not leave a second, independently delivered lighting reply.
        if self._profile.currentProfileLoaded(request, config):
            slot = config.slot
            self._active_changed(slot)
            self._apex6_lighting_loaded(config.block(4), config.uid, slot)
            self._status(f"Profile {slot + 1} read")

    def _apex6_lighting_loaded(self, blob, uid, slot):
        if (self._backend_key != ("k6", uid) or self._profile.reloadRequired
                or (self._profile.cfgId >= 0 and slot != self._profile.cfgId)):
            return  # a read queued before a newer profile selection
        self._lighting.apex6ConfigLoaded(blob, uid, slot)

    def _screen_upload_starting(self, frames, interval, restore):
        if not self._backend_key:
            self._screen.uploadFinished(False)
            self._setup_failed("Select a controller before uploading.")
            return
        code, uid = self._backend_key
        self._info_timer.stop()
        self._devices_timer.stop()
        self.requestScreenUpload.emit(frames, interval, restore, f"uid:{uid}", code)

    def _settings_observed(self, state):
        if state.get("apex6"):
            self._device.transportReceived({"third_party": state["third_party"], "control_by": ""})
        else:
            self._screen.statusReceived(state)

    def _settings_failed(self, message, disconnected):
        if disconnected:
            self._pad_unavailable()
            self._device.failed(message)
        else:
            self._setup_failed(message)

    def _status(self, message):
        self._device.status = message

    def _setup_failed(self, message):
        self._device.error = message

    @Slot(object, object)
    def _switch_copy_finished(self, request, result):
        verified = result is not None and result.source_verified
        if not self._profile.finishSwitchCopy(request, source_verified=verified) or result is None:
            return
        if not verified or result.destination is not Destination.ACKNOWLEDGED or result.issues:
            source = "verified" if verified else "unconfirmed"
            self._device.error = (f"Switch slot {result.slot}: {result.destination.value}. "
                                  f"Running profile {source}. " + " ".join(result.issues)).rstrip()
            return
        note = f"; dropped: {', '.join(result.stripped)}" if result.stripped else ""
        self._device.status = f"Profile {request.cfg_id + 1} copied to Switch slot {result.slot}{note}"

    @Slot(object, object, bool)
    def _profile_write_finished(self, request, result, reload_required):
        if not self._profile.finishWrite(request, result, reload_required=reload_required):
            return
        where = "saved to flash" if result.saved else "in memory only"
        self._device.status = (
            f"Profile {request.cfg_id + 1}: wrote {result.packets} packet(s), {where}")

    @Slot(object, object)
    def _apex6_profile_written(self, request, observed):
        if not self._profile.apex6Written(request, observed):
            return
        if request.save:
            self._lighting.profileSaved(observed.slot)
        outcome = "save acknowledged" if request.save else "applied and verified"
        self._device.status = f"Profile {observed.slot + 1} {outcome}"

    @Slot(object, str)
    def _apex6_lighting_written(self, result, uid):
        if self._lighting.confirmWritten(result.data, result.save_acknowledged, uid, result.slot):
            self._profile.apex6LightingWritten(result, uid)

    def _lighting_written(self, packets, saved, blob, uid, slot):
        if not self._lighting.confirmWritten(blob, saved, uid, slot):
            return
        where = "saved to flash" if saved else "in memory only"
        self._device.status = f"Lighting: wrote {packets} packet(s), {where}"

    def _screen_finished(self, ok):
        """Let the info poll resume, and re-read the screen state.

        The poll is stopped for the upload rather than left to fail: the pad is
        busy bridging to its screen chip for minutes, and a 30-second `Get info`
        landing in the middle would report a healthy pad as broken.
        """
        self._screen.uploadFinished(ok)
        if self._polling and self._window_visible:
            self._devices_timer.start()
            self._resume_polling()
        if ok and not self._profile.apex6:
            self.requestSettings.emit()

    def _vibration_applied(self, name, sides):
        self._device.status = f"{name}: applied to {sides or 'nothing'}"
