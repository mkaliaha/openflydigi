# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One live-control projection over the worker's two handle lifetimes."""
from __future__ import annotations

from itertools import count

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
@QmlUncreatable("Provided by the native controller")
class Gpa6Live(QObject):
    changed = Signal()
    targetChanged = Signal()

    def __init__(self, controller):
        super().__init__(controller)
        self._controller = controller
        self._macros = controller.profile.macros
        self._macros.changed.connect(self.targetChanged)
        self._editor = self._recording = None
        self._numbers = count(1)
        self._review = None
        self._operation = 0
        self._running = ""
        self._ready = False

    def bind_recording(self, recording):
        """The selected handle also owns legacy recordings in other pages."""
        self._recording = recording
        recording.macroRecordingChanged.connect(self._sync)
        recording.vibrationTestChanged.connect(self._sync)

    def bind_editor(self, editor):
        """The per-operation handle belongs to the editor until completion."""
        self._editor = editor
        editor.changed.connect(self._sync)

    @Slot()
    def _sync(self):
        if self._editor is not None:
            action, ready = self._editor.liveAction, self._editor.recording
        else:
            capture = self._recording
            action = ("record" if capture.macroRecording and self._controller.active else
                      "vibration" if capture.vibrationTesting else "")
            ready = action == "record" and capture.macroRecordingReady
        if (action, ready) != (self._running, self._ready):
            if action != self._running:
                self._operation = next(self._numbers) if action else 0
            self._running, self._ready = action, ready
            self.changed.emit()

    @Property(str, notify=changed)
    def running(self):
        return self._running

    @Property(bool, notify=changed)
    def ready(self):
        return self._ready

    @Property(int, notify=changed)
    def operation(self):
        return self._operation

    @Property(bool, notify=targetChanged)
    def canRecord(self):
        return self._macros.canAdd

    @Property(str, notify=targetChanged)
    def target(self):
        return f"macro {self._macros.newId} in {self._macros.layerNames[self._macros.layer]}"

    def _available(self):
        controller = self._controller
        return ((self._editor is not None or self._recording is not None)
                and controller.editable and controller.ready and not controller.busy and not controller.restoring)

    def _record_target(self):
        session = self._controller.session
        return session.generation, session.revision, session.slot, self._macros.layer, self._macros.newId

    @Slot(result=int)
    def prepareRecording(self):
        self._review = None
        if not self._available() or not self.canRecord:
            return 0
        number = next(self._numbers)
        self._review = number, self._record_target()
        return number

    @Slot(int)
    def dismiss(self, number):
        if self._review is not None and number == self._review[0]:
            self._review = None

    @Slot(str, int, result=int)
    def start(self, action, number):
        if action == "record":
            if self._review is None or self._review[0] != number:
                return 0
            _, target = self._review
            self._review = None
            if target != self._record_target() or not self.canRecord:
                return 0
        elif action != "vibration" or number:
            return 0
        if not self._available():
            return 0
        if self._editor is not None:
            self._editor.startLive(self._controller.revision, action)
        elif action == "record":
            self._recording.recordNativeMacro()
        else:
            self._recording.startVibrationTest()
        return self.operation if self.running == action else 0

    @Slot(int)
    def stop(self, operation):
        # A leaving page can be destroyed after a new capture has started.
        if not operation or self.operation != operation:
            return
        if self._editor is not None:
            self._editor.stopLive()
        elif self.running == "record":
            self._recording.stopMacroRecording()
        elif self.running == "vibration":
            self._recording.stopVibrationTest()

    def leave(self):
        self._review = None
        self.stop(self.operation)
