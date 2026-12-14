# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Share one session listing while keeping each selected relay independent."""
from PySide6.QtCore import QObject, Signal, Slot

from flydigi.domain.devices import Driver, feedback_driver
from ..models.dsmode import DsModeModel


class Relays(QObject):
    changed = Signal()
    refresh = Signal()

    def __init__(self, devices, device, xhaptics, selected_pad):
        super().__init__()
        self._devices = devices
        self._device = device
        self._xhaptics = xhaptics
        self._selected_pad = selected_pad
        self._attached = False
        self._models = {}
        self._sessions = {}
        self._session_error = ""
        self._session_request = False
        self.current = self._relay_model("", False)
        devices.relayTargetChanged.connect(self.select)
        xhaptics.playbackChanged.connect(self.select)

    def connect_worker(self, worker):
        self.refresh.connect(worker.refresh_sessions)
        worker.relay_sessions.connect(self._relay_sessions)
        self._attached = True

    def shutdown(self):
        # The relay can outlive the window. Join only the model's own queries.
        self._attached = False
        for model in self._models.values():
            model.wait()

    def _status(self, message):
        self._device.status = message

    def _failed(self, message):
        self._device.error = message

    def _refresh_sessions(self):
        if self._attached and not self._session_request:
            self._session_request = True
            self.refresh.emit()

    def busy(self):
        return any(model.busy for model in self._models.values())

    @Slot(object, str)
    def _relay_sessions(self, sessions, error):
        self._session_request = False
        self._sessions, self._session_error = sessions, error
        for model in list(self._models.values()):
            model.update_sessions(sessions, error)

    def _relay_model(self, selector, native):
        key = selector, native
        if key not in self._models:
            model = DsModeModel(self, selector=selector, native=native)
            model.failed.connect(lambda message: self._failed(
                f"{selector}: {message}" if model is not self.current else message))
            model.refreshRequested.connect(self._refresh_sessions)
            model.update_sessions(self._sessions, self._session_error)
            model.note.connect(self._status)
            model.sessionChanged.connect(self._devices.refresh)
            self._models[key] = model
        return self._models[key]

    def select(self):
        selector, code, supported = self._devices.relay_target()
        driver = feedback_driver(code)
        native = driver is Driver.APEX6
        model = self._relay_model(selector, native)
        if model is not self.current:
            self.current.polling = False
            self.current.set_can_start(False)
            self.current = model
            self._refresh_sessions()
            self.changed.emit()
        ready = bool(driver and supported and selector and self._selected_pad() == selector)
        self._xhaptics.target(selector if native else "", self._devices.capabilities, ready and native)
        model.set_can_start(ready and not self._xhaptics.running)
