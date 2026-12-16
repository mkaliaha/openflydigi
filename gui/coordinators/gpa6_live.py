# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recording and rumble for the selected GPA6 editor."""
from __future__ import annotations

from itertools import count
from threading import Event

from flydigi.runtime import gpa6_jobs as jobs

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
@QmlUncreatable("Provided by the GPA6 controller")
class Gpa6Live(QObject):
    changed = Signal()
    targetChanged = Signal()
    requested = Signal(object, object)
    failed = Signal(str)

    def __init__(self, controller):
        super().__init__(controller)
        self._controller = controller
        self._macros = controller.profile.macros
        self._macros.changed.connect(self.targetChanged)
        self._stop = None
        self._recipient = None
        self._numbers = count(1)
        self._review = None
        self._operation = 0
        self._running = ""
        self._ready = False

    def connect_worker(self, worker):
        self.requested.connect(worker.gpa6_effect)
        worker.macro_recording_ready.connect(self.recording_ready)
        worker.gpa6_effect_finished.connect(self.finished)

    @Slot(object)
    def recording_ready(self, stop):
        if stop is self._stop and self._running == "record" and not stop.is_set():
            self._ready = True
            self.changed.emit()

    @Slot(object, object, str, bool)
    def finished(self, stop, steps, error, reload_required):
        if stop is not self._stop:
            return
        action, recipient = self._running, self._recipient
        self._clear()
        if reload_required:
            self._controller.session.failed()
            self._controller.stateChanged.emit()
        if not error and action == "record" and steps is not None:
            if not self._macros.recorded(*recipient, steps):
                error = f"Recording rejected. {self._macros.error}"
        if error:
            self.failed.emit(error)
        elif action == "vibration":
            self._controller.notice.emit("Vibration test finished.")
        elif steps is None:
            self._controller.notice.emit("Recording cancelled before capture started.")
        self.changed.emit()

    def _clear(self):
        self._stop = self._recipient = None
        self._operation = 0
        self._running = ""
        self._ready = False

    def retire(self):
        self._review = None
        if self._stop is not None:
            self._stop.set()
            self._clear()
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
        return controller.editable and controller.ready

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
        return self.begin(action)

    def begin(self, action):
        owner = self._controller
        if self._stop is not None or not owner.connected or not owner.loaded or owner.reloadRequired:
            return 0
        slot = owner.session.slot
        if action == "record":
            try:
                self._recipient = self._macros.recordingTarget()
            except ValueError as exc:
                self.failed.emit(str(exc))
                self.changed.emit()
                return 0
            operation = jobs.Record(slot)
        elif action == "vibration":
            operation = jobs.Vibration(slot)
        else:
            return 0
        owner.cancel_probe()
        self._operation = next(self._numbers)
        self._running = action
        self._stop = Event()
        self.requested.emit(jobs.Gpa6Request(owner.driver, owner.session.uid, operation), self._stop)
        self.changed.emit()
        return self.operation

    @Slot(int)
    def stop(self, operation):
        # A leaving page can be destroyed after a new capture has started.
        if not operation or self.operation != operation:
            return
        self._stop.set()
        if self._running == "record" and not self._ready:
            self._controller.notice.emit("Recording cancelled before capture started.")
            self.retire()

    def leave(self):
        self._review = None
        self.stop(self.operation)
