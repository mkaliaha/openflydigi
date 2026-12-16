# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""The GPA6 profile editor. Only immutable snapshots cross the job boundary."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from flydigi.application import gpa6_draft, gpa6_profiles

from ..coordinators.gpa6 import Gpa6Controller
from .library import LibraryModel
from .gpa6_analog import Gpa6AnalogModel
from .gpa6_buttons import Gpa6ButtonsModel
from .gpa6_gyro import Gpa6GyroModel
from .gpa6_feedback import Gpa6HapticsModel
from .gpa6_layouts import repair_message
from .gpa6_macros import Gpa6MacrosModel
from .gpa6_motion_mapping import Gpa6MotionMappingModel


class Gpa6Profile(QObject):
    """One XMUL graph and one transaction history per selected GPA6 target."""

    edited = Signal()
    feedback = Signal(str)
    conflict = Signal()

    def __init__(self, parent, layout, *, path=lambda: ""):
        super().__init__(parent)
        self.driver = layout.driver
        self.buttonLabels = layout.labels
        self.session = gpa6_draft.ProfileSession()
        self.gpa6Config = None
        self.lights = None
        self.mappingIssue = ""
        self.buttons = Gpa6ButtonsModel(self, sources=layout.sources)
        self.macros = Gpa6MacrosModel(self, check_mapping=self._preflight)
        self.sticks = Gpa6AnalogModel(self, "stick")
        self.triggers = Gpa6AnalogModel(self, "trigger")
        self.gyro = Gpa6GyroModel(self, sources=layout.sources)
        self.tilt = Gpa6MotionMappingModel(self, "tilt_stick", sources=layout.sources)
        self.mouse = Gpa6MotionMappingModel(self, "stick_mouse", sources=layout.sources)
        self.haptics = Gpa6HapticsModel(self)
        self.controller = Gpa6Controller(self, path=path)
        self.library = LibraryModel(self.controller)

    def bind_lights(self, editor):
        """RAM 4 belongs to this draft, even when the controls also serve legacy pads."""
        self.lights = editor
        editor.edited.connect(self._stage_lighting)
        if self.gpa6Config is not None:
            editor.replaceProfile(self.gpa6Config.lighting)

    def _stage_lighting(self, blob):
        if self.gpa6Config is None or not self.lights.profileLighting:
            return
        self.gpa6Config.lighting = blob
        self.feedback.emit("")
        self.markChanged()

    @property
    def generation(self):
        return self.session.revision

    @property
    def baseline(self):
        snapshot = self.session.baseline
        return gpa6_profiles.draft(self.driver, snapshot) if snapshot is not None else None

    @property
    def current(self):
        return self.gpa6Config

    @property
    def can_commit(self):
        return self.session.can_commit

    def snapshot(self):
        return self.current.freeze()

    def received_slot(self, raw, value):
        return self.session.received_slot(raw, value)

    def open(self, snapshot, raw):
        if self.received_slot(raw, snapshot) is None:
            raise ValueError("The controller or profile changed. Reload before continuing.")
        self.replace(snapshot)

    @property
    def profile_dirty(self):
        return self.session.profile_dirty

    @property
    def lightingDirty(self):
        return self.session.lighting_dirty

    @property
    def mappingFeaturesAvailable(self):
        return self.gpa6Config is not None and gpa6_draft.supports_features(self.gpa6Config)

    def mappingFeatureConfig(self):
        return gpa6_draft.feature_config(self.gpa6Config)

    def _preflight(self, mapping):
        # Preflight a disposable copy. The recording remains editable if the
        # loader refuses the resulting layout or the user cancels Update.
        gpa6_draft.checked_mapping(self.gpa6Config, mapping, self.baseline)

    def setGpa6Mapping(self, mapping):
        self._stage_mapping(mapping)

    def _stage_mapping(self, mapping, *, motors=None):
        if self.gpa6Config is None or not self.controller.editable:
            return
        try:
            candidate, repair = gpa6_draft.checked_mapping(self.gpa6Config, mapping, self.baseline)
            if motors is not None:
                candidate.motors = motors
            self.gpa6Config = candidate
            self.mappingIssue = repair_message(repair)
        except ValueError as exc:
            self.feedback.emit(str(exc))
        else:
            self.feedback.emit("")
        self.refresh()
        self.markChanged()

    def setGpa6Haptics(self, config):
        # A refused curve edit must also leave the original motor records intact.
        self._stage_mapping(config.mapping, motors=config.motors)

    def markChanged(self):
        draft = self.snapshot() if self.current is not None else None
        self.session.edited(draft, child_dirty=draft is not None and self.macros.draftDirty)
        self.edited.emit()

    def refresh(self, *, reset=False, discard=False):
        # Synchronous QML callbacks must never see stale decode caches.
        self.session.invalidate()
        for editor in (self.buttons, self.macros, self.sticks, self.triggers):
            if reset or (discard and editor is self.macros):
                editor.clear()
            else:
                editor.refresh()
        for editor in (self.gyro, self.tilt, self.mouse, self.haptics):
            editor.refresh()

    def _discard_motion(self):
        self.tilt.discardDraft()
        self.mouse.discardDraft()

    def replace(self, snapshot, *, reset=False, applied=False):
        """Install an authoritative read or discard on selection change."""
        if snapshot is not None:
            self.session.opened(snapshot, snapshot.slot, snapshot.slot)
            self.session.saved = not applied
        self.gpa6Config = gpa6_profiles.draft(self.driver, snapshot) if snapshot is not None else None
        self.mappingIssue = ""
        self._discard_motion()
        # A deliberate reload discards all local palettes even when the
        # running controller still has exactly the same LGHT bytes.
        if self.lights is not None and (snapshot is not None or self.lights.profileLighting):
            self.lights.replaceProfile(self.gpa6Config.lighting if self.gpa6Config else None)
        self.refresh(reset=reset, discard=True)

    def observe(self, state):
        return self.session.observe(state)

    def merge(self, observed, *, submitted=None, written=(), saved=None, before=None):
        """Preserve later edits, including the other editor and child drafts."""
        target = self.session.uid, self.session.slot
        if any((snap.uid, snap.slot) != target for snap in (observed, before) if snap is not None):
            return False
        merge = self.session.verified_gpa6(observed, submitted=submitted,
                                             written=written, before=before)
        if saved is not None:
            self.session.saved = saved
        self.gpa6Config = gpa6_profiles.draft(self.driver, merge.draft)
        if merge.conflicting:
            self.conflict.emit()
        if merge.mapping_replaced:
            self._discard_motion()
        if self.lights is not None:
            if merge.lighting_replaced:
                self.lights.replaceProfile(self.gpa6Config.lighting)
            else:
                # The submitted lighting may have been superseded while a
                # write ran. Undo now targets the newly verified RAM 4.
                self.lights.rebaseProfile(observed.lighting)
        self.refresh()
        self.markChanged()
        return True
