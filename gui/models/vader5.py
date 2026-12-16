# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One selected Vader 5 Pro GPA6 controller, always on its active slot."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from .gpa6_layouts import VaderLayout
from .gpa6_profile import Gpa6Profile
from .settings import SettingsModel
from .lighting import LightingModel


class Vader5Model(QObject):
    changed = Signal()
    targetChanged = Signal()

    def __init__(self, devices):
        super().__init__(devices)
        self._devices = devices
        self.gpa6 = Gpa6Profile(self, VaderLayout, path=lambda: self._target.observation.path)
        self.gpa6Controller = self.gpa6.controller
        self.gpa6Controller.bind(lambda: self.available, self.changed, available=lambda: self.available)
        self.gpa6Controller.stateChanged.connect(self.changed)
        self.gpa6Controller.live.changed.connect(self.changed)
        self.gpa6.edited.connect(self.changed)
        self._target = None
        self._foreground = False
        # Vibration sync is not verified on the restricted Vader receiver.
        self._lights = LightingModel(self, allow_sync=False)
        self._lights.clearProfile()
        self._settings = SettingsModel(self)
        self.gpa6Controller.bind_editors(self._settings, self._lights)
        self._lights.editRejected.connect(self._setting_message)
        self.changed.connect(self._lights.invalidatePicker)
        self._settings.failed.connect(self._setting_message)
        self._settings.status.connect(self._setting_message)
        devices.relayTargetChanged.connect(self._selection)

    @property
    def gpa6Config(self):
        return self.gpa6.current

    def _selection(self):
        session = self.gpa6.session
        target = self._devices.selected_target(self.gpa6.driver)
        foreground = target is not None and self._devices.current_driver is self.gpa6.driver
        switched = self.gpa6Controller.loaded and self._devices.pad != "uid:" + session.uid
        same = target == self._target and not switched
        if same and foreground == self._foreground:
            return
        # A dock visit hides the page without replacing the selected pad.
        # Keep a confirmed write and accept its verified result even while
        # hidden. Loss of the UUID or a node change still invalidates it.
        if not (same and session.request and session.request.mutates):
            self.gpa6Controller.retire()
        self._target = target
        self._foreground = foreground
        # A missing device can return at another node. Keep local edits only
        # for the same selected UUID. All writes still compare the live bytes.
        if not same:
            self._settings.retire()
            if target:
                self._settings.bind_target(target.uid, self.gpa6Controller.driver)
            if switched or not self.gpa6Controller.loaded:
                session.select(target.uid if target else "")
            else:
                session.select(session.uid, retain=True)
        if switched:
            self.gpa6Controller.profileReplacing.emit()
            self.gpa6.replace(None, reset=True)
        elif same and not self.gpa6Controller.writing:
            session.invalidate()
        self.changed.emit()
        # A receiver-to-cable change can move the same UUID to a different
        # node in one scan, without an intervening offline notification.
        self.targetChanged.emit()

    @property
    def available(self):
        return self._foreground

    @property
    def busy(self):
        # A dock visit hides the page while keeping its submission. A
        # disconnected writer only holds the write guard until it settles.
        return self.gpa6.session.request is not None or bool(self.gpa6Controller.live.running)

    @property
    def editable(self):
        return self.gpa6Controller.canReload and self.gpa6Controller.loaded and not self.gpa6Controller.reloadRequired

    @property
    def slot(self):
        return self.gpa6Controller.slot if self.gpa6Controller.loaded and not self.gpa6Controller.reloadRequired else 0

    def _setting_message(self, message):
        self.gpa6Controller.notice.emit(message)
        self.changed.emit()
