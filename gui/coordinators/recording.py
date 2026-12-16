# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Keep legacy macro capture bound to the selected raw bank."""
from threading import Event

from PySide6.QtCore import QObject, Signal, Slot


class Recording(QObject):
    macroRecordingChanged = Signal()
    requestMacroRecording = Signal(float, str, int, object)

    def __init__(self, profile, device, selected_pad):
        super().__init__()
        self._profile = profile
        self._device = device
        self._selected_pad = selected_pad
        self.macro_stop = None
        self._macro_ready = False
        profile.macros.recordRequested.connect(self._record_legacy_macro)
        profile.loadedChanged.connect(self.cancel_recording)

    def connect_worker(self, worker):
        self.requestMacroRecording.connect(worker.record_macro)
        worker.macro_recording_ready.connect(self._macro_recording_ready)
        worker.macro_recorded.connect(self._macro_recorded)

    def _target(self):
        target = self._profile.liveTarget
        return target if target is not None and target[0] == self._selected_pad() else None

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
        if self.macroRecording:
            return
        selector, slot = target
        self.macro_stop = Event()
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
        self.macro_stop = None
        self._macro_ready = False
        self._profile.macros.recorded(steps)
        if error:
            self._device.error = error
        self.macroRecordingChanged.emit()
