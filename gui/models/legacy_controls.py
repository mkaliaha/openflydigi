# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Legacy sticks, motion and button assignment controls."""
from PySide6.QtCore import Property, QAbstractListModel, QModelIndex, QObject, Qt, Signal, Slot
from PySide6.QtQml import QmlElement
from flydigi.codecs.legacy import curves, keys as legacy_keys, motion as legacy_motion
from flydigi.domain import controls
from .profile_common import Decodes, key_label

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


# "(default)" is not a target the pad stores -- it means "this key does what the
# shell says", which the pad encodes as 255 rather than as the key's own id.
DEFAULT_TARGET = "(default)"
TARGETS = [DEFAULT_TARGET] + legacy_keys.XINPUT_TARGETS

TURBO_MODES = [("While held", legacy_keys.TURBO_WHILE_HELD),
               ("Toggle", legacy_keys.TURBO_TOGGLE)]

TURBO_MAX_HZ = 40

# Physical grouping, so the list reads like the shell in your hands rather than
# like the key table's storage order.
KEY_CLUSTERS = [
    ("Face buttons", ["a", "b", "x", "y"]),
    ("D-pad", ["up", "down", "left", "right"]),
    ("Shoulders and triggers", ["lb", "rb", "lt", "rt", "m5", "m6"]),
    ("Sticks", ["thl", "thr"]),
    ("System", ["select", "start", "home"]),
    ("Paddles", ["m1", "m2", "m3", "m4"]),
]

CLUSTER_OF = {key: title for title, keys in KEY_CLUSTERS for key in keys}

# The curve presets, in the order a picker shows them. Space Station's own
# labels: the enum calls the middle two Quick and Slow, the UI does not.
CURVE_PRESETS = [("Default", controls.CURVE_DEFAULT),
                 ("Instant", controls.CURVE_QUICK),
                 ("Delay", controls.CURVE_SLOW),
                 ("Custom", controls.CURVE_CUSTOM)]

# Both are percentages, and both refuse their negative half -- see
# curves.BIPOLAR_MAX for why only one half has an encoding we trust.
STICK_MAX = curves.BIPOLAR_MAX

# Where the gyro can be pointed. Named the way Space Station names them --
# the stick first, the genre it suits in parentheses ("Left joystick (racing
# games)", "Right joystick (shooting games)") -- since the thing that actually
# moves belongs in the label and the genre is the hint. Mouse is not offered --
# the pad cannot do it, see controls.MOTION_TARGETS.
MOTION_TARGETS = [("Off", controls.MOTION_OFF),
                  ("Left stick (racing)", controls.MOTION_LEFT_STICK),
                  ("Right stick (aiming)", controls.MOTION_RIGHT_STICK)]

MOTION_ENABLE_TYPES = [("Press to toggle", controls.MOTION_CLICK),
                       ("While held", controls.MOTION_PRESS)]

# What may turn the gyro on. Every button the shell has, unlike a remap target:
# an enable key is read by the pad itself and never sent anywhere, so the
# paddles -- which XInput cannot carry -- are the best keys for it.
MOTION_NO_KEY = "(none)"


def motion_keys(profile):
    """The enable-key picker's entries, for the pad on screen.

    A function rather than the module constant it used to be: which buttons
    exist is the pad's business, and an index into this list is what the picker
    stores, so a stale list would write the wrong key rather than merely show
    one that is not there.
    """
    return [MOTION_NO_KEY] + list(profile.padKeys)


