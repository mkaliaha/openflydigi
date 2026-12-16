# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One selected Vader 5 Pro GPA6 controller, always on its active slot."""
from __future__ import annotations

from ..coordinators.gpa6 import Gpa6Controller

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.application import vader5_edit
from flydigi.domain.devices import Driver
from .gpa6_layouts import VaderLayout
from .gpa6_profile import Gpa6Profile
from .settings import SettingsModel
from .lighting import LightingModel
from .library import LibraryModel

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

SOURCES = VaderLayout.sources


@QmlElement
class Vader5Model(QObject):
    changed = Signal()
    targetChanged = Signal()
    profileReplacing = Signal()

    def __init__(self, devices):
        super().__init__(devices)
        self._devices = devices
        self.gpa6 = Gpa6Profile(self, VaderLayout, driver=Driver.VADER5, editable=lambda: self.canEditDraft)
        self._session = self.gpa6.session
        self._gpa6_controller = Gpa6Controller(self.gpa6, path=lambda: self._target.observation.path)
        self._gpa6_controller.bind(lambda: self.available, self.changed, available=lambda: self.available)
        self._gpa6_controller.profileReplacing.connect(self.profileReplacing)
        self._gpa6_controller.stateChanged.connect(self.changed)
        self._gpa6_controller.live.changed.connect(self.changed)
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
        self._library = LibraryModel(self.gpa6Controller)
        devices.relayTargetChanged.connect(self._selection)

    @Property(Gpa6Controller, constant=True)
    def gpa6Controller(self):
        return self._gpa6_controller

    @property
    def gpa6Config(self):
        return self.gpa6.gpa6Config

    @property
    def generation(self):
        return self._session.revision

    @property
    def _pending(self):
        return self._session.request

    @property
    def _checking(self):
        job = self._session.probe
        return job.token if job is not None else None

    @property
    def _baseline(self):
        # Create a disposable typed editor view. Only the immutable snapshot
        # can become the reviewed baseline of another worker submission.
        return self.gpa6.baseline

    def _selection(self):
        target = self._devices.selected_target(Driver.VADER5)
        foreground = target is not None and self._devices.current_driver is Driver.VADER5
        switched = self.loaded and self._devices.pad != "uid:" + self._session.uid
        same = target == self._target and not switched
        if same and foreground == self._foreground:
            return
        # A dock visit hides the page without replacing the selected pad.
        # Keep a confirmed write and accept its verified result even while
        # hidden. Loss of the UUID or a node change still invalidates it.
        if not (same and self._pending and self._pending.mutates):
            self.gpa6Controller.retire()
        self._target = target
        self._foreground = foreground
        # A missing device can return at another node. Keep local edits only
        # for the same selected UUID. All writes still compare the live bytes.
        if not same:
            self._settings.retire()
            if target:
                self._settings.bind_target(target.uid, self.gpa6Controller.driver)
            if switched or not self.loaded:
                self._session.select(target.uid if target else "")
            else:
                self._session.select(self._session.uid, retain=True)
        if switched:
            self.profileReplacing.emit()
            self.gpa6.replace(None, reset=True)
            self.changed.emit()
        else:
            if same and not self.writing:
                self._session.invalidate()
            self.changed.emit()
        # A receiver-to-cable change can move the same UUID to a different
        # node in one scan, without an intervening offline notification.
        self.targetChanged.emit()

    @Property(int, notify=changed)
    def revision(self):
        """Bind file dialogs and confirmations to the view that opened them."""
        return self.generation

    @Property(bool, notify=changed)
    def available(self):
        return self._foreground

    @Property(bool, notify=changed)
    def writing(self):
        return self.gpa6Controller.writing

    @Property(bool, notify=changed)
    def busy(self):
        # A dock visit hides the page while keeping its submission. A
        # disconnected writer only holds the write guard until it settles.
        return self._pending is not None or bool(self.gpa6Controller.live.running)

    @Property(bool, notify=changed)
    def loaded(self):
        return self.gpa6Controller.loaded

    @Property(int, notify=changed)
    def slot(self):
        return self._session.slot + 1 if self.loaded and not self.reloadRequired else 0

    @Property(bool, notify=changed)
    def reloadRequired(self):
        return self.gpa6Controller.reloadRequired

    @Property(bool, notify=changed)
    def verifyRequired(self):
        return self.gpa6Controller.verifyRequired

    @Property(bool, notify=changed)
    def canReload(self):
        return self.gpa6Controller.canReload

    @Property(str, notify=changed)
    def message(self):
        return self.gpa6Controller.message

    @Property(bool, notify=changed)
    def profileDirty(self):
        return self.gpa6Controller.profileDirty

    @Property(bool, notify=changed)
    def lightingDirty(self):
        return self.gpa6Controller.lightingDirty

    @Property(bool, notify=changed)
    def dirty(self):
        return self.gpa6Controller.dirty

    @Property(bool, notify=changed)
    def editable(self):
        return self.canReload and self.loaded and not self.reloadRequired

    @property
    def canEditDraft(self):
        return self.gpa6Controller.editable

    @property
    def library(self):
        return self._library

    @Property("QVariantMap", notify=changed)
    def settings(self):
        return self.gpa6Config.settings() if self.loaded else {}

    def _setting_message(self, message):
        self.gpa6Controller.notice.emit(message)
        self.changed.emit()

    @Property("QVariantMap", notify=changed)
    def vibration(self):
        if not self.loaded:
            return {}
        result = {key: self.gpa6Config.vibration(key) for key in ("grips", "left", "right")}
        for side in ("left", "right"):
            curve = result[side]["curve"]
            result[side]["strengthZero"] = not any(y for _, y in (curve["start"], *curve["points"], curve["end"]))
        return result

    @Slot(str, str, "QVariant")
    def setVibration(self, target, key, value):
        if not self.canEditDraft:
            return
        try:
            if key == "level":
                candidate = vader5_edit.adjust_strength(self.gpa6Config, self._baseline, target, value)
            else:
                candidate = vader5_edit.edited(self.gpa6Config, {"vibration": {target: {key: value}}})
                vader5_edit.keep_original_layout(candidate, self._baseline)
            if target in ("left", "right") and key == "enabled" and value:
                # Undoing Off before Apply must retain the original binding.
                prior = self._baseline.motors.trigger(target)
                if prior["mode"] == 2:
                    candidate.motors.set_trigger(target, 2, prior["params"])
        except ValueError as exc:
            self._setting_message(str(exc))
            return
        self.gpa6.gpa6Config = candidate
        self.gpa6Controller.notice.emit("")
        self.gpa6.refresh()
        self.gpa6.markChanged()
