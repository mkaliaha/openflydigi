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
    requestVibrationTest = Signal(str, int, object)
    requestMacroRecording = Signal(float, str, int, object)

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

    def _target(self):
        target = self._profile.liveTarget
        return target if target is not None and target[0] == self._selected_pad() else None

    def _gpa6_target(self):
        return self._target() if self._profile.reviewedSnapshot is not None else None

    @Slot()
    def startVibrationTest(self):
        target = self._gpa6_target()
        if target is None or self.vibrationTesting:
            return
        self._vibration_stop = Event()
        self.vibrationTestChanged.emit()
        self.requestVibrationTest.emit(*target, self._vibration_stop)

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
        target = self._target() if self._profile.config is not None else None
        if target is None:
            self._profile.macros.recorded(None)
            self._device.error = "Reload the selected profile before recording."
            return
        self._start_macro_recording(seconds, self._profile.macros.recorded, *target)

    @Slot()
    def recordGpa6Macro(self):
        editor = self._profile.gpa6Macros
        target = self._gpa6_target()
        if target is None or self.macroRecording:
            return
        try:
            layer, macro_id = editor.recordingTarget()
        except ValueError as exc:
            self._device.error = str(exc)
            return
        self._start_macro_recording(RECORD_SECONDS, partial(editor.recorded, layer, macro_id), *target)

    def _start_macro_recording(self, seconds, recipient, selector, slot):
        if not selector or self.macroRecording:
            recipient(None)
            return
        self.macro_stop = Event()
        self._macro_recipient = recipient
        self.requestMacroRecording.emit(seconds, selector, slot, self.macro_stop)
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
