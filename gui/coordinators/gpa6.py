# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""GUI-thread commands and read completion for one native target."""
from __future__ import annotations

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

from .gpa6_live import Gpa6Live
from flydigi.application.gpa6_profiles import EditorWrite
from flydigi.domain.native import Snapshot
from flydigi.domain.sessions import Observation, Recovery, Review


QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
@QmlUncreatable("Provided by the selected controller")
class Gpa6Controller(QObject):
    """Own actions from the first status hint through verified readback.

    The port supplies connection-specific queueing and publishes the result
    to the surrounding Qt shell. It cannot change which draft was approved.
    """

    changed = Signal()
    profileReplacing = Signal()
    errorsChanged = Signal()

    def __init__(self, profile, port):
        super().__init__(profile)
        self.profile = profile
        self.session = profile.session
        self.port = port
        # A separate lighting session can predate the first full profile
        # read. Its replies still need their own operation token.
        self.lights = None
        self._selected = lambda: True
        self._live = Gpa6Live(self)
        self._live.changed.connect(self.changed)
        port.profileReplacing.connect(self.profileReplacing)
        self._view = None
        for editor in (profile.buttons, profile.macros, profile.sticks, profile.triggers,
                       profile.gyro, profile.tilt, profile.mouse):
            editor.changed.connect(self.errorsChanged)
        self._reload = self._rescan = None

    def bind(self, selected, *signals, lights=None, reload=None, rescan=None):
        self._rescan = rescan
        self._reload = reload
        self._selected = selected
        self.lights = lights
        for signal in signals:
            signal.connect(self.changed)

    def present(self, view):
        self._view = view

    @Property(Gpa6Live, constant=True)
    def live(self):
        return self._live

    @Slot(str, result=str)
    def featureName(self, key):
        return self._view.component(key)

    @Slot(str, result="QVariantMap")
    def featureProperties(self, key):
        return self._view.arguments(key)

    @Property(bool, notify=changed)
    def active(self):
        return self._view.selected() if self._view else self._selected()

    @Property(bool, notify=changed)
    def connected(self):
        return self.active and self._selected()

    @Property(bool, notify=changed)
    def loaded(self):
        return self.session.baseline is not None

    @Property(bool, notify=changed)
    def editable(self):
        return self.active and self.loaded and self._view.editable()

    @Property(bool, notify=changed)
    def busy(self):
        return bool(self.live.running) or self._view.busy()

    @property
    def restricted(self):
        return self._view.restricted

    @property
    def canRestore(self):
        return (self._view.restore is not None and self.connected and self.restoring
                and not (self.busy or self.dirty or self.reloadRequired))

    def restore(self, revision):
        if self.revision == revision and self.canRestore:
            self._view.restore(revision)

    @Property(bool, notify=changed)
    def restoring(self):
        return self._view.restoring()

    @Property(bool, notify=changed)
    def reloadRequired(self):
        return self.session.recovery != Recovery.NORMAL

    @Property(bool, notify=changed)
    def verifyRequired(self):
        return self.session.recovery in (Recovery.AWAY, Recovery.VERIFY, Recovery.CONFLICT)

    @Property(bool, notify=changed)
    def dirty(self):
        return self.profileDirty or self.lightingDirty

    @Property(bool, notify=changed)
    def canSwitch(self):
        return self.ready

    @Property(str, notify=changed)
    def mappingIssue(self):
        return self.profile.mappingIssue

    @Property(bool, notify=changed)
    def macroDraft(self):
        return self.profile.macros.draftDirty

    @Property(str, notify=changed)
    def message(self):
        return self._view.message()

    @Property(str, constant=True)
    def warning(self):
        return self._view.warning

    @Property(str, notify=changed)
    def hint(self):
        if self.verifyRequired:
            return "Check controller"
        if self.reloadRequired:
            return "Reload required"
        if self.repairing:
            return "Finish repairing the profile"
        if self.macroDraft:
            return "Update or discard the macro draft"
        if self.busy:
            return "Working…"
        if not self.loaded:
            return "Reading the active profile…"
        return "Profile " + str(self.slot) + (" · Unapplied changes" if self.profileDirty else "")

    @Slot(str, result=str)
    def editError(self, key):
        p = self.profile
        editors = {"buttons": (p.buttons,), "macros": (p.macros,), "triggers": (p.triggers,),
                   "gyro": (p.gyro, p.tilt), "sticks": (p.sticks, p.mouse)}
        return next((e.error for e in editors.get(key, ()) if e.error), "")

    @Slot()
    def checkAgain(self):
        if self.active and self.canReload:
            self.check_again()

    @Property(bool, notify=changed)
    def canReload(self):
        return (self.active and not self.live.running and self.port.canReload and self._reload is not None
                and (self.lights is None or not self.lights.writing))

    def reload(self, revision):
        if self.revision == revision and self.canReload:
            self._reload(revision)

    @Property(int, notify=changed)
    def slot(self):
        return self.session.slot + 1

    @Property(bool, notify=changed)
    def canWriteProfile(self):
        return self.can_write(lighting=False, save=True)

    @Property(bool, notify=changed)
    def canWriteLighting(self):
        return self.can_write(lighting=True, save=True)

    @Property(bool, notify=changed)
    def repairing(self):
        return bool(self.profile.mappingIssue)

    @property
    def revision(self):
        return self.session.revision

    @property
    def ready(self):
        return (self.connected and not self.live.running
                and self.session.recovery == Recovery.NORMAL and self.session.pending is None
                and self.session.slot >= 0 and self.session.active == self.session.slot
                and isinstance(self.session.baseline, Snapshot) and self.port.nativeReady)

    @Property(bool, notify=changed)
    def lightingDirty(self):
        return self.lights.dirty if self.lights is not None else self.profile.lightingDirty

    @Property(bool, notify=changed)
    def profileDirty(self):
        return self.profile.profileDirty

    def can_write(self, *, lighting, save):
        if not self.ready:
            return False
        if lighting:
            return (self.lights is None or self.lights.canWrite) and (save or self.lightingDirty)
        return (not self.profile.macros.draftDirty and not self.profile.mappingIssue
                and (save or self.profileDirty))

    def write(self, *, lighting, save, revision):
        if revision != self.revision or not self.can_write(lighting=lighting, save=save):
            return
        before = self.session.baseline
        if lighting:
            blob = self.lights.nativeBytes if self.lights is not None else self.profile.nativeConfig.lighting
            edit = EditorWrite.for_lighting(before, blob, save=save)
        else:
            candidate = self.profile.nativeConfig.freeze()
            if self.lights is None:
                # The integrated lighting draft is independent even when
                # Save will also commit previously applied RAM 4 changes.
                candidate = EditorWrite.for_lighting(candidate, before.block(4), save=False).candidate
            edit = EditorWrite(before, candidate, lighting=False, save=save)
        self.port.queueEdit(edit)

    def switch(self, slot, revision):
        if (revision == self.revision and self.ready and type(slot) is int
                and slot in range(4) and slot != self.session.slot):
            self.port.queueSwitch(self.session.baseline, slot)

    def check_again(self):
        if (not self.active or self.live.running or not self.verifyRequired
                or self.session.baseline is None or self.session.pending is not None):
            return
        if self._selected():
            self.port.queueVerification()
        elif self._rescan is not None:
            # Offline drafts have no handle. Only a reconnect can verify them.
            self._rescan()

    def status(self, state, *, lighting_dirty=False):
        if self.session.baseline is None or self.session.pending is not None:
            return
        observation = self.profile.observe(state, lighting_dirty=lighting_dirty)
        if observation == Observation.AWAY:
            self.port.nativeAway()
        elif observation == Observation.READ:
            self.port.queueVerification()

    def read(self, observed, *, preserve=False, verification=False, lighting_dirty=False,
             revision=None, destination=None):
        """Install a full read, or compare it against the retained draft.

        Only the exact switch destination or the still-current read can
        replace an editor. A recheck can also adopt unrelated clean domains.
        """
        if (not isinstance(observed, Snapshot) or observed.uid != self.session.uid
                or (destination is not None and observed.slot != destination)
                or (revision is not None and revision != self.revision)):
            self.port.nativeConflict()
            return False
        decision = Review.REPLACE
        if preserve:
            decision = self.session.review_external(
                observed, verification=verification,
                independent=frozenset({4}) if lighting_dirty else frozenset())
        if decision == Review.AWAY:
            self.port.nativeAway()
            return False
        if decision == Review.CONFLICT:
            self.port.nativeConflict()
            return False
        if decision != Review.KEEP:
            # Cancel gestures before changing any bytes. Synchronous Qt
            # slots can retire the connection or mutate the outgoing draft.
            owner = self.session.generation, self.revision
            self.port.profileReplacing.emit()
            if owner != (self.session.generation, self.revision):
                if owner[0] == self.session.generation:
                    self.port.nativeConflict()
                return False
            if decision == Review.MERGE:
                if not self.profile.merge(observed):
                    return False
            else:
                changed_slot = self.session.slot != observed.slot
                self.session.active = observed.slot
                self.profile.replace(observed, reset=changed_slot)
        self.port.nativeRead(observed, decision)
        return True

    def written(self, observed, *, submitted, written, saved=None, before=None):
        if not self.profile.merge(observed, submitted=submitted, written=written, saved=saved, before=before):
            self.port.nativeConflict()
            return False
        self.port.nativeRead(observed, Review.MERGE)
        return True