@QmlElement
class StickSideModel(QObject):
    """One stick's response curve.

    A single `changed` signal for the lot, because every field feeds the same
    compiler: moving the dead zone recomputes the bank, and choosing a preset
    moves the dead zone. Nothing here changes on its own.
    """

    changed = Signal()

    def __init__(self, profile, side):
        super().__init__(profile)
        self._profile = profile
        self._side = side
        self._decoded = Decodes(profile)

    def _read_stick(self):
        config = self._profile.config
        if config is None:
            return {"type": 0, "center": 0, "edge": 0, "circular": False,
                    "bank": list(curves.stick_bank()), "is_stick": True}
        return config.stick(self._side)

    def _stick(self):
        return self._decoded("stick", self._read_stick)

    def _set(self, **kwargs):
        config = self._profile.edited()
        if config is None:
            return
        config.set_stick(self._side, **kwargs)
        self.changed.emit()
        self._profile.markChanged()

    @Property(int, notify=changed)
    def curveType(self):
        """Index into CURVE_PRESETS, not the stored id."""
        stored = self._stick()["type"]
        return next((i for i, (_l, v) in enumerate(CURVE_PRESETS) if v == stored),
                    len(CURVE_PRESETS) - 1)

    @curveType.setter
    def curveType(self, value):
        index = max(0, min(len(CURVE_PRESETS) - 1, int(value)))
        self._set(curve_type=CURVE_PRESETS[index][1])

    @Property(int, notify=changed)
    def center(self):
        stick = self._stick()
        # 127 is the firmware's "this stick is mapped to something that is not a
        # stick" sentinel. Reporting it as a dead zone of 127 would be a lie, and
        # on a 0..100 slider an impossible one.
        return stick["center"] if stick["is_stick"] else 0

    @center.setter
    def center(self, value):
        self._set(center=max(0, min(STICK_MAX, int(value))))

    @Property(int, notify=changed)
    def edge(self):
        edge = self._stick()["edge"]
        return edge if edge <= STICK_MAX else 0

    @edge.setter
    def edge(self, value):
        self._set(edge=max(0, min(STICK_MAX, int(value))))

    @Property(bool, notify=changed)
    def circular(self):
        return bool(self._stick()["circular"])

    @circular.setter
    def circular(self, value):
        self._set(circular=bool(value))

    @Property("QVariantList", notify=changed)
    def bank(self):
        """The nine points the pad actually plays, for drawing the curve.

        Exposed because this is the only honest thing to plot: the polyline is
        what the user edits, but the bank is what the stick will do.

        Cached with the decode rather than rebuilt per read: this crosses into
        QML as a `QVariantList`, which is a conversion of nine values, and the
        page reads it on every notification whether or not the curve moved.
        """
        return self._decoded(
            "bank", lambda: [int(v) for v in self._stick()["bank"]])

    @Property(bool, notify=changed)
    def isStick(self):
        """False when this stick is bound to keyboard, mouse or d-pad.

        The curve fields mean nothing then, and the remapping that caused it is
        not something this app can edit yet -- so the page says so rather than
        offering controls that would write into a block the pad is ignoring.
        """
        return bool(self._stick()["is_stick"])

    def refresh(self):
        self._decoded.clear()
        self.changed.emit()


@QmlElement
class StickModel(QObject):
    """Both sticks."""

    def __init__(self, profile):
        super().__init__(profile)
        self._sides = {side: StickSideModel(profile, side)
                       for side in controls.SIDES}

    @Property(StickSideModel, constant=True)
    def left(self):
        return self._sides["left"]

    @Property(StickSideModel, constant=True)
    def right(self):
        return self._sides["right"]

    @Property("QStringList", constant=True)
    def presetNames(self):
        return [label for label, _value in CURVE_PRESETS]

    @Property(int, constant=True)
    def maximum(self):
        return STICK_MAX

    def side(self, name):
        return self._sides[name]

    def refresh(self):
        for side in self._sides.values():
            side.refresh()


