# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""RGB lighting state.

Both GPA6 editors stage LGHT parameters. Legacy lighting plays frames,
so an effect change there regenerates the animation on the desktop.
"""

from PySide6.QtCore import (Property, QAbstractListModel, QModelIndex, QObject,
                            Qt, Signal, Slot)
from PySide6.QtQml import QmlElement

from flydigi import lighting
from flydigi.codecs import legacy
from flydigi.domain.sessions import EditSession
from .gpa6_lighting import Gpa6LightingDraft
from .legacy_lighting import LegacyLightingDraft

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

def to_hex(colour):
    return "#{:02x}{:02x}{:02x}".format(*colour)


def from_hex(text):
    text = str(text).lstrip("#")
    # QML hands back "#AARRGGBB" whenever the colour carries an alpha channel.
    # The pad has no alpha, so drop it rather than reading the wrong bytes.
    if len(text) == 8:
        text = text[2:]
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


@QmlElement
class ColourListModel(QAbstractListModel):
    """Up to five legacy colours or eight GPA6 colours per effect.

    Colours stay as RGB tuples in Python and are converted to "#rrggbb" at the
    boundary, which QML reads as a colour directly and QtWidgets can parse.
    """

    ColourRole = Qt.UserRole + 1

    countChanged = Signal()
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._colours = [lighting.DEFAULT_COLOUR]
        self._allowed = 1

    def roleNames(self):
        return {self.ColourRole: b"colour"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._colours)

    def data(self, index, role=Qt.DisplayRole):
        if not 0 <= index.row() < len(self._colours):
            return None
        if role in (self.ColourRole, Qt.DisplayRole):
            return to_hex(self._colours[index.row()])
        return None

    @Property(int, notify=countChanged)
    def count(self):
        return len(self._colours)

    @Property(int, notify=countChanged)
    def allowed(self):
        """How many colours the chosen effect uses. Rainbow and Off use none."""
        return self._allowed

    @Property(bool, notify=countChanged)
    def canAdd(self):
        return len(self._colours) < self._allowed

    @Property(bool, notify=countChanged)
    def canRemove(self):
        return len(self._colours) > 1 and self._allowed > 1

    def colours(self):
        return list(self._colours)

    def setColours(self, colours):
        self.beginResetModel()
        self._colours = [tuple(c) for c in colours] or [lighting.DEFAULT_COLOUR]
        self.endResetModel()
        self.countChanged.emit()

    def setAllowed(self, allowed):
        """Trim if the newly chosen effect takes fewer colours than are shown."""
        self._allowed = int(allowed)
        trimmed = False
        if self._allowed and len(self._colours) > self._allowed:
            self.beginResetModel()
            del self._colours[self._allowed:]
            self.endResetModel()
            trimmed = True
        self.countChanged.emit()
        return trimmed

    @Slot(int, str)
    def setColour(self, row, text):
        if not 0 <= row < len(self._colours):
            return
        try:
            colour = from_hex(text)
        except ValueError:
            return
        if self._colours[row] == colour:
            return
        self._colours[row] = colour
        index = self.index(row, 0)
        self.dataChanged.emit(index, index, [self.ColourRole])
        self.changed.emit()

    @Slot()
    def add(self):
        if not self.canAdd:
            return
        row = len(self._colours)
        self.beginInsertRows(QModelIndex(), row, row)
        self._colours.append(lighting.suggest_colour(self._colours))
        self.endInsertRows()
        self.countChanged.emit()
        self.changed.emit()

    @Slot()
    def remove(self):
        if not self.canRemove:
            return
        row = len(self._colours) - 1
        self.beginRemoveRows(QModelIndex(), row, row)
        self._colours.pop()
        self.endRemoveRows()
        self.countChanged.emit()
        self.changed.emit()


@QmlElement
class LightingEditor(QObject):
    """Controls shared by the standalone editor and a GPA6 profile owner.

    An owner stages the edited bytes in its own session. The controls own
    neither write authority nor a second copy of the session baseline.
    """

    loadedChanged = Signal()
    effectChanged = Signal()
    brightnessChanged = Signal()
    cycleTimeChanged = Signal()
    gripSyncChanged = Signal()
    backendChanged = Signal()
    paletteChanged = Signal()
    edited = Signal(bytes)
    editRejected = Signal(str)

    def __init__(self, parent=None, *, allow_sync=True, editable=None):
        super().__init__(parent)
        self._allow_sync = allow_sync
        self._editable = editable
        self._draft = Gpa6LightingDraft(None, allow_sync=allow_sync)
        self._palette_revision = 0
        self._colours = ColourListModel(self)
        self._colours.changed.connect(self._colours_changed)

    @property
    def _edited(self):
        return self._draft.current

    @property
    def _can_edit(self):
        return self.loaded and (self._editable is None or self._editable())

    @Property(bool, notify=loadedChanged)
    def loaded(self):
        return self._edited is not None

    @Property(bool, notify=backendChanged)
    def profileLighting(self):
        return isinstance(self._draft, Gpa6LightingDraft)

    @Property(bool, constant=True)
    def hasGripSync(self):
        return self._allow_sync

    @Property(ColourListModel, constant=True)
    def colours(self):
        return self._colours

    @Property(int, notify=paletteChanged)
    def paletteRevision(self):
        return self._palette_revision

    def invalidatePicker(self):
        self._palette_revision += 1
        self.paletteChanged.emit()

    @Slot(int, int, str)
    def setColour(self, revision, index, text):
        """A picker owns one swatch in one mode of the displayed profile."""
        if (revision != self.paletteRevision or not self._can_edit
                or not self._colours.allowed or not 0 <= index <= self._colours.count):
            return
        if text and index < self._colours.count:
            self._colours.setColour(index, text)
            return
        colours = self._colours.colours()
        if not text and index < len(colours) and self._colours.canRemove:
            del colours[index]
        elif text and index == len(colours) and self._colours.canAdd:
            try:
                colours.append(from_hex(text))
            except ValueError:
                return
        else:
            return
        self._colours.setColours(colours)
        self._colours_changed()

    def _colours_changed(self):
        if not self._edit("colours", self._colours.colours()):
            self._show_palette()

    def _edit(self, field, value):
        if not self._can_edit:
            return False
        try:
            if not self._draft.edit(field, value):
                return False
        except ValueError as exc:
            self.editRejected.emit(str(exc))
            return False
        if field == "mode":
            self._show_palette()
        self._palette_revision += 1
        self.edited.emit(bytes(self._edited.blob))
        self.paletteChanged.emit()
        return True

    def _show_palette(self):
        self._colours.setColours(self._draft.colours)
        self._colours.setAllowed(self._draft.colour_limit)

    def replaceProfile(self, blob):
        self._draft = Gpa6LightingDraft(blob, allow_sync=self._allow_sync)
        if self.loaded:
            self._show_palette()
        self._notify_loaded()

    def rebaseProfile(self, blob):
        if self.profileLighting:
            self._draft.rebase(blob)

    def _notify_loaded(self):
        self.invalidatePicker()
        for signal in (self.backendChanged, self.loadedChanged, self.effectChanged,
                       self.brightnessChanged, self.cycleTimeChanged, self.gripSyncChanged):
            signal.emit()

    @Property("QStringList", notify=backendChanged)
    def effectNames(self):
        return list(self._draft.effect_names)

    @Property(int, notify=effectChanged)
    def effect(self):
        return self._draft.mode

    @effect.setter
    def effect(self, value):
        value = int(value)
        if self.effect != value and self._edit("mode", value):
            self.brightnessChanged.emit()
            self.cycleTimeChanged.emit()
            self.effectChanged.emit()

    @Property(bool, notify=effectChanged)
    def hasBrightness(self):
        return self._draft.has_brightness

    @Property(bool, notify=effectChanged)
    def hasSpeed(self):
        return self._draft.has_speed

    @Property(int, notify=brightnessChanged)
    def brightness(self):
        return self._edited.brightness if self._edited else 0

    @brightness.setter
    def brightness(self, value):
        value = max(0, min(self.brightnessMax, int(value)))
        if self.brightness != value and self._edit("brightness", value):
            self.brightnessChanged.emit()

    @Property(int, notify=backendChanged)
    def brightnessMax(self):
        return self._draft.brightness_max

    @Property(int, notify=cycleTimeChanged)
    def cycleTime(self):
        """As stored on legacy controllers. Bigger is slower."""
        return self._draft.cycle_time

    @cycleTime.setter
    def cycleTime(self, value):
        self.speed = self._draft.invert(int(value))

    @Property(int, notify=cycleTimeChanged)
    def speed(self):
        return self._draft.invert(self.cycleTime)

    @speed.setter
    def speed(self, value):
        value = max(self.speedMin, min(self.speedMax, int(value)))
        if self._draft.invert(value) != self.cycleTime and self._edit("speed", value):
            self.cycleTimeChanged.emit()

    @Property(int, notify=backendChanged)
    def speedMin(self):
        return self._draft.speed_min

    @Property(int, notify=backendChanged)
    def speedMax(self):
        return self._draft.speed_max

    @Property(bool, notify=gripSyncChanged)
    def gripSync(self):
        return bool(self._edited.grip_sync) if self._edited else False

    @gripSync.setter
    def gripSync(self, value):
        value = bool(value)
        if self.hasGripSync and self.gripSync != value and self._edit("grip_sync", value):
            self.gripSyncChanged.emit()


@QmlElement
class LightingModel(LightingEditor):
    """Project GPA6 profile lighting, or own a legacy LED byte session."""

    dirtyChanged = Signal()
    infoChanged = Signal()
    writeStateChanged = Signal()

    # Legacy lighting shares the exact bank ID with the profile.
    writeRequested = Signal(bytes, bytes, bool, str, int)

    def __init__(self, parent=None, *, allow_sync=True):
        super().__init__(parent, allow_sync=allow_sync)
        self._draft = LegacyLightingDraft()
        self._local = EditSession(byte_domain=4)
        self._reload_revision = None
        self.edited.connect(self._mark)
        self.backendChanged.connect(self.writeStateChanged)
        self._info = ""
        self._profile_blocked = False
        self._controller = None
        self._profile_flags = (False, False)
        self._restoring = False

    @property
    def controller(self):
        return self._controller

    @controller.setter
    def controller(self, controller):
        self._controller = controller
        self._editable = lambda: not self.profileLighting or controller.accept_lighting_input
        controller.changed.connect(self._project_profile)

    @property
    def _integrated(self):
        return self.profileLighting and self.controller is not None

    @property
    def _session(self):
        return self.controller.profile.session if self._integrated else self._local

    def _project_profile(self):
        if not self._integrated:
            return
        # Controller changes include mapping edits and read/write progress.
        # Only forward changes that affect the lighting draft's indicators.
        self.writeStateChanged.emit()
        flags = self.dirty, self.saveNeeded
        if self._profile_flags != flags:
            self._profile_flags = flags
            self.dirtyChanged.emit()

    @Property(bool, notify=writeStateChanged)
    def writing(self):
        return self.controller.writingLighting if self._integrated else self._local.pending is not None

    @Property(bool, notify=writeStateChanged)
    def canWrite(self):
        if self.profileLighting:
            return self._integrated and self.loaded and not self._restoring and self.controller.ready
        # A legacy reply carries the raw bank ID. The picker shows 0–3.
        return (self.loaded and not self.writing and not self._profile_blocked and not self._restoring
                and (self._session.slot < 0 or self._session.slot == self._session.active))

    @property
    def revision(self):
        return self._session.revision

    def setRestoreActive(self, active):
        self._restoring = active
        self.backendChanged.emit()

    def setProfileBlocked(self, blocked):
        # Command 166 also commits the running mapping. A slot comparison
        # alone cannot protect it while either editor is unverified.
        if self._profile_blocked != blocked:
            self._profile_blocked = blocked
            self.backendChanged.emit()

    def setActive(self, slot):
        if not self._integrated:
            self._local.active = slot
            self.backendChanged.emit()

    def legacyBaseline(self, uid, raw):
        if (self.profileLighting or not self.loaded
                or (self._session.uid, self._session.raw) != (uid, raw)):
            return None
        return self._session.baseline

    def legacyProfileSaved(self, committed):
        if self.legacyBaseline(committed.uid, committed.raw) == committed.lighting:
            self._session.verified_bytes(committed.lighting, saved=True)
            self.dirtyChanged.emit()

    @property
    def reloadPending(self):
        return self._reload_revision == self._session.revision

    def cancelReload(self):
        """A failed reload retires the user's approval to replace this draft."""
        self._reload_revision = None

    def cancelSelection(self):
        self.cancelReload()
        self.invalidatePicker()
        if not self._integrated:
            self._local.select(self._local.uid, retain=True)
        self.backendChanged.emit()

    def clearProfile(self):
        self._clear(Gpa6LightingDraft(None, allow_sync=self._allow_sync))

    def clear(self, *, reloading=False):
        if reloading and not self.profileLighting and self.loaded:
            # Keep the draft and palettes until the replacement arrives.
            self._reload_revision = self._session.revision
            return
        self._clear(LegacyLightingDraft())

    def _clear(self, draft):
        self._reload_revision = None
        self._local.select("")
        self._draft = draft
        self._info = ""
        self._notify_loaded()
        self.infoChanged.emit()
        self.dirtyChanged.emit()

    def _open_legacy(self, blob, uid, slot):
        active = self._local.active
        if self._local.uid != uid or self.profileLighting:
            self._local.select(uid)
            self._local.active = active
        self._reload_revision = None
        raw = bytes(blob)
        displayed = legacy.logical_slot(slot) if slot >= 0 else slot
        self._local.opened(raw, displayed, slot, contents=raw)

    @Property(bool, notify=dirtyChanged)
    def dirty(self):
        """Only edits to RAM 4 count, even when other profile domains are dirty."""
        return self.controller.profile.lightingDirty if self._integrated else self._local.dirty

    @Property(bool, notify=dirtyChanged)
    def saveNeeded(self):
        """Applied to the pad's memory, but not committed to flash.

        See ProfileModel.saveNeeded: binding the save button to `dirty` alone
        means applying a change immediately makes it impossible to keep.
        """
        return self._edited is not None and not self._session.saved

    @Property(str, notify=infoChanged)
    def info(self):
        return self._info

    # -- loading and writing -----------------------------------------------

    @Slot(bytes, str, int)
    def configLoaded(self, blob, uid="", slot=-1):
        draft = LegacyLightingDraft(blob, max(slot, 0))
        self._open_legacy(blob, uid, slot)
        self._draft = draft
        self._show_palette()
        self._info = (
            f"{self._edited.frames} frames of {self._edited.leds_per_frame} LEDs, "
            f"protocol v{self._edited.version:#06x}. The pad has no effect "
            "generator — choosing an effect rewrites the frames it plays.")
        self._notify_loaded()
        self.infoChanged.emit()
        self.dirtyChanged.emit()

    def replaceProfile(self, blob):
        self._reload_revision = None
        self._info = ("Lighting belongs to this profile. Applied changes may persist without an explicit save."
                      if blob is not None else "")
        super().replaceProfile(blob)
        self.infoChanged.emit()
        if not self._integrated:
            self.dirtyChanged.emit()

    def _mark(self, blob):
        if not self.profileLighting:
            self._local.edited(blob)
            self.dirtyChanged.emit()

    @Slot(bool)
    def write(self, save):
        if not self.canWrite:
            return
        if self._integrated:
            self.controller.write(lighting=True, save=bool(save), revision=self.controller.revision)
            return
        # A second diff against the same baseline could omit bytes reverted
        # while this request is in flight. Editing remains available.
        job = self._local.submit(object(), bytes(self._edited.blob))
        self.backendChanged.emit()
        self.writeRequested.emit(job.candidate, job.baseline, bool(save), job.uid, job.raw)

    def _finish(self, blob, uid, slot):
        # The worker port filters by operation ID before emitting its Qt
        # signal. Check the returned data and target independently here.
        job = self._local.pending
        if job is not None and (blob, uid, slot) == (job.candidate, job.uid, job.raw):
            return self._local.finish(job.token)
        return None

    @Slot(bytes, str, int)
    def writeFailed(self, blob, uid, slot):
        if self._finish(blob, uid, slot) is not None:
            self.backendChanged.emit()

    @Slot(bytes, bool, str, int)
    def confirmWritten(self, blob, saved, uid, slot):
        """Only confirm the submitted bytes. Later edits remain dirty."""
        if self._finish(blob, uid, slot) is None:
            return False
        self._local.verified_bytes(bytes(blob), saved=bool(saved))
        self.dirtyChanged.emit()
        self.backendChanged.emit()
        return True
