# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Retain the original recording recipient and cancellation handle across replies."""
from functools import partial
from threading import Event

from PySide6.QtCore import QObject, Signal, Slot

from ..models.macros import RECORD_SECONDS


class Recording(QObject):
    vibrationTestChanged = Signal()
    macroRecordingChanged = Signal()
    requestVibrationTest = Signal(str, object)
    requestMacroRecording = Signal(float, str, object)

    def __init__(self, profile, device, selected_pad):
        super().__init__()
        self._profile = profile
        self._device = device
        self._selected_pad = selected_pad
        self._vibration_stop = None
        self.macro_stop = None
        self._macro_recipient = None
        self._macro_ready = False
        profile.macros.recordRequested.connect(self._record_legacy_macro)
        profile.loadedChanged.connect(self.cancel_recording)

    def connect_worker(self, worker):
        self.requestVibrationTest.connect(worker.test_vibration)
        self.requestMacroRecording.connect(worker.record_macro)
        worker.vibration_test_finished.connect(self._vibration_test_finished)
        worker.macro_recording_ready.connect(self._macro_recording_ready)
        worker.macro_recorded.connect(self._macro_recorded)

    @property
    def vibrationTesting(self):
        return self._vibration_stop is not None

    @Slot()
    def startVibrationTest(self):
        if not (self._profile.apex6 and self._selected_pad()) or self.vibrationTesting:
            return
        self._vibration_stop = Event()
        self.vibrationTestChanged.emit()
        self.requestVibrationTest.emit(self._selected_pad(), self._vibration_stop)

    @Slot()
    def stopVibrationTest(self):
        if self._vibration_stop is not None:
            self._vibration_stop.set()

    @Slot()
    def _vibration_test_finished(self):
        self._vibration_stop = None
        self.vibrationTestChanged.emit()

    @property
    def macroRecording(self):
        return self.macro_stop is not None

    @property
    def macroRecordingReady(self):
        return self._macro_ready

    @Slot(object)
    def _macro_recording_ready(self, request):
        if request is self.macro_stop and not request.is_set():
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
        if not self._selected_pad() or self.macroRecording:
            recipient(None)
            return
        self.macro_stop = Event()
        self._macro_recipient = recipient
        self.requestMacroRecording.emit(seconds, self._selected_pad(), self.macro_stop)
        self.macroRecordingChanged.emit()

    @Slot()
    def stopMacroRecording(self):
        if self.macro_stop is not None:
            if self._macro_ready:
                self.macro_stop.set()
            else:
                self.cancel_recording()

    def cancel_recording(self):
        if self.macro_stop is not None:
            self.macro_stop.set()
            self._macro_recorded(self.macro_stop, None, "")

    @Slot(object, object, str)
    def _macro_recorded(self, request, steps, error):
        # A late result belongs to its original pad, profile and editor.
        if request is not self.macro_stop:
            return
        recipient = self._macro_recipient
        self.macro_stop = self._macro_recipient = None
        self._macro_ready = False
        recipient(steps)
        if error:
            self._device.error = error
        self.macroRecordingChanged.emit()
