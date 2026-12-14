# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""RGB lighting state.

Both native editors stage LGHT parameters. Legacy lighting plays frames,
so an effect change there regenerates the animation on the desktop.
"""

from PySide6.QtCore import (Property, QAbstractListModel, QModelIndex, QObject,
                            Qt, Signal, Slot)
from PySide6.QtQml import QmlElement

from flydigi import lighting
from flydigi.codecs import legacy
from flydigi.domain.sessions import EditSession
from .gpa6_lighting import Gpa6LightingDraft, LIGHT_EFFECTS

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

# Space Station's own effect ids and names, with how many colours each consumes.
EFFECTS = [
    ("Static", lighting.EFFECT_STATIC_SINGLE, 1),
    ("Static, multiple colours", lighting.EFFECT_STATIC_MULTI, lighting.MAX_COLOURS),
    ("Breathing", lighting.EFFECT_BREATHING, lighting.MAX_COLOURS),
    ("Flow", lighting.EFFECT_STREAMING, lighting.MAX_COLOURS),
    ("Rotation", lighting.EFFECT_ROTATION, lighting.MAX_COLOURS),
    ("Wave", lighting.EFFECT_WAVE, lighting.MAX_COLOURS),
    ("Flash", lighting.EFFECT_FLASH, lighting.MAX_COLOURS),
    ("Rainbow", lighting.EFFECT_RAINBOW, 0),
    ("Off", lighting.EFFECT_OFF, 0),
]

# The stored mode byte uses Space Station's numbering, not ours, so on load we
# cannot say which of our effects produced what is on the pad. Rather than
# claim one, the picker starts here: leave the frames alone until an effect is
# actually chosen.
KEEP_CURRENT = "(keep what is on the pad)"

EFFECT_NAMES = [KEEP_CURRENT] + [name for name, _id, _n in EFFECTS]

# A slower cycle is a larger stored number, which reads backwards on a control
# labelled "speed", so views show the inverse. The mapping lives here rather
# than in a view so both UIs invert it the same way.
CYCLE_MIN, CYCLE_MAX = 1, 30


def invert_cycle(value):
    """Map between stored cycle time and a speed control, in either direction."""
    return max(CYCLE_MIN, min(CYCLE_MAX, CYCLE_MAX + CYCLE_MIN - int(value)))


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
    """Up to five legacy colours or eight native colours per effect.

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
    """Controls shared by the standalone editor and a native profile owner.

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
        self._native = None
        self._legacy = None
        self._effect_index = 0
        self._apex6 = False
        self._palette_revision = 0
        self._colours = ColourListModel(self)
        self._colours.changed.connect(self._colours_changed)

    @property
    def _edited(self):
        return self._native.current if self._native else self._legacy

    @property
    def _can_edit(self):
        return self.loaded and (self._editable is None or self._editable())

    @Property(bool, notify=loadedChanged)
    def loaded(self):
        return self._edited is not None

    @Property(bool, notify=backendChanged)
    def apex6(self):
        return self._apex6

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
        if self._native:
            if not self._edit_native("colours", self._colours.colours()):
                self._colours.setColours(self._native.current.colours)
        elif self._legacy:
            index = self._effect_index - 1
            if 0 <= index < len(EFFECTS):
                self._legacy.apply_effect(EFFECTS[index][1], self._colours.colours())
            self._publish()

    def _publish(self):
        self._palette_revision += 1
        self.edited.emit(bytes(self._edited.blob))
        self.paletteChanged.emit()

    def _edit_native(self, field, value):
        if not self._can_edit:
            return False
        try:
            if not self._native.edit(field, value):
                return False
        except ValueError as exc:
            self.editRejected.emit(str(exc))
            return False
        if field == "mode":
            self._show_palette()
        self._publish()
        return True

    def _show_palette(self):
        self._colours.setColours(self._native.current.colours)
        self._colours.setAllowed(self._native.colour_limit)

    def replaceNative(self, blob):
        self._apex6 = True
        self._legacy = None
        self._native = Gpa6LightingDraft(blob, allow_sync=self._allow_sync) if blob is not None else None
        if self._native:
            self._show_palette()
        self._notify_loaded()

    def _notify_loaded(self):
        self.invalidatePicker()
        for signal in (self.backendChanged, self.loadedChanged, self.effectChanged,
                       self.brightnessChanged, self.cycleTimeChanged, self.gripSyncChanged):
            signal.emit()

    @Property("QStringList", notify=backendChanged)
    def effectNames(self):
        return list(LIGHT_EFFECTS if self._apex6 else EFFECT_NAMES)

    @Property(int, notify=effectChanged)
    def effect(self):
        return self._native.current.mode if self._native else self._effect_index

    @effect.setter
    def effect(self, value):
        value = int(value)
        if not self._can_edit or not 0 <= value < len(self.effectNames) or value == self.effect:
            return
        if self._native:
            if not self._edit_native("mode", value):
                return
            self.brightnessChanged.emit()
            self.cycleTimeChanged.emit()
        else:
            self._effect_index = value
            self._colours.setAllowed(EFFECTS[value - 1][2] if value else 1)
            self._colours_changed()
        self.effectChanged.emit()

    @Property(bool, notify=effectChanged)
    def hasBrightness(self):
        return not self._apex6 or self.effect != 0

    @Property(bool, notify=effectChanged)
    def hasSpeed(self):
        return not self._apex6 or self.effect in (2, 3, 4, 5)

    @Property(int, notify=brightnessChanged)
    def brightness(self):
        return self._edited.brightness if self._edited else 0

    @brightness.setter
    def brightness(self, value):
        value = max(0, min(self.brightnessMax, int(value)))
        if not self._can_edit or self.brightness == value:
            return
        if self._native:
            if not self._edit_native("brightness", value):
                return
        else:
            self._legacy.brightness = value
            self._publish()
        self.brightnessChanged.emit()

    @Property(int, notify=backendChanged)
    def brightnessMax(self):
        return 100 if self._apex6 else lighting.BRIGHTNESS_MAX

    @Property(int, notify=cycleTimeChanged)
    def cycleTime(self):
        """As stored on legacy controllers. Bigger is slower."""
        if self._apex6:
            return 100 - self.speed
        return self._legacy.cycle_time if self._legacy else CYCLE_MIN

    @cycleTime.setter
    def cycleTime(self, value):
        if self._apex6:
            self.speed = 100 - int(value)
            return
        value = max(CYCLE_MIN, min(CYCLE_MAX, int(value)))
        if not self._can_edit or self.cycleTime == value:
            return
        self._legacy.cycle_time = value
        self._publish()
        self.cycleTimeChanged.emit()

    @Property(int, notify=cycleTimeChanged)
    def speed(self):
        if self._apex6:
            return self._edited.speed if self._edited else 50
        return invert_cycle(self.cycleTime)

    @speed.setter
    def speed(self, value):
        if self._apex6:
            value = max(0, min(100, int(value)))
            if value != self.speed and self.loaded and self._edit_native("speed", value):
                self.cycleTimeChanged.emit()
        else:
            self.cycleTime = invert_cycle(value)

    @Property(int, notify=backendChanged)
    def speedMin(self):
        return 0 if self._apex6 else CYCLE_MIN

    @Property(int, notify=backendChanged)
    def speedMax(self):
        return 100 if self._apex6 else CYCLE_MAX

    @Property(bool, notify=gripSyncChanged)
    def gripSync(self):
        """Legacy LED byte 9 or the native LGHT vibration flag."""
        return bool(self._edited.grip_sync) if self._edited else False

    @gripSync.setter
    def gripSync(self, value):
        value = bool(value)
        if not self._can_edit or not self.hasGripSync or self.gripSync == value:
            return
        if self._native:
            if not self._edit_native("grip_sync", value):
                return
        else:
            self._legacy.grip_sync = value
            self._publish()
        self.gripSyncChanged.emit()


@QmlElement
class LightingModel(LightingEditor):
    """Own Apex and legacy lighting submissions and their verified replies."""

    dirtyChanged = Signal()
    infoChanged = Signal()
    writeStateChanged = Signal()

    # Legacy lighting shares the exact bank ID with the profile.
    writeRequested = Signal(bytes, bytes, bool, str, int)
    apex6WriteRequested = Signal(bytes, bytes, bool, str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._session = EditSession(byte_domain=4)
        self._reload_revision = None
        self.edited.connect(self._mark)
        self.backendChanged.connect(self.writeStateChanged)
        self._info = ""
        self._profile_blocked = False
        self.controller = None
        self._restoring = False

    @Property(bool, notify=writeStateChanged)
    def writing(self):
        return self._session.pending is not None

    @Property(bool, notify=writeStateChanged)
    def canWrite(self):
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
        self._session.active = slot
        self.backendChanged.emit()

    def legacyBaseline(self, uid, raw):
        if (self._apex6 or not self.loaded
                or (self._session.uid, self._session.raw) != (uid, raw)):
            return None
        return self._session.baseline

    def legacyProfileSaved(self, committed):
        if self.legacyBaseline(committed.uid, committed.raw) == committed.lighting:
            self._session.verified_bytes(committed.lighting, saved=True)
            self.dirtyChanged.emit()

    def profileSaved(self, slot):
        if self._apex6 and slot == self._session.raw:
            self._session.saved = True
            self._session.staged.pop(slot, None)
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
        self._session.select(self._session.uid, retain=True)
        self.backendChanged.emit()

    def clear(self, apex6=False, *, reloading=False):
        if reloading and self._apex6 == apex6 and self.loaded:
            # Keep the draft and palettes until the replacement arrives.
            self._reload_revision = self._session.revision
            return
        self._reload_revision = None
        self._session.select("")
        self._apex6 = apex6
        self._native = self._legacy = None
        self._effect_index = 0
        self._info = ""
        self._notify_loaded()
        self.infoChanged.emit()
        self.dirtyChanged.emit()

    def _open(self, blob, uid, slot, *, apex6):
        active = self._session.active
        if self._session.uid != uid or apex6 != self._apex6:
            self._session.select(uid)
            self._session.active = active
        self._reload_revision = None
        self._apex6 = apex6
        raw = bytes(blob)
        displayed = legacy.logical_slot(slot) if not apex6 and slot >= 0 else slot
        self._session.opened(raw, displayed, slot, contents=raw)

    @Property(bool, notify=dirtyChanged)
    def dirty(self):
        """Whether the edited config differs from what the pad last gave us.

        **A field, and it used to be a copy of the whole blob per read.** The
        LED blob is header plus every frame -- 380 bytes on this pad, 10 frames
        of 12 LEDs -- so deriving this in the getter meant allocating and
        comparing all of it once per binding that asked. The page has three
        such bindings -- the hint line, the Apply button and the Save button --
        and `dirtyChanged` re-runs the lot.

        Derived state is still the right design, so nothing has to remember to
        set a flag; what moved is *where* it is derived. `_mark` is the one
        place that does it, and see there for why that cannot go stale.
        """
        return self._session.dirty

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
        self._open(blob, uid, slot, apex6=False)
        self._native = None
        self._legacy = lighting.LedConfig(bytearray(blob), max(slot, 0))
        self._effect_index = 0
        # Seed from a lit LED, since frame 0 of a breath is black.
        self._colours.setColours([self._first_lit() or lighting.DEFAULT_COLOUR])
        self._colours.setAllowed(1)
        self._info = (
            f"{self._edited.frames} frames of {self._edited.leds_per_frame} LEDs, "
            f"protocol v{self._edited.version:#06x}. The pad has no effect "
            "generator — choosing an effect rewrites the frames it plays.")
        self._notify_loaded()
        self.infoChanged.emit()
        self.dirtyChanged.emit()

    @Slot(bytes, str, int)
    def apex6ConfigLoaded(self, blob, uid, slot):
        # A reconnect cannot discard edits. Explicit Reload covers only
        # the revision reviewed when that action was requested.
        if (self._apex6 and self.loaded and (uid, slot) == (self._session.uid, self._session.raw)
                and (self.writing or (not self.reloadPending
                     and (self.dirty or self._session.baseline == blob)))):
            return
        self._open(blob, uid, slot, apex6=True)
        self._info = "Lighting belongs to this profile. Applied changes may persist without an explicit save."
        self.replaceNative(blob)
        self.infoChanged.emit()
        self.dirtyChanged.emit()

    def _first_lit(self):
        for frame in range(self._edited.frames):
            for led in self._edited.frame(frame):
                if any(led):
                    return led
        return None

    @property
    def nativeBytes(self):
        return bytes(self._native.current.blob)

    def _mark(self, blob):
        self._session.edited(blob)
        self.dirtyChanged.emit()

    @Slot(bool)
    def write(self, save):
        if not self.canWrite:
            return
        if self._apex6 and self.controller is not None:
            self.controller.write(lighting=True, save=bool(save), revision=self.controller.revision)
            return
        self._submit(save)

    def submitNative(self, edit):
        # Independent passive lighting reads may predate the full snapshot.
        # The worker checks both baselines before making any change.
        self._submit(edit.save, candidate=edit.candidate.block(4))

    def _submit(self, save, candidate=None):
        # A second diff against the same baseline could omit bytes reverted
        # while this request is in flight. Editing remains available.
        job = self._session.submit(object(), bytes(self._edited.blob) if candidate is None else candidate)
        self.backendChanged.emit()
        signal = self.apex6WriteRequested if self._apex6 else self.writeRequested
        signal.emit(job.candidate, job.baseline, bool(save), job.uid, job.raw)

    def _finish(self, blob, uid, slot):
        # The worker port filters by operation ID before emitting its Qt
        # signal. Check the returned data and target independently here.
        job = self._session.pending
        if job is not None and (blob, uid, slot) == (job.candidate, job.uid, job.raw):
            return self._session.finish(job.token)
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
        self._session.verified_bytes(bytes(blob), saved=bool(saved))
        if self._native and self._native.verified(blob):
            self._show_palette()
            self.invalidatePicker()
            self.brightnessChanged.emit()
            self.cycleTimeChanged.emit()
        self.dirtyChanged.emit()
        self.backendChanged.emit()
        return True
