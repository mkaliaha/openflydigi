# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""The native profile editor. Only immutable snapshots cross the job boundary."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from flydigi.application import gpa6_draft
from flydigi.codecs.gpa6 import rules
from flydigi.domain.sessions import EditSession

from .gpa6_analog import Gpa6AnalogModel
from .gpa6_buttons import Gpa6ButtonsModel
from .gpa6_gyro import Gpa6GyroModel
from .gpa6_layouts import repair_message
from .gpa6_macros import Gpa6MacrosModel
from .gpa6_motion_mapping import Gpa6MotionMappingModel


class Gpa6Profile(QObject):
    """One XMUL graph and one transaction history per selected native target."""

    edited = Signal()
    feedback = Signal(str)
    conflict = Signal()

    def __init__(self, parent, layout, *, editable):
        super().__init__(parent)
        self.layout = layout
        self.buttonLabels = layout.labels
        self._editable = editable
        self.session = EditSession()
        self.nativeConfig = None
        self.lights = None
        self.mappingIssue = ""
        self.buttons = Gpa6ButtonsModel(self, sources=layout.sources)
        self.macros = Gpa6MacrosModel(self, check_mapping=self._preflight)
        self.sticks = Gpa6AnalogModel(self, "stick")
        self.triggers = Gpa6AnalogModel(self, "trigger")
        self.gyro = Gpa6GyroModel(self, sources=layout.sources)
        self.tilt = Gpa6MotionMappingModel(self, "tilt_stick", sources=layout.sources)
        self.mouse = Gpa6MotionMappingModel(self, "stick_mouse", sources=layout.sources)
        self.haptics = layout.haptics(self) if layout.haptics else None

    def bind_lights(self, editor):
        """RAM 4 belongs to this draft, even when the controls also serve legacy pads."""
        self.lights = editor
        editor.edited.connect(self._stage_lighting)
        if self.nativeConfig is not None:
            editor.replaceProfile(self.nativeConfig.lighting)

    def _stage_lighting(self, blob):
        if self.nativeConfig is None or not self.lights.profileLighting:
            return
        self.nativeConfig.lighting = blob
        self.feedback.emit("")
        self.markChanged()

    @property
    def generation(self):
        return self.session.revision

    @property
    def baseline(self):
        snapshot = self.session.baseline
        return self.layout.thaw(snapshot) if snapshot is not None else None

    @property
    def profileDirty(self):
        return self.session.child_dirty or not self.session.dirty_domains.isdisjoint((5, 6))

    @property
    def lightingDirty(self):
        return 4 in self.session.dirty_domains

    @property
    def mappingFeaturesAvailable(self):
        return self.nativeConfig is not None and gpa6_draft.supports_features(self.nativeConfig)

    def mappingFeatureConfig(self):
        return gpa6_draft.feature_config(self.nativeConfig)

    def _preflight(self, mapping):
        # Preflight a disposable copy. The recording remains editable if the
        # loader refuses the resulting layout or the user cancels Update.
        gpa6_draft.checked_mapping(self.nativeConfig, mapping, self.baseline)

    def setNativeMapping(self, mapping):
        self._stage_mapping(mapping)

    def _stage_mapping(self, mapping, *, motors=None):
        if self.nativeConfig is None or not self._editable():
            return
        try:
            candidate, repair = gpa6_draft.checked_mapping(self.nativeConfig, mapping, self.baseline)
            if motors is not None:
                candidate.motors = motors
            self.nativeConfig = candidate
            self.mappingIssue = repair_message(repair)
        except ValueError as exc:
            self.feedback.emit(str(exc))
        else:
            self.feedback.emit("")
        self.refresh()
        self.markChanged()

    def setNativeHaptics(self, config):
        if self.haptics is not None:
            # A refused curve edit must also leave the original motor records intact.
            self._stage_mapping(config.mapping, motors=config.motors)

    def markChanged(self):
        draft = self.nativeConfig.freeze() if self.nativeConfig is not None else None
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
            if editor is not None:
                editor.refresh()

    def _discard_motion(self):
        self.tilt.discardDraft()
        self.mouse.discardDraft()

    def replace(self, snapshot, *, reset=False):
        """Install an authoritative read or discard on selection change."""
        if snapshot is not None:
            self.session.opened(snapshot, snapshot.slot, snapshot.slot)
        self.nativeConfig = self.layout.thaw(snapshot) if snapshot is not None else None
        self.mappingIssue = ""
        self._discard_motion()
        # A deliberate reload discards all local palettes even when the
        # running controller still has exactly the same LGHT bytes.
        if self.lights is not None and (snapshot is not None or self.lights.profileLighting):
            self.lights.replaceProfile(self.nativeConfig.lighting if self.nativeConfig else None)
        self.refresh(reset=reset, discard=True)

    def observe(self, state):
        build = rules.from_info(self.session.baseline.source())
        return self.session.observe_native(
            state, mapping_crc=build.verify_mapping_crc, global_crc=build.verify_global_crc)

    def merge(self, observed, *, submitted=None, written=(), saved=None, before=None):
        """Preserve later edits, including the other editor and child drafts."""
        target = self.session.uid, self.session.slot
        if any((snap.uid, snap.slot) != target for snap in (observed, before) if snap is not None):
            return False
        merge = self.session.verified_native(observed, submitted=submitted,
                                             written=written, before=before)
        if saved is not None:
            self.session.saved = saved
        self.nativeConfig = self.layout.thaw(merge.draft)
        if merge.conflicting:
            self.conflict.emit()
        if 5 in merge.replaced:
            self._discard_motion()
        if self.lights is not None:
            if 4 in merge.replaced:
                self.lights.replaceProfile(self.nativeConfig.lighting)
            else:
                # The submitted lighting may have been superseded while a
                # write ran. Undo now targets the newly verified RAM 4.
                self.lights.rebaseProfile(observed.block(4))
        self.refresh()
        self.markChanged()
        return True