@QmlElement
class MotionModel(QObject):
    """The gyro mapped onto a stick, stored in the open profile.

    One `changed` signal for the lot, as the sticks have: picking a target also
    moves the use mode, so no field here is independent of the others.
    """

    changed = Signal()
    # Separate from `changed`, which every slider move emits: the key list only
    # moves when the pad does, and rebuilding a combo box on each drag would be
    # the Repeater defect this project already paid for once.
    keyNamesChanged = Signal()

    def __init__(self, profile):
        super().__init__(profile)
        self._profile = profile
        self._decoded = Decodes(profile)

    def _read_motion(self):
        config = self._profile.config
        if config is None:
            # Space Station's own starting numbers, so a page with no profile
            # open shows the same sliders it will show a moment later.
            return {"target": controls.MOTION_OFF,
                    "enable_type": controls.MOTION_CLICK,
                    "keys": (None, None), "sensitivity": 50, "dead_zone": 15,
                    "use_mode": legacy_motion.MOTION_FPS}
        return config.motion()

    def _motion(self):
        # Thirteen properties on this model read through here, and one `changed`
        # invalidates all of them at once. Without the memo that was thirteen
        # decodes of the same eight bytes per knob move.
        return self._decoded("motion", self._read_motion)

    def _set(self, **kwargs):
        config = self._profile.edited()
        if config is None:
            return
        config.set_motion(**kwargs)
        self.changed.emit()
        self._profile.markChanged()

    @Property("QStringList", constant=True)
    def targetNames(self):
        return [label for label, _value in MOTION_TARGETS]

    @Property("QStringList", constant=True)
    def enableTypeNames(self):
        return [label for label, _value in MOTION_ENABLE_TYPES]

    @Property("QStringList", notify=keyNamesChanged)
    def keyNames(self):
        return [MOTION_NO_KEY] + [key_label(key) for key in self._profile.padKeys]

    @Property(int, constant=True)
    def maximum(self):
        return legacy_motion.MOTION_SENSITIVITY_MAX

    @Property(int, notify=changed)
    def target(self):
        """Index into MOTION_TARGETS, not the stored id."""
        stored = self._motion()["target"]
        return next((i for i, (_l, v) in enumerate(MOTION_TARGETS) if v == stored),
                    0)

    @target.setter
    def target(self, value):
        index = max(0, min(len(MOTION_TARGETS) - 1, int(value)))
        self._set(target=MOTION_TARGETS[index][1])

    @Property(bool, notify=changed)
    def enabled(self):
        """Whether the gyro drives anything -- what the page's controls hang on."""
        return self._motion()["target"] != controls.MOTION_OFF

    @Property(bool, notify=changed)
    def isMouse(self):
        """Set up on Windows to move the host's pointer, which this cannot do.

        Not a state this app can produce, and one a profile brought over from
        Space Station can be in. The page says so rather than showing Off,
        which is what the target combo has to fall back to.
        """
        return self._motion()["target"] == controls.MOTION_MOUSE

    @Property(int, notify=changed)
    def enableType(self):
        stored = self._motion()["enable_type"]
        return next((i for i, (_l, v) in enumerate(MOTION_ENABLE_TYPES)
                     if v == stored), 0)

    @enableType.setter
    def enableType(self, value):
        index = max(0, min(len(MOTION_ENABLE_TYPES) - 1, int(value)))
        self._set(enable_type=MOTION_ENABLE_TYPES[index][1])

    def _key_index(self, which):
        key = self._motion()["keys"][which]
        keys = motion_keys(self._profile)
        return keys.index(key) if key in keys else 0

    def _set_key(self, which, value):
        keys = motion_keys(self._profile)
        index = max(0, min(len(keys) - 1, int(value)))
        chosen = None if index == 0 else keys[index]
        keys = list(self._motion()["keys"])
        keys[which] = chosen
        self._set(keys=tuple(keys))

    @Property(int, notify=changed)
    def key(self):
        return self._key_index(0)

    @key.setter
    def key(self, value):
        self._set_key(0, value)

    @Property(int, notify=changed)
    def secondKey(self):
        return self._key_index(1)

    @secondKey.setter
    def secondKey(self, value):
        self._set_key(1, value)

    @Property(bool, notify=changed)
    def hasKey(self):
        """A mapping with no enable key is one nothing can switch on."""
        return any(key is not None for key in self._motion()["keys"])

    @Property(bool, notify=changed)
    def holdMode(self):
        """Whether the second enable key can be edited at all.

        The blob's format only carries a change to it under Hold -- Flydigi's
        writer assigns byte 7 inside that branch and re-emits what it read
        otherwise -- so offering the control under Click would be offering one
        that silently does nothing. Space Station reveals its second-key row on
        the same condition.
        """
        return self._motion()["enable_type"] == controls.MOTION_PRESS

    @Property(str, notify=changed)
    def strandedKey(self):
        """A second enable key that is live and cannot be reached from here.

        Empty unless the profile is on Click *and* byte 7 holds a key. That is
        the factory's own state -- it ships with D-pad Up there. Byte 7 is
        known to work on its own, measured with `tools/gyro-map-probe`, but
        that window was a *Hold* one; whether the firmware reads the second key
        under Click is not settled either way. So the page names the key rather
        than showing a control that might not write.
        """
        if self.holdMode:
            return ""
        second = self._motion()["keys"][1]
        return "" if second is None else key_label(second)

    @Property(int, notify=changed)
    def sensitivity(self):
        return self._motion()["sensitivity"]

    @sensitivity.setter
    def sensitivity(self, value):
        self._set(sensitivity=int(value))

    @Property(int, notify=changed)
    def deadZone(self):
        return self._motion()["dead_zone"]

    @deadZone.setter
    def deadZone(self, value):
        self._set(dead_zone=int(value))

    @Property(str, notify=changed)
    def useMode(self):
        """Shown and not offered: it follows the target, as it does in theirs."""
        return {legacy_motion.MOTION_FPS: "FPS",
                legacy_motion.MOTION_RACER: "Racing"}.get(self._motion()["use_mode"], "")

    def refresh(self):
        self._decoded.clear()
        self.changed.emit()


