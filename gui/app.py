# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Construct the desktop object graph and expose it to QML.

Start the ordered device queue only once a window or an isolated test
fixture is ready. Selection, editing, navigation and playback keep their
own lifetimes. Pad and dock selection are independent.
"""
from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtQml import QmlElement, QmlSingleton

from .models import (DeviceModel, DevicesModel, DockModel, DsModeModel,
                     GameFilterModel, GameListModel, LightingModel,
                     ProfileCatalog, ProfileModel, ScreenModel, SettingsModel, SetupModel,
                     Vader5Model, XHapticsModel)
from .models.library import ApexLibraryModel
from .models.profile_catalog import Collection
from .worker import DeviceThread
from .coordinators.selection import Selection
from .coordinators.editing import Editing
from .navigation import Navigation
from .coordinators.catalog import Catalog
from .coordinators.gpa6_views import bind_gpa6_views
from .coordinators.recording import Recording
from .coordinators.relays import Relays

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

PROFILE_COUNT = 4
@QmlElement
@QmlSingleton
class App(QObject):
    """The application graph: models, worker thread, and the wiring between."""

    # The worker port lives on the GUI thread. It sends immutable jobs
    # to the HID thread and checks the owner on every returning event.
    requestInfo = Signal()
    requestDevices = Signal()
    requestStatus = Signal()
    requestTransport = Signal()
    requestScreenUpload = Signal(list, int, bool, str, str)
    requestSettings = Signal()
    requestVibration = Signal(dict)
    vibrationTestChanged = Signal()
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
        self._closed = False
        # Game rules and the daemon controller share one preferences file.
        # Saving either must retain the latest changes to the other.
        self._games = GameListModel(self)
        self._devices = DevicesModel(self, settings=self._games.prefs())
        self._vader5 = Vader5Model(self._devices)
        self._dock = DockModel(self)
        self._device = DeviceModel(self)
        self._profile = ProfileModel(self)
        self.apexLibrary = ApexLibraryModel(self)
        self._lighting = LightingModel(self)
        self.apexLibrary.bind(self._profile, self._lighting)
        self._games_view = GameFilterModel(self._games, self)
        self._screen = ScreenModel(self)
        self._settings = SettingsModel(self)
        self._setup = SetupModel(self)
        self._xhaptics = XHapticsModel(self)
        self._xhaptics.refreshDevices.connect(self._devices.refresh)
        self.selection = Selection(self._devices, self._device, self._settings, self._screen,
                                   self._vader5, self._xhaptics)
        self.selection.readyChanged.connect(self.padReadyChanged)
        self.selection.selectionChanged.connect(self.padSelectionChanged)
        self.selection.requestScreenUpload.connect(self.requestScreenUpload)
        self.selection.requestDevices.connect(self.requestDevices)
        self.editing = Editing(self.selection, self._devices, self._device, self._profile,
                               self._lighting, self._vader5, self._settings, self._screen)
        self.editing.changed.connect(self.draftRevisionChanged)
        self.editing.requestStatus.connect(self.requestStatus)
        self.editing.requestTransport.connect(self.requestTransport)
        for coordinator in (self.selection, self.editing):
            coordinator.requestInfo.connect(self.requestInfo)
            coordinator.requestSettings.connect(self.requestSettings)
        self.catalog = Catalog(self._games, self._device)
        self.catalog.changed.connect(self.fetchingChanged)
        self.relays = Relays(self._devices, self._device, self._xhaptics, self.selection.selected_pad)
        self.relays.changed.connect(self.dsModeChanged)
        self.padReadyChanged.connect(self.relays.select)
        self.recording = Recording(self._profile, self._device, self.selection.selected_pad)
        self._profile.gpa6Controller.live.bind_recording(self.recording)
        self._vader5.gpa6Controller.live.bind_editor(self._vader5)
        controllers = bind_gpa6_views(self)
        self.selection.controllers = controllers
        self._library = ProfileCatalog(self._devices, (
            Collection("Apex 6", self._profile.gpa6Controller, self.apexLibrary),
            Collection("Vader 5 Pro", self._vader5.gpa6Controller, self._vader5.library,
                       "Importing a full GPA6 backup keeps only the profile. "
                       "Controller settings stay on the original pad."),
        ), self)
        self._vader5.openRequested.connect(self._library.previewOpened)
        self.selection.retired.connect(self.recording.cancel_recording)
        self.selection.retired.connect(self.recording.stopVibrationTest)
        self.recording.macroRecordingChanged.connect(self.macroRecordingChanged)
        self.recording.vibrationTestChanged.connect(self.vibrationTestChanged)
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

        self._navigation = Navigation(self, controllers, select_device=self._select_device)
        self._vader5.openRequested.connect(self._navigation.controllerRequested)
        self._navigation.activated.connect(self._activate_editor)

    def _activate_editor(self):
        self._vader5.targetChanged.connect(self._vader5.refreshOnConnect)

    @Property(Navigation, constant=True)
    def navigation(self):
        return self._navigation

    # -- lifecycle ---------------------------------------------------------

    @Slot()
    @Slot(bool)
    def start(self, poll=True):
        """Open the device and wire the worker up. Idempotent.

        Called from QML once the window is up. A test calls it first, with
        `poll=False`, so it can swap in a fake pad before anything is asked of
        the real one -- the second call from QML then does nothing.
        """
        if self.thread is not None or self._closed:
            return
        self.thread = DeviceThread()
        worker = self.thread.worker
        self.selection.connect_worker(worker)
        self.editing.connect_worker(worker, self.apexLibrary)
        self.relays.connect_worker(worker)
        self.recording.connect_worker(worker)
        self.requestInfo.connect(worker.refresh_info)
        self.requestStatus.connect(worker.refresh_status)
        self.requestTransport.connect(worker.refresh_transport)
        self.requestScreenUpload.connect(worker.upload_screen)
        self.requestSettings.connect(self._settings.refresh)
        self.requestVibration.connect(worker.apply_vibration)
        self.requestDevices.connect(worker.refresh_devices)
        self._dock.selectionChanged.connect(worker.select_dock)
        self._dock.refreshRequested.connect(worker.load_dock)
        self._dock.switchRequested.connect(worker.set_dock_switch)
        self._dock.lightingRequested.connect(worker.write_dock_lighting)
        worker.status.connect(self._status)
        worker.profile_write_refused.connect(self._setup_failed)
        worker.vibration_applied.connect(self._vibration_applied)
        self._settings.status.connect(self._status)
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
    def shutdown(self):
        if self._closed:
            self._stop_queue()
            return
        self._closed = True
        if self.thread is not None:
            self.thread.worker.request_stop()
        self._settings.retire()
        self._xhaptics.shutdown()
        self.stopVibrationTest()
        self.recording.cancel_recording()
        if self.thread is not None:
            self._vader5.shutdown()
        self.selection.stop()
        self._profile.closeFiles()
        self._setup.wait()
        self.relays.shutdown()
        self._screen.wait(None)
        self.catalog.shutdown()
        self._stop_queue()

    def _stop_queue(self):
        if self.thread is not None and self.thread.stop():
            self.thread = None

    @Slot()
    def beginPolling(self):
        self.selection.beginPolling()

    @Slot(bool)
    def setWindowVisible(self, visible):
        self.selection.setWindowVisible(visible)

    @Slot()
    def refreshSettings(self):
        self.selection.refreshSettings()

    @Slot()
    def pollProfile(self):
        if self._vader5.available or (self._profile.loaded and not self._profile.reloadRequired):
            self.selection.poll_profile()

    @Slot()
    def reload(self):
        self.editing.reload()

    @Property(bool, notify=padSelectionChanged)
    def switchingPad(self):
        return self.selection.switching

    @Property(bool, notify=draftRevisionChanged)
    def needsDiscard(self):
        return self._navigation.needsDiscard

    @Property(bool, notify=draftRevisionChanged)
    def stagedChanges(self):
        return self._navigation.stagedChanges

    # -- what QML binds to -------------------------------------------------

    @Property(bool, notify=padReadyChanged)
    def padReady(self):
        return self.selection.ready

    @property
    def vader5(self):
        return self._vader5

    @Property(DevicesModel, constant=True)
    def devices(self):
        """Everything attached, and which pad and dock are selected."""
        return self._devices

    @Property(int, notify=draftRevisionChanged)
    def draftRevision(self):
        return self.editing.revision

    @Slot(int, bool)
    def selectDevice(self, row, configure):
        self._navigation.selectDevice(row, configure)

    @Slot(str, bool, int)
    def confirmPad(self, selector, configure, revision):
        self._navigation.confirmPad(selector, configure, revision)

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

    @Property(ProfileCatalog, constant=True)
    def library(self):
        return self._library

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

    def backgroundChangePending(self):
        return self._setup.changingService or self.relays.busy()

    @Property(XHapticsModel, constant=True)
    def xhaptics(self):
        return self._xhaptics

    @Property(DsModeModel, notify=dsModeChanged)
    def dsmode(self):
        return self.relays.current

    # -- actions -----------------------------------------------------------

    @Property(bool, notify=vibrationTestChanged)
    def vibrationTesting(self):
        return self.recording.vibrationTesting

    @Slot()
    def startVibrationTest(self):
        self.recording.startVibrationTest()

    @Slot()
    def stopVibrationTest(self):
        self.recording.stopVibrationTest()

    @Property(bool, notify=macroRecordingChanged)
    def macroRecording(self):
        return self.recording.macroRecording

    @Property(bool, notify=macroRecordingChanged)
    def macroRecordingReady(self):
        return self.recording.macroRecordingReady

    @Slot()
    def recordGpa6Macro(self):
        self.recording.recordGpa6Macro()

    @Slot()
    def stopMacroRecording(self):
        self.recording.stopMacroRecording()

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
        return self.catalog.busy

    @Slot()
    def fetchGameList(self):
        self.catalog.fetch()

    def _status(self, message):
        self._device.status = message

    def _setup_failed(self, message):
        self._device.error = message

    def _vibration_applied(self, name, sides):
        self._device.status = f"{name}: applied to {sides or 'nothing'}"
