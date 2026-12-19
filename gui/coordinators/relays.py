# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Share one session listing while keeping each selected relay independent."""
from PySide6.QtCore import QObject, Signal, Slot

from flydigi import ds5_session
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
        self.current = self._relay_model("", None)
        devices.relayTargetChanged.connect(self.select)
        device.thirdPartyChanged.connect(self.select)
        xhaptics.playbackChanged.connect(self.select)

    def connect_worker(self, worker):
        self.refresh.connect(worker.refresh_sessions)
        worker.relay_sessions.connect(self._relay_sessions)
        self._attached = True

    def shutdown(self):
        # DesktopTray handles all sessions before quit, including unselected pads.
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

    def _relay_model(self, selector, route):
        key = selector, route
        if key not in self._models:
            model = DsModeModel(self, selector=selector, route=route)
            model.failed.connect(lambda message: self._failed(
                f"{selector}: {message}" if model is not self.current else message))
            model.refreshRequested.connect(self._refresh_sessions)
            model.update_sessions(self._sessions, self._session_error)
            model.note.connect(self._status)
            model.sessionChanged.connect(self._devices.refresh)
            self._models[key] = model
        return self._models[key]

    def select(self):
        target = self._devices.relay_target()
        model = self._relay_model(target.selector, target.route)
        if model is not self.current:
            self.current.polling = False
            self.current.set_controls(ds5_session.RelayControls())
            self.current = model
            self._refresh_sessions()
            self.changed.emit()
        controls = target.controls(self._selected_pad(), third_party=self._device.thirdParty,
                                   playing=self._xhaptics.running)
        model.set_controls(controls)
        # Changing the playback target can synchronously publish a new state.
        self._xhaptics.target(controls.playback_selector, self._devices.capabilities, controls.can_play)