@QmlElement
class KeyMapModel(QAbstractListModel):
    """One row per physical key: what it sends, and its turbo."""

    KeyRole = Qt.UserRole + 1
    LabelRole = Qt.UserRole + 2
    TargetRole = Qt.UserRole + 3
    TargetIndexRole = Qt.UserRole + 4
    TurboRole = Qt.UserRole + 5
    TurboModeRole = Qt.UserRole + 6
    RemappedRole = Qt.UserRole + 7
    EditableRole = Qt.UserRole + 8
    ClusterRole = Qt.UserRole + 9
    # "macro", "keyboard", or empty. The two sentinels the key table can hold
    # that are not a key, kept apart from `TargetIndexRole` because a combo box
    # over the remap targets has no index for either.
    SpecialRole = Qt.UserRole + 10

    # Not `constant`: the row count is the number of buttons the pad has, and
    # that is not the same on every pad. A constant property would be cached by
    # QML for the life of the window and go on reporting the first pad's count.
    modelChangedSignal = Signal()

    def __init__(self, profile):
        super().__init__(profile)
        self._profile = profile
        self._decoded = Decodes(profile)

    def modelChanged(self):
        """The pad on screen is a different model, so every row may have moved.

        A full reset rather than a dataChanged: rows are being added or removed,
        and a view told only that its contents changed would keep delegates for
        keys the new pad does not have.
        """
        self.beginResetModel()
        self._decoded.clear()
        self.endResetModel()
        self.modelChangedSignal.emit()

    def roleNames(self):
        return {
            self.KeyRole: b"key",
            self.LabelRole: b"label",
            self.TargetRole: b"target",
            self.TargetIndexRole: b"targetIndex",
            self.TurboRole: b"turbo",
            self.TurboModeRole: b"turboMode",
            self.RemappedRole: b"isRemapped",
            self.EditableRole: b"isEditable",
            self.ClusterRole: b"cluster",
            self.SpecialRole: b"special",
        }

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._profile.padKeys)

    @Property(int, notify=modelChangedSignal)
    def count(self):
        return len(self._profile.padKeys)

    @Property("QStringList", constant=True)
    def targets(self):
        return list(TARGETS)

    @Property("QStringList", constant=True)
    def turboModes(self):
        return [label for label, _mode in TURBO_MODES]

    @Property(int, constant=True)
    def turboMax(self):
        return TURBO_MAX_HZ

    def _table(self):
        """Every row's (key, target, mode, frequency), decoded once."""
        config = self._profile.config

        def decode():
            if config is None:
                return [(key, key, legacy_keys.TURBO_OFF, 0)
                        for key in self._profile.padKeys]
            return [(key,) + tuple(config.mapping(key))
                    for key in self._profile.padKeys]

        return self._decoded("table", decode)

    def _row(self, row):
        """(key, target, mode, frequency) for a row, or None if out of range."""
        if not 0 <= row < len(self._profile.padKeys):
            return None
        return self._table()[row]

    def data(self, index, role=Qt.DisplayRole):
        row = index.row()
        if not 0 <= row < len(self._profile.padKeys):
            return None
        # The three roles that need only the key name are answered before the
        # table is touched. A view sweeping 23 rows across 9 roles asked for the
        # key table 207 times to fill in 23 rows' worth of labels; a third of
        # those questions never needed the profile at all.
        key = self._profile.padKeys[row]
        if role == self.KeyRole:
            return key
        if role in (self.LabelRole, Qt.DisplayRole):
            return key_label(key)
        if role == self.ClusterRole:
            return CLUSTER_OF.get(key, "Other")
        _key, target, mode, frequency = self._table()[row]
        if role == self.TargetRole:
            return target
        if role == self.TargetIndexRole:
            # Macro and keyboard bindings are real but not editable here, so
            # they show as default rather than being silently rewritten. The
            # row says which of the two it is through `SpecialRole` -- showing
            # "(default)" and nothing else was a lie about a key that runs a
            # macro, and the tooltip beside it named both possibilities because
            # the row could not tell them apart.
            if target == key and not frequency:
                return 0
            if target in legacy_keys.XINPUT_TARGETS:
                return legacy_keys.XINPUT_TARGETS.index(target) + 1
            return 0
        if role == self.SpecialRole:
            return target if target in ("macro", "keyboard") else ""
        if role == self.TurboRole:
            return frequency
        if role == self.TurboModeRole:
            return 1 if mode == legacy_keys.TURBO_TOGGLE else 0
        if role == self.RemappedRole:
            return target != key or bool(frequency)
        if role == self.EditableRole:
            return target == key or target in legacy_keys.XINPUT_TARGETS
        return None

    def setData(self, index, value, role=Qt.EditRole):
        role_setters = {
            self.TargetIndexRole: self.setTarget,
            self.TurboRole: self.setTurbo,
            self.TurboModeRole: self.setTurboMode,
        }
        setter = role_setters.get(role)
        if setter is None:
            return False
        setter(index.row(), int(value))
        return True

    def flags(self, index):
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable

    def _write(self, row, target_index=None, turbo=None, turbo_mode=None):
        entry = self._row(row)
        current_target = self.data(self.index(row, 0), self.TargetIndexRole)
        current_mode = self.data(self.index(row, 0), self.TurboModeRole)
        # After the reads above, because asking for a writable config is what
        # drops their cached decode -- see `ProfileModel.edited`.
        config = self._profile.edited()
        if entry is None or config is None:
            return
        key = entry[0]
        current_turbo = entry[3]

        target_index = current_target if target_index is None else target_index
        turbo = current_turbo if turbo is None else turbo
        turbo_mode = current_mode if turbo_mode is None else turbo_mode

        target = None if target_index == 0 else TARGETS[target_index]
        try:
            config.set_mapping(key, target, TURBO_MODES[turbo_mode][1], turbo)
        except ValueError as exc:
            self._profile.saveRefused.emit(str(exc))
            self.dataChanged.emit(self.index(row, 0), self.index(row, 0))
            return
        top_left = self.index(row, 0)
        self.dataChanged.emit(top_left, top_left)
        # Pointing a key away from its macro *deletes* the macro, in the backend
        # and on purpose: the key table and the macro page are read
        # independently, so a key left pointing elsewhere with a body still
        # behind it sends its new binding and plays the old macro underneath it
        # -- measured, M1 remapped to A over three X taps gives `press a`,
        # `x x x`, `release a`. So this write can remove a row from a list this
        # model does not own, and the Macros page has to be told or it goes on
        # offering a macro that is gone.
        self._profile.macros.refresh()
        self._profile.markChanged()

    @Slot(int, int)
    def setTarget(self, row, target_index):
        self._write(row, target_index=max(0, min(len(TARGETS) - 1, int(target_index))))

    @Slot(int, int)
    def setTurbo(self, row, frequency):
        self._write(row, turbo=max(0, min(TURBO_MAX_HZ, int(frequency))))

    @Slot(int, int)
    def setTurboMode(self, row, mode_index):
        self._write(row, turbo_mode=max(0, min(len(TURBO_MODES) - 1, int(mode_index))))

    @Slot(int, result=int)
    def turboAt(self, row):
        """The turbo rate on a row, without going through a delegate."""
        entry = self._row(row)
        return entry[3] if entry is not None else 0

    @Slot(int, result=str)
    def targetAt(self, row):
        """What a row currently sends, without going through a delegate."""
        entry = self._row(row)
        return entry[1] if entry is not None else ""

    @Slot(str, result=int)
    def rowForKey(self, key):
        try:
            return self._profile.padKeys.index(key)
        except ValueError:
            return -1

    def refresh(self):
        self._decoded.clear()
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(self.rowCount() - 1, 0))
