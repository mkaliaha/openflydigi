# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Profile state: the four slots, the open config, and the edits to it.

Buttons, vibration and triggers all live in the same profile blob, so they are
three views onto one `MappingConfig` rather than three pieces of independent
state -- that is why they share a dirty flag and a write button.

Dirty is derived, not tracked: the edited blob compared against what the pad
last gave us. The widget code needed a `_loading` guard because setting a
widget fired its own change signal straight back into the config; nothing here
writes back on refresh, so the guard is gone.
"""
from dataclasses import dataclass

from PySide6.QtCore import (Property, QAbstractListModel, QModelIndex, QObject,
                            Qt, QUrl, Signal, Slot)
from PySide6.QtQml import QmlElement
from flydigi import effects
from flydigi.codecs import legacy
from flydigi.codecs.gpa6 import blocks, migration, rules
from flydigi.codecs.gpa6.profiles import ProfileConfig
from flydigi.codecs.legacy import curves
from flydigi.codecs.legacy import keys as legacy_keys
from flydigi.codecs.legacy import layout
from flydigi.codecs.legacy import macros as macro_codec
from flydigi.codecs.legacy import motion as legacy_motion
from flydigi.domain import controls
from flydigi.domain.native import EditResult, Snapshot
from ..apex6 import ProfileWrite
from .apex6_buttons import Apex6ButtonsModel
from .apex6_analog import Apex6AnalogModel
from .apex6_macros import Apex6MacrosModel
from .apex6_haptics import Apex6HapticsModel
from .apex6_gyro import Apex6GyroModel
from .apex6_motion_mapping import Apex6MotionMappingModel
from .profile_common import Decodes, KEY_LABELS, key_label
# Keep the existing module-level imports available to Python callers.
from .macros import (MACRO_DEFAULT_INTERVAL, MACRO_EVENT_LABELS, MACRO_STEP_EVENTS,
                     MACRO_TYPES, RECORD_SECONDS, STEP_DELAY_MAX, MacroModel,
                     MacroStepsModel)

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1


def local_path(where):
    """Accept either a plain path or the file:// URL a QML FileDialog hands back."""
    text = str(where)
    if text.startswith("file:"):
        return QUrl(text).toLocalFile()
    return text

# "(default)" is not a target the pad stores -- it means "this key does what the
# shell says", which the pad encodes as 255 rather than as the key's own id.
DEFAULT_TARGET = "(default)"
TARGETS = [DEFAULT_TARGET] + legacy_keys.XINPUT_TARGETS

TURBO_MODES = [("While held", legacy_keys.TURBO_WHILE_HELD),
               ("Toggle", legacy_keys.TURBO_TOGGLE)]

# Effect ids as stored in the profile, using the same vocabulary as the live
# SetForceTrigger command. The whole of Flydigi's AdapterTriggerType, in their
# order, so the combo box index is the stored mode byte -- see flydigi/effects.py
# for what each one's parameters mean and where they land in the blob.
TRIGGER_MODES = [(effect.label, effect.mode) for effect in effects.EFFECTS]

TURBO_MAX_HZ = 40

# The pad stores a profile title as 20 bytes of UTF-16 and truncates anything
# longer without saying so. Enforced here rather than in a text field, so the
# limit holds whatever sets the title.
TITLE_MAX_CHARS = layout.TITLE_BYTES // 2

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

@QmlElement
class VibrationSideModel(QObject):
    """One grip motor's window.

    A single `changed` signal covers all four fields because the backend keeps
    min <= max by swapping them, so setting one can move another.
    """

    changed = Signal()

    def __init__(self, profile, side):
        super().__init__(profile)
        self._profile = profile
        self._side = side
        self._decoded = Decodes(profile)

    def _window(self):
        config = self._profile.config
        return self._decoded(
            "vibration",
            lambda: config.vibration(self._side) if config is not None else None)

    def _field(self, index):
        window = self._window()
        return window[index] if window is not None else 0

    def _set(self, **kwargs):
        config = self._profile.edited()
        if config is None:
            return
        config.set_vibration(self._side, **kwargs)
        self.changed.emit()
        self._profile.markChanged()

    @Property(bool, notify=changed)
    def enabled(self):
        return bool(self._field(0))

    @enabled.setter
    def enabled(self, value):
        self._set(enabled=bool(value))

    @Property(int, notify=changed)
    def minimum(self):
        return self._field(1)

    @minimum.setter
    def minimum(self, value):
        self._set(minimum=int(value))

    @Property(int, notify=changed)
    def maximum(self):
        return self._field(2)

    @maximum.setter
    def maximum(self, value):
        self._set(maximum=int(value))

    @Property(int, notify=changed)
    def scale(self):
        return self._field(3)

    @scale.setter
    def scale(self, value):
        self._set(scale=int(value))

    def refresh(self):
        self._decoded.clear()
        self.changed.emit()


@QmlElement
class VibrationModel(QObject):
    """Master switch plus the two grip motors."""

    enabledChanged = Signal()

    def __init__(self, profile):
        super().__init__(profile)
        self._profile = profile
        self._sides = {side: VibrationSideModel(profile, side)
                       for side in controls.SIDES}

    @Property(VibrationSideModel, constant=True)
    def left(self):
        return self._sides["left"]

    @Property(VibrationSideModel, constant=True)
    def right(self):
        return self._sides["right"]

    def side(self, name):
        return self._sides[name]

    @Property(bool, notify=enabledChanged)
    def enabled(self):
        config = self._profile.config
        return bool(config.vibration_enabled) if config is not None else False

    @enabled.setter
    def enabled(self, value):
        config = self._profile.edited()
        if config is None:
            return
        config.vibration_enabled = bool(value)
        self.enabledChanged.emit()
        self._profile.markChanged()

    def refresh(self):
        self.enabledChanged.emit()
        for side in self._sides.values():
            side.refresh()


@QmlElement
class EffectParamsModel(QAbstractListModel):
    """One row per knob the chosen trigger effect has.

    **A model rather than a list, because a list broke the knobs.** This was a
    `QVariantList` property built fresh on every read and notified by the same
    `changed` signal that moving a knob emits -- so moving a knob replaced the
    Repeater's model, and replacing a Repeater's model destroys its delegates.
    The delegate being destroyed was the one under the pointer, and it took the
    mouse grab with it. Driven with synthetic pointer events: a slider outside
    the Repeater reported `moved` forty times across a drag, the same slider
    inside it reported once. The knobs could not be dragged at all, only
    clicked, and `tests/qml/tst_triggers.qml` missed it by calling `moved(60)`
    on the control rather than dragging anything.

    A model that answers an edit with `dataChanged` leaves the delegates alone,
    which is the whole difference. The row *set* still changes when the effect
    does -- Racing has two knobs, Sniper five, General none -- and that is a
    reset, correctly, because those really are different rows.
    """

    KeyRole = Qt.UserRole + 1
    LabelRole = Qt.UserRole + 2
    DescriptionRole = Qt.UserRole + 3
    MinimumRole = Qt.UserRole + 4
    MaximumRole = Qt.UserRole + 5
    KindRole = Qt.UserRole + 6
    ValueRole = Qt.UserRole + 7

    def __init__(self, trigger):
        super().__init__(trigger)
        self._trigger = trigger
        self._rows = []

    def roleNames(self):
        # Not "from"/"to", which is what the list carried, because a role name
        # becomes a property on the delegate and `from` is a keyword in enough
        # contexts to be worth not finding out about.
        return {
            self.KeyRole: b"key",
            self.LabelRole: b"label",
            self.DescriptionRole: b"description",
            self.MinimumRole: b"minimum",
            self.MaximumRole: b"maximum",
            self.KindRole: b"kind",
            self.ValueRole: b"value",
        }

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.DisplayRole):
        row = index.row()
        if not 0 <= row < len(self._rows):
            return None
        param, value = self._rows[row]
        if role == self.KeyRole:
            return param.key
        if role in (self.LabelRole, Qt.DisplayRole):
            return param.label
        if role == self.DescriptionRole:
            return param.description
        if role == self.MinimumRole:
            return param.minimum
        if role == self.MaximumRole:
            return param.maximum
        if role == self.KindRole:
            return param.kind
        if role == self.ValueRole:
            return value
        return None

    def refresh(self):
        """Take the current effect's knobs, saying only what actually moved."""
        values = self._trigger._values()
        rows = [(param, values.get(param.key, param.default))
                for param in effects.effect(self._trigger._mode()).params]
        if rows == self._rows:
            return
        same_knobs = [param.key for param, _v in rows] == [
            param.key for param, _v in self._rows]
        if same_knobs and rows:
            self._rows = rows
            self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, 0),
                                  [self.ValueRole])
            return
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()


@QmlElement
class TriggerSideModel(QObject):
    """One trigger's stored adaptive effect and travel window."""

    changed = Signal()

    def __init__(self, profile, side):
        super().__init__(profile)
        self._profile = profile
        self._side = side
        self._decoded = Decodes(profile)
        self._params = EffectParamsModel(self)

    def _mode(self):
        config = self._profile.config
        return self._decoded(
            "mode",
            lambda: config.trigger_effect(self._side)[0] if config is not None else 0)

    def _values(self, mode=None):
        """One effect's knobs by name, as the vocabulary reads them out of the
        blob. `mode` defaults to the stored one; passing another asks what that
        effect would make of the same bytes, which is how switching effects
        keeps the numbers an earlier visit to it left behind.

        Only the stored reading is cached. The others are asked for once, by
        `effect`'s setter at the moment the picker moves, and caching a reading
        under an effect that is not the stored one would need the mode in the
        key for no benefit.
        """
        if mode is not None:
            return self._read_values(mode)
        return self._decoded("values", self._read_values)

    def _read_values(self, mode=None):
        config = self._profile.config
        if config is None:
            return {}
        stored_mode, params = config.trigger_effect(self._side)
        return effects.values(stored_mode if mode is None else mode, params,
                              config.trigger_bind(self._side))

    def _store(self, mode, values):
        config = self._profile.edited()
        if config is None:
            return
        params, bind = effects.stored(mode, values)
        config.set_trigger_effect(self._side, mode, params, bind)
        # Before `changed`, so a handler that reads the row model sees the knob
        # it just moved rather than the one before it.
        self._params.refresh()
        self.changed.emit()
        self._profile.markChanged()

    @Property(int, notify=changed)
    def effect(self):
        """Index into TRIGGER_MODES, not the stored id."""
        mode = self._mode()
        return next((i for i, (_l, m) in enumerate(TRIGGER_MODES) if m == mode), 0)

    @effect.setter
    def effect(self, value):
        index = max(0, min(len(TRIGGER_MODES) - 1, int(value)))
        mode = TRIGGER_MODES[index][1]
        # Written with what the new effect makes of the bytes already there:
        # its own numbers if it was chosen before, its defaults where the last
        # effect left something it cannot use. Writing the mode alone would
        # leave a frequency of 0 in a field the pad refuses at 0.
        self._store(mode, self._values(mode))

    @Property(EffectParamsModel, constant=True)
    def effectParams(self):
        """The chosen effect's knobs, in order, each ready to draw as a row.

        A model rather than named properties because the knobs are not the same
        from one effect to the next -- Racing has two, Sniper five, General none
        -- and a fixed pair of "start"/"strength" properties could only describe
        one of them honestly. `constant=True` because the model object never
        changes; what changes is its contents, which it reports itself.
        """
        return self._params

    @Slot(str, result=int)
    def paramValue(self, key):
        """One knob's stored value, by name. -1 when this effect has no such knob.

        The row model is how the page *draws* the knobs; this is how anything
        that already knows a key reads one, without asking for the whole list to
        find it. Nothing decodes here that `effectParams` has not decoded
        already -- both go through the same memoised reading.
        """
        param = next((p for p in effects.effect(self._mode()).params
                      if p.key == key), None)
        if param is None:
            return -1
        return self._values().get(key, param.default)

    @Slot(str, int)
    def setEffectParam(self, key, value):
        """Move one knob, keeping the rest -- read-modify-write of the block."""
        mode = self._mode()
        values = self._values()
        if key not in values:
            return
        # A copy: `_values` is memoised and hands out the cached dict itself.
        values = dict(values)
        values[key] = int(value)
        self._store(mode, values)

    # -- the stroke window -------------------------------------------------
    #
    # Space Station's "Stroke Setting": where the trigger starts registering and
    # where it reads full. It is the travel curve block at offset 123, and this
    # pad plays it -- measured with `tools/trigger-stroke-probe`, which gave one
    # trigger a 0..16 window and left the other alone: 17 distinct evdev values
    # against the control's 240, in the same sweep. The reported range stays
    # 0..255 either way, so what the window moves is the physical travel, not
    # what the game reads, exactly as Flydigi's own tooltip says.
    #
    # The neighbouring candidate is dead. `Param[0..1]` of the force-trigger
    # block at 195/196 carries the same pair on paper -- it is what Space
    # Station writes for a pad *with* adaptive triggers -- and the same probe
    # found it inert here, 238 against 239. Nor does their UI ever set it:
    # `triggerStrokeUsable` is `!supportAdaptTrigger`, so on a k5 the slider is
    # hidden, and `ForceTriggerConfigNormal` sends `[side, 0]` with no
    # parameters at all. Do not move this pair to 195/215.

    def _stroke(self, key):
        config = self._profile.config
        if config is None:
            return 0 if key == "zero" else 255
        return self._decoded(
            "curve", lambda: config.trigger_curve(self._side))[key]

    def _set_stroke(self, **kwargs):
        config = self._profile.edited()
        if config is None:
            return
        config.set_trigger_curve(self._side, **kwargs)
        self.changed.emit()
        self._profile.markChanged()

    @Property(int, notify=changed)
    def strokeStart(self):
        return self._stroke("zero")

    @strokeStart.setter
    def strokeStart(self, value):
        self._set_stroke(zero=int(value))

    @Property(int, notify=changed)
    def strokeEnd(self):
        return self._stroke("end")

    @strokeEnd.setter
    def strokeEnd(self, value):
        self._set_stroke(end=int(value))

    def refresh(self):
        self._decoded.clear()
        self._params.refresh()
        self.changed.emit()


@QmlElement
class TriggerModel(QObject):
    """The two triggers' per-profile settings."""

    def __init__(self, profile):
        super().__init__(profile)
        self._profile = profile
        self._sides = {side: TriggerSideModel(profile, side) for side in controls.SIDES}

    # No trigger-motor properties. The blob has a trigger-vibration block and
    # this pad has no such motors -- see MappingConfig.trigger_motor and the
    # note on the Triggers page. The switch that used to be here was writing a
    # byte nothing reads.

    @Property("QStringList", constant=True)
    def effectNames(self):
        return [label for label, _mode in TRIGGER_MODES]

    @Property(TriggerSideModel, constant=True)
    def left(self):
        return self._sides["left"]

    @Property(TriggerSideModel, constant=True)
    def right(self):
        return self._sides["right"]

    def side(self, name):
        return self._sides[name]

    def refresh(self):
        for side in self._sides.values():
            side.refresh()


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


@QmlElement
class ProfileListModel(QAbstractListModel):
    """The pad's profile slots, and the cache of what was read from each."""

    SlotRole = Qt.UserRole + 1
    TitleRole = Qt.UserRole + 2
    LoadedRole = Qt.UserRole + 3
    ActiveRole = Qt.UserRole + 4
    CurrentRole = Qt.UserRole + 5
    DirtyRole = Qt.UserRole + 6

    countChanged = Signal()
    activeChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._slots = []          # [{title, blob}]
        self._active = -1
        self._current = -1
        self._dirty_slot = -1

    def roleNames(self):
        return {
            self.SlotRole: b"slot",
            self.TitleRole: b"title",
            self.LoadedRole: b"loaded",
            self.ActiveRole: b"isActive",
            self.CurrentRole: b"isCurrent",
            self.DirtyRole: b"dirty",
        }

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._slots)

    @Property(int, notify=countChanged)
    def count(self):
        return len(self._slots)

    def data(self, index, role=Qt.DisplayRole):
        row = index.row()
        if not 0 <= row < len(self._slots):
            return None
        entry = self._slots[row]
        if role == self.SlotRole:
            return row
        if role in (self.TitleRole, Qt.DisplayRole):
            return entry["title"] or f"Profile {row + 1}"
        if role == self.LoadedRole:
            return entry["blob"] is not None
        if role == self.ActiveRole:
            return row == self._active
        if role == self.CurrentRole:
            return row == self._current
        if role == self.DirtyRole:
            return row == self._dirty_slot
        return None

    def setCount(self, count):
        self.beginResetModel()
        self._slots = [{"title": "", "blob": None} for _ in range(count)]
        self.endResetModel()
        self.countChanged.emit()

    def _touch(self, row):
        if 0 <= row < len(self._slots):
            index = self.index(row, 0)
            self.dataChanged.emit(index, index)

    def stored(self, cfg_id):
        if 0 <= cfg_id < len(self._slots):
            return self._slots[cfg_id]["blob"]
        return None

    def setStored(self, cfg_id, blob, title=None):
        if not 0 <= cfg_id < len(self._slots):
            return
        self._slots[cfg_id]["blob"] = blob if isinstance(blob, Snapshot) else bytes(blob)
        if title is not None:
            self._slots[cfg_id]["title"] = title
        self._touch(cfg_id)

    def setTitle(self, cfg_id, title):
        if 0 <= cfg_id < len(self._slots):
            self._slots[cfg_id]["title"] = title
            self._touch(cfg_id)

    def forget(self):
        """Drop cached profiles so the open one is re-read from the pad."""
        self.beginResetModel()
        for entry in self._slots:
            entry["blob"] = None
        self.endResetModel()

    @Property(int, notify=activeChanged)
    def active(self):
        return self._active

    def setActive(self, cfg_id):
        previous, self._active = self._active, int(cfg_id)
        self._touch(previous)
        self._touch(self._active)
        self.activeChanged.emit()

    @Property(int, notify=activeChanged)
    def current(self):
        return self._current

    def setCurrent(self, cfg_id):
        previous, self._current = self._current, int(cfg_id)
        self._touch(previous)
        self._touch(self._current)

    def setDirtySlot(self, cfg_id):
        previous, self._dirty_slot = self._dirty_slot, int(cfg_id)
        if previous != self._dirty_slot:
            self._touch(previous)
            self._touch(self._dirty_slot)


@dataclass(frozen=True)
class LegacyProfileWrite:
    """One submission, passed unchanged to the worker and back."""

    cfg_id: int
    blob: bytes
    previous: bytes
    save: bool
    uid: str
    active: int
    raw: int


@dataclass(frozen=True, eq=False)
class LegacySwitchCopy:
    cfg_id: int
    uid: str
    reviewed: bytes


@dataclass(frozen=True, eq=False)
class LegacyReset:
    cfg_id: int
    uid: str
    revision: int
    all_slots: bool


@QmlElement
class ProfileModel(QObject):
    """The open profile, and the edits held against it.

    Edits live only in the open config, so selecting another slot drops them --
    the same behaviour the widget app had.
    """

    cfgIdChanged = Signal()
    titleChanged = Signal()
    dirtyChanged = Signal()
    editsChanged = Signal()  # excludes the periodic active-slot notification
    loadedChanged = Signal()
    writingChanged = Signal()

    # These mirror the worker's slot signatures exactly, so wiring is a
    # straight connect with no adapter in between.
    writeRequested = Signal(object)  # LegacyProfileWrite
    apex6WriteRequested = Signal(object)  # ProfileWrite
    loadRequested = Signal(int)
    loadCurrentRequested = Signal(object)
    resetRequested = Signal(object)      # LegacyReset
    switchCopyRequested = Signal(object) # LegacySwitchCopy
    restoreFailed = Signal(str)
    saveRefused = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._edited = None
        self._cfg_id = -1
        self._current_read = None
        self._reload_required = False
        self._reload_revision = None
        self._reading_slot = None
        self._staged = {}
        self._saved = True
        self._generation = 0
        self._dirty = False
        self._legacy_pending = None
        self._maintenance_pending = None
        self._native_pending = None
        self._uid = ""
        # Which pad's buttons these pages are editing. The Apex 5 until told
        # otherwise, because that is the only model this project drives and a
        # window with no device chosen yet still has to draw something.
        self._model_code = "k5"
        self._slots = ProfileListModel(self)
        self._keys = KeyMapModel(self)
        self._macros = MacroModel(self)
        self._vibration = VibrationModel(self)
        self._triggers = TriggerModel(self)
        self._sticks = StickModel(self)
        self._motion = MotionModel(self)
        self._native_buttons = Apex6ButtonsModel(self)
        self._native_sticks = Apex6AnalogModel(self, "stick")
        self._native_triggers = Apex6AnalogModel(self, "trigger")
        self._native_macros = Apex6MacrosModel(self)
        self._native_haptics = Apex6HapticsModel(self)
        self._native_gyro = Apex6GyroModel(self)
        self._native_tilt = Apex6MotionMappingModel(self, "tilt_stick")
        self._native_mouse = Apex6MotionMappingModel(self, "stick_mouse")

    # -- which pad's buttons ------------------------------------------------
    #
    # A key list is a property of the model on the other end, not a constant:
    # the Apex 5 has no C and no Z, and every Vader declares both. Anything
    # that walks "every key" -- the remap table, the gyro's enable-key picker,
    # the macro binder, reset-all -- has to walk that pad's keys or it reports
    # success over buttons it never touched.
    #
    # Held here rather than in each sub-model because they all already have a
    # reference to this one, and because one source of truth is what keeps the
    # table, the picker and the reset in step with each other.

    keysChanged = Signal()

    @property
    def padKeys(self):
        """The physical keys of the pad on screen, as backend key names.

        Not `keys`: that name is already the Q_PROPERTY handing QML the
        KeyMapModel, and shadowing it made every row count ask a list model for
        its length. Python-side only -- QML gets `keyLabels`.
        """
        return legacy_keys.keys_for(self._model_code)

    @Property(str, notify=keysChanged)
    def modelCode(self):
        return self._model_code

    @modelCode.setter
    def modelCode(self, code):
        """Set from the device picker's selection. See `App._pad_selected`.

        Nothing happens when the code has not moved, since every key-facing
        view rebuilds on this and switching between two Apex 5s must not.
        """
        code = code or "k5"
        if code == self._model_code:
            return
        self._model_code = code
        self._keys.modelChanged()
        self._macros.modelChanged()
        self._motion.keyNamesChanged.emit()
        self.keysChanged.emit()

    @Property(bool, notify=keysChanged)
    def apex6(self):
        return self._model_code == "k6"

    def clear(self, uid=""):
        """A new controller has its own active slot, cache and pending reads."""
        self._current_read = None
        self._reload_required = False
        self._reload_revision = None
        self._reading_slot = None
        self._staged = {}
        self._uid = uid
        self._replace(None)
        self._legacy_pending = None
        self._maintenance_pending = None
        self._native_pending = None
        self.writingChanged.emit()
        self._native_buttons.clear()
        self._native_sticks.clear()
        self._native_triggers.clear()
        self._native_haptics.refresh()
        self._native_gyro.refresh()
        self._native_tilt.refresh()
        self._native_mouse.refresh()
        self._cfg_id = -1
        self._saved = True
        self._slots.setCount(self._slots.count)
        self._slots.setActive(-1)
        self._slots.setCurrent(-1)
        self._slots.setDirtySlot(-1)
        self.cfgIdChanged.emit()
        self.loadedChanged.emit()
        self.titleChanged.emit()
        self.markChanged()

    def _snapshot(self):
        return self._edited.freeze() if self.apex6 else legacy.pack_config(self._edited)

    @Slot(int)
    def loadFailed(self, cfg_id):
        self._finish_read(cfg_id)

    def _finish_read(self, cfg_id):
        if self._reading_slot != cfg_id:
            return
        self._reading_slot = None
        if not self.reloadRequired and self._current_read is None and self._cfg_id != cfg_id:
            self._request_slot()

    def cancelSelection(self):
        """Do not enqueue a follow-up read on a disconnected handle."""
        self._current_read = None
        self._reading_slot = None

    def _request_slot(self):
        # Reading is also the switch. Coalesce clicks while one is in
        # flight, then issue only the final choice if it is still needed.
        if self._reading_slot is None:
            self._reading_slot = self._cfg_id
            self.loadRequested.emit(self._cfg_id)

    @Property(bool, notify=cfgIdChanged)
    def reloadRequired(self):
        return self._reload_required

    def requireReload(self, cfg_id):
        # A second picker click changes cfgId while the first A2 is still
        # outstanding. An uncertain reply must cancel the queued switch too.
        if cfg_id not in (self._cfg_id, self._reading_slot):
            return False
        self.cancelSelection()
        self._reload_required = True
        self.setActive(-1)
        return True

    def reloadActive(self, cfg_id):
        """Read the native active slot without switching back to a cached one."""
        if self._current_read is not None or self._reading_slot is not None:
            return  # The outstanding read already includes the whole profile.
        if self.reloadRequired:
            # A second failure must not cost the user their local drafts.
            self._request_current()
            return
        self._slots.forget()
        self._slots.setActive(cfg_id)
        self._load(cfg_id, current=True)

    def apex6LightingWritten(self, result: EditResult, uid):
        slot, blob = result.slot, result.data
        if (self.apex6 and self._edited is not None and self._cfg_id == slot
                and self._edited.source["uid"] == uid):
            self._edited.lighting = bytes(blob)
            stored = self._slots.stored(slot)
            if stored is not None:
                baseline = ProfileConfig.thaw(stored)
                baseline.lighting = bytes(blob)
                if result.after is not None and result.before is not None:
                    # The slot may have been remapped on the pad since it
                    # was opened. Never infer what was saved from that cache.
                    before, after = result.before.blocks(), result.after.blocks()
                    self._edited.source = result.after.source()
                    baseline.source = result.after.source()
                    refresh = False
                    for ram, original, draft in (
                            (5, baseline.mapping.blob, self._edited.mapping.blob),
                            (6, baseline.motors.blob, self._edited.motors.blob)):
                        if after[ram] == original:
                            continue
                        if draft == original:
                            draft[:] = after[ram]
                            if ram == 5:
                                self._discard_motion_drafts()
                            refresh = True
                        elif before[ram] != original and draft != after[ram]:
                            # Our draft and the controller both changed this
                            # domain. Applying the old draft would lose an edit.
                            self.requireReload(slot)
                        original[:] = after[ram]
                    if refresh:
                        self._generation += 1
                        self._refresh_native()
                self._slots.setStored(slot, baseline.freeze(), self.title)
            self._saved = result.save_acknowledged
            self.markChanged()

    @property
    def nativeConfig(self):
        return self._edited if self.apex6 else None

    allowNativeDisable = True

    @property
    def mappingFeaturesAvailable(self):
        package = self.nativeConfig
        return package is not None and blocks.supports_mapping_features(package.source["format_versions"][1])

    @Property(bool, notify=loadedChanged)
    def nativePlaybackLimits(self):
        return self.nativeConfig is not None and rules.from_info(self.nativeConfig.source).measured

    def mappingFeatureConfig(self):
        package = self.nativeConfig
        return migration.mapping_feature_config(package.mapping.blob, package.source["format_versions"][1], package.cfg_id)

    def setNativeMapping(self, config):
        if self.nativeConfig is not None and not self.reloadRequired:
            stored = self._slots.stored(self._cfg_id)
            if stored is not None:
                migration.restore_draft_layout(config, ProfileConfig.thaw(stored).mapping)
            self._edited.mapping = config
            self._generation += 1
            self._refresh_native()
            self.markChanged()

    def setNativeHaptics(self, config):
        if self.nativeConfig is not None and not self.reloadRequired:
            # Publish both domains before notifying any of their shared views.
            self._edited.motors = config.motors
            self.setNativeMapping(config.mapping)

    @Property(Apex6ButtonsModel, constant=True)
    def nativeButtons(self):
        return self._native_buttons

    @Property(Apex6AnalogModel, constant=True)
    def nativeSticks(self):
        return self._native_sticks

    @Property(Apex6AnalogModel, constant=True)
    def nativeTriggers(self):
        return self._native_triggers

    @Property(Apex6MacrosModel, constant=True)
    def nativeMacros(self):
        return self._native_macros

    @Property(Apex6HapticsModel, constant=True)
    def nativeHaptics(self):
        return self._native_haptics

    @Property(Apex6GyroModel, constant=True)
    def nativeGyro(self):
        return self._native_gyro

    @Property(Apex6MotionMappingModel, constant=True)
    def nativeTilt(self):
        return self._native_tilt

    @Property(Apex6MotionMappingModel, constant=True)
    def nativeMouse(self):
        return self._native_mouse

    def _refresh_native(self):
        for editor in (self._native_buttons, self._native_sticks,
                       self._native_triggers, self._native_macros, self._native_haptics,
                       self._native_gyro, self._native_tilt, self._native_mouse):
            editor.refresh()

    def _discard_motion_drafts(self):
        self._native_tilt.discardDraft()
        self._native_mouse.discardDraft()

    @Property(bool, notify=writingChanged)
    def writing(self):
        return (self._native_pending is not None or self._legacy_pending is not None
                or self._maintenance_pending is not None)

    @Slot(object)
    def apex6WriteFailed(self, request):
        if request is self._native_pending:
            self._native_pending = None
            self.writingChanged.emit()

    def apex6Written(self, request, observed):
        """Install the actual conversion while preserving later domain edits."""
        if request is not self._native_pending:
            return False
        self._native_pending = None
        slot = self._cfg_id
        if (self.nativeConfig is None or observed.slot != slot
                or observed.uid != self._edited.source["uid"]):
            self.writingChanged.emit()
            return False

        # A late edit is relative to the submitted draft. The verified
        # result becomes its new baseline, never a prediction made in Qt.
        submitted = request.candidate
        verified = ProfileConfig.thaw(observed)
        refresh = False
        if self._edited.mapping.blob == submitted.block(5):
            if self._edited.mapping.blob != verified.mapping.blob:
                self._edited.mapping = verified.mapping
                refresh = True
            self._discard_motion_drafts()
        if (self._edited.motors.blob == submitted.block(6)
                and self._edited.motors.blob != verified.motors.blob):
            self._edited.motors = verified.motors
            refresh = True
        self._edited.source = observed.source()
        self._slots.setStored(slot, observed, self.title)
        self._saved = request.save
        if refresh:
            self._generation += 1
            self._refresh_native()
        self.markChanged()
        self.writingChanged.emit()
        return True

    @Property("QStringList", notify=keysChanged)
    def keyLabels(self):
        """Every key of this pad, labelled, in the order a UI should show them."""
        return [key_label(key) for key in self.padKeys]

    # `config` is a plain attribute, not a Q_PROPERTY: MappingConfig is not a
    # QObject and has no business crossing into QML. The sub-models reach it
    # from Python only.
    @property
    def config(self):
        """The open config, to read from. See `edited` for writing to it."""
        # Legacy sub-models are deliberately inert until each editor has a
        # native adapter. The complete package still lives in this model.
        return None if self.apex6 else self._edited

    @property
    def generation(self):
        """How many times the open profile's bytes may have moved.

        What `Decodes` memoises against. It is deliberately an over-estimate --
        it counts writes handed out, not writes that changed anything -- because
        a cache that is dropped too often is slow and one that is kept too long
        is wrong.
        """
        return self._generation

    def edited(self):
        """The open config, to write to. Returns None when none is open.

        Handing the config out for writing is what invalidates every decode
        cached against it, so a mutator that goes through here cannot forget to
        invalidate. Readers use `config`; anything about to call a `set_*` uses
        this. The difference is load-bearing rather than stylistic, and a
        mutator that reads through `config` instead will leave stale values on
        screen until the next unrelated edit.
        """
        self._generation += 1
        return self.config

    def _replace(self, config):
        """Swap the open profile out. Nothing else may assign `_edited`.

        The generation moves *before* any notification goes out, because the
        emissions below reach QML synchronously: a binding that re-read during
        `_open` would otherwise be served the previous profile's cached decode
        as though it were current.
        """
        self._edited = config
        self._generation += 1
        # Explicit reload/profile/controller switches discard drafts;
        # reconnect with dirty edits never calls _replace.
        self._discard_motion_drafts()
        self._native_macros.clear()

    @Property(ProfileListModel, constant=True)
    def slots(self):
        return self._slots

    @Property(KeyMapModel, constant=True)
    def keys(self):
        return self._keys

    @Property(MacroModel, constant=True)
    def macros(self):
        return self._macros

    @Property(VibrationModel, constant=True)
    def vibration(self):
        return self._vibration

    @Property(TriggerModel, constant=True)
    def triggers(self):
        return self._triggers

    @Property(StickModel, constant=True)
    def sticks(self):
        return self._sticks

    @Property(MotionModel, constant=True)
    def motion(self):
        return self._motion

    @Property(int, notify=cfgIdChanged)
    def cfgId(self):
        return self._cfg_id

    @Property(bool, notify=loadedChanged)
    def loaded(self):
        return self._edited is not None

    @Property(bool, notify=dirtyChanged)
    def dirty(self):
        """Whether the open profile or a native macro draft has unapplied edits.

        Drafts count toward reconnect preservation. Only Update macro
        validates and installs the new recording in the profile.

        **A field, and it used to be an 840-byte compare per read.** Derived
        state is still the right design -- nothing has to remember to set a flag
        -- but deriving it inside the getter meant every reader paid for it, and
        the readers are not few: `hint` consults it, `ProfileFooter` reads it
        three times, and the footer is on seven pages that are all alive at
        once. `_recompute_dirty` does the comparison once, where the bytes move.
        """
        return self._dirty

    def _recompute_dirty(self):
        self._dirty = (self._edited is not None and self._cfg_id >= 0
                       and ((self.apex6 and self._native_macros.draftDirty)
                            or self._snapshot() != self._slots.stored(self._cfg_id)))
        return self._dirty

    @Property(bool, notify=cfgIdChanged)
    def canSaveToFlash(self):
        """Whether committing to flash would reach the profile being edited.

        Command 166 carries a version and nothing else -- the SDK's
        SaveCurrentMappingConfigCommandFactory sets only array[5..6], while the
        slot-addressed variant is a different command (171, array[7] = cfgId).
        So 166 commits whichever config the pad is *running*. Opening a profile
        switches the pad to it, so the two usually agree -- but the pad has its
        own profile button, and the running slot can change underneath the app
        between status reads. Saving then would write the wrong slot to flash
        while reporting success.
        """
        return (self._cfg_id >= 0 and self._cfg_id == self._slots.active
                and not self.reloadRequired and (not self.apex6 or self.loaded))

    @Property(bool, notify=cfgIdChanged)
    def canApply(self):
        """Reading back an inactive profile would switch the controller."""
        return self.canSaveToFlash

    @Property(str, notify=dirtyChanged)
    def macroWarning(self):
        return self.config.macro_warning if self.config is not None else ""

    @Property(bool, notify=dirtyChanged)
    def saveNeeded(self):
        """Applied to the pad's memory, but not committed to flash.

        Distinct from `dirty`, and the reason saving is not simply "dirty" as
        well: once a change has been applied there is nothing left to apply,
        but it is still only in working memory and dies when the pad sleeps.
        Binding the save button to `dirty` made it impossible to keep a change
        you had just applied.
        """
        return self._edited is not None and not self._saved

    @Property(str, notify=titleChanged)
    def title(self):
        if self.apex6:
            return f"Profile {self._cfg_id + 1}" if self._edited else ""
        return self._edited.title if self._edited else ""

    @title.setter
    def title(self, value):
        if self.apex6:
            return
        value = str(value)[:TITLE_MAX_CHARS]
        if self._edited is None or self._edited.title == value:
            return
        self.edited().title = value
        self.titleChanged.emit()
        self.markChanged()

    @Property(int, constant=True)
    def titleMaxChars(self):
        return TITLE_MAX_CHARS

    @Property(str, notify=dirtyChanged)
    def hint(self):
        if self.apex6:
            return ("Reload from pad to verify the active profile." if self.reloadRequired else
                    "Select a profile to read it." if not self.loaded else
                    "Profile changed on the pad. Reload before applying edits." if not self.canSaveToFlash else
                    "Update or discard the draft on the Macros page before applying." if self._native_macros.draftDirty else
                    "Unapplied edits. Applied changes may persist without saving." if self.dirty else
                    "Applied changes may persist without saving. Save commits the active profile.")
        if isinstance(self._maintenance_pending, LegacySwitchCopy):
            return "Copying to Switch…"
        if isinstance(self._maintenance_pending, LegacyReset):
            return "Restoring factory settings…"
        if self.reloadRequired:
            return "Profile state unverified. Reload from the controller before editing."
        if self._edited is None:
            return "Reading this profile from the pad…"
        if self._legacy_pending is not None:
            return "Saving profile…" if self._legacy_pending.save else "Applying profile…"
        if not self.canSaveToFlash:
            return ("Switch to the edited profile before applying or saving. "
                    "The pad commits whichever profile it is running.")
        if self.modelCode == "f5" and (self.dirty or self.saveNeeded):
            return ("Apply stages changes in memory. Use Apply and save for macro playback."
                    if self.dirty else "In memory only. Use Apply and save for macro playback.")
        if self.dirty:
            return ("Unsaved changes. Apply takes effect now; "
                    "saving also keeps it across a power cycle.")
        if self.saveNeeded:
            return ("Applied, but only to the pad's memory — it will be lost "
                    "when the pad sleeps. Save to keep it.")
        return "Matches what is on the pad."

    # -- selection and loading ---------------------------------------------

    @Slot(int)
    def setSlotCount(self, count):
        self._slots.setCount(count)

    @Slot(int)
    def select(self, cfg_id):
        if self.reloadRequired or self._maintenance_pending is not None:
            return
        self._load(cfg_id, current=False)

    def _load(self, cfg_id, *, current):
        cfg_id = int(cfg_id)
        if not 0 <= cfg_id < self._slots.count:
            return
        if not current:
            self._current_read = None
        # Re-selecting the open profile would rebuild it from the cached blob
        # and throw away every unsaved edit -- silently, with no device traffic
        # to hint at it. A radio delegate emits clicked() even for the row that
        # is already checked, and the keyboard reaches it too, so this is one
        # stray click away rather than a corner case.
        #
        # The "is it cached" test is load-bearing: `forget()` clears the cache
        # and then re-selects the same id on purpose, and a bare id comparison
        # would turn "Reload from pad" into a no-op.
        if (cfg_id == self._cfg_id and self._edited is not None
                and self._slots.stored(cfg_id) is not None):
            return
        self._cfg_id = cfg_id
        self._legacy_pending = None
        self._maintenance_pending = None
        self._native_pending = None
        self.writingChanged.emit()
        self._slots.setCurrent(cfg_id)
        self.cfgIdChanged.emit()
        # A picker click must reach the pad to activate the chosen profile.
        # During a native refresh, the snapshot supplies the running slot,
        # which can change on the pad after the last status reply.
        self._replace(None)
        self._recompute_dirty()
        self.loadedChanged.emit()
        # The title has just become "" -- without this the name field goes on
        # showing the profile the user has navigated away from.
        self.titleChanged.emit()
        self.dirtyChanged.emit()
        if current:
            self._request_current()
        else:
            self._request_slot()

    def _request_current(self):
        # A slot number alone cannot distinguish reads across a reconnect
        # or a round trip through another controller.
        self._current_read = object()
        self.loadCurrentRequested.emit(self._current_read)

    def _open(self, blob, raw):
        self._replace(ProfileConfig.thaw(blob) if self.apex6
                      else legacy.unpack_config(blob, raw))
        # A read sees RAM, not flash. Retain the pending Save across
        # Reload only for this controller, slot and exact staged contents.
        self._saved = self.apex6 or self._staged.get(raw) != legacy.profile_contents(self.config)
        if self._saved:
            self._staged.pop(raw, None)
        self.loadedChanged.emit()
        self.titleChanged.emit()
        self._keys.refresh()
        self._macros.refresh()
        self._vibration.refresh()
        self._triggers.refresh()
        self._sticks.refresh()
        self._motion.refresh()
        self._refresh_native()
        self.markChanged()

    @Slot()
    def forget(self):
        """Drop the cache so the open profile is re-read from the pad.

        Nothing is selected when neither a profile nor the pad's active slot is
        known yet -- on a cold start that arrives moments later from the status
        read, and `setActive` opens it. Falling back to slot 0 here would read
        the wrong profile and switch the pad away from the one in use.
        """
        if self._maintenance_pending is not None:
            return
        if self.reloadRequired and not self.apex6:
            # Keep the draft and verified baseline until a replacement arrives.
            if self._cfg_id >= 0:
                if self._reading_slot is None:
                    self._reload_revision = self.generation
                    self._request_slot()
            else:
                # A reset of all slots before the first status reply has no
                # open draft. Let the fresh status select the actual slot.
                self._reload_required = False
                self.cfgIdChanged.emit()
            return
        self._slots.forget()
        target = self._cfg_id if self._cfg_id >= 0 else self._slots.active
        if target >= 0:
            self._load(target, current=self.apex6)

    @Slot(int, object, str)
    def profileLoaded(self, raw, blob, title):
        if isinstance(blob, Snapshot) != self.apex6:
            return
        if self.apex6 and (blob.slot != raw or (self._uid and blob.uid != self._uid)):
            return
        # The picker shows 0–3 even when the response came from bank 4–7.
        # The draft, staged edits and writes must retain that exact bank.
        cfg_id = raw if self.apex6 else legacy.logical_slot(raw)
        if self._maintenance_pending is not None:
            return
        if self.reloadRequired and cfg_id == self._cfg_id:
            if not self.apex6 and (self._reading_slot != cfg_id or self._reload_revision != self.generation):
                self._finish_read(cfg_id)
                return
            self._slots.forget()
            self._reload_required = False
            self.cfgIdChanged.emit()
        self._slots.setStored(cfg_id, blob, title)
        self._finish_read(cfg_id)
        if cfg_id == self._cfg_id:
            self._open(blob, raw)

    def currentProfileLoaded(self, request, config):
        if request is not self._current_read:
            return False
        self._current_read = None
        if config is None or not self.apex6 or config.uid != self._uid:
            return False
        cfg_id = config.slot
        if self._cfg_id != cfg_id:
            self._cfg_id = cfg_id
            self._slots.setCurrent(cfg_id)
            self.cfgIdChanged.emit()
        self.profileLoaded(cfg_id, config, config.name)
        return True

    @Slot(int)
    def setActive(self, cfg_id):
        self._slots.setActive(cfg_id)
        self.cfgIdChanged.emit()
        if self.apex6:
            self.dirtyChanged.emit()
        # The first time we learn what the pad is running, open that one. It is
        # already loaded on the pad, so reading it switches nothing -- whereas
        # opening slot 0 by default would switch the pad away from the profile
        # in use and back again, for nothing.
        if self._cfg_id < 0 and cfg_id >= 0 and self._maintenance_pending is None:
            self._load(cfg_id, current=self.apex6)

    # -- editing -----------------------------------------------------------

    def markChanged(self):
        """Recompute the derived dirty state. Called by every sub-model.

        Still emits unconditionally rather than only on a change: `saveNeeded`
        and `hint` are notified by the same signal and both move without `dirty`
        moving -- `finishWrite` is exactly that case.
        """
        self._slots.setDirtySlot(self._cfg_id if self._recompute_dirty() else -1)
        self.editsChanged.emit()
        self.dirtyChanged.emit()

    @Slot()
    def resetAll(self):
        config = self.edited()
        if config is None:
            return
        if config.macro_warning:
            self.saveRefused.emit(config.macro_warning)
            return
        for key in self.padKeys:
            config.set_mapping(key, None)
        self._keys.refresh()
        self._macros.refresh()
        self.markChanged()

    @Slot(bool)
    def write(self, save):
        if self._edited is None or self._cfg_id < 0 or self.writing or self.reloadRequired:
            return
        if self.apex6 and self._native_macros.draftDirty:
            self.saveRefused.emit("Update or discard the draft on the Macros page before applying.")
            return
        # Refuse rather than commit the wrong slot -- see canSaveToFlash. The
        # guard is here and not only in the view because `write` is a public
        # slot; a view is not the last line of defence for something that
        # writes flash.
        if save and not self.canSaveToFlash:
            self.saveRefused.emit(
                "The pad commits whichever profile it is running, so this "
                "would save the wrong one. Switch the pad to this profile "
                "first, then save.")
            return
        if not self.canApply:
            self.saveRefused.emit("The active profile changed. Reload before applying edits.")
            return
        previous = self._slots.stored(self._cfg_id) or b""
        if self.apex6:
            if not isinstance(previous, Snapshot):
                self.saveRefused.emit("Reload the profile before applying edits.")
                return
            request = ProfileWrite(previous, self._snapshot(), bool(save))
            self._native_pending = request
            self.writingChanged.emit()
            self.apex6WriteRequested.emit(request)
        else:
            request = LegacyProfileWrite(self._cfg_id, self._snapshot(), previous, bool(save),
                                         self._uid, self._slots.active, self.config.cfg_id)
            self._legacy_pending = request
            self.writingChanged.emit()
            self.dirtyChanged.emit()
            self.writeRequested.emit(request)

    def finishWrite(self, request, result, *, reload_required=False):
        """Only the submitted profile was written. Later edits stay in the draft."""
        # A reload or a picker change can supersede even a byte-identical write.
        if request is not self._legacy_pending:
            return False
        self._legacy_pending = None
        if reload_required or (result is not None and request.save and not result.saved):
            self.requireReload(request.cfg_id)
            if result is not None:
                self.saveRefused.emit("Profile save unconfirmed. Reload the controller before writing.")
            result = None
        if result is not None:
            submitted = legacy.unpack_config(result.verified or request.blob, request.cfg_id)
            # 166 changes the version in the live profile. Advance the
            # baseline and the draft tag without replacing newer edits.
            if result.data_version is not None:
                submitted.data_version = result.data_version
                self.edited().data_version = result.data_version
            self._slots.setStored(request.cfg_id, legacy.pack_config(submitted), submitted.title)
            self._saved = result.saved
            if result.saved:
                self._staged.pop(request.raw, None)
            else:
                self._staged[request.raw] = legacy.profile_contents(submitted)
        self.markChanged()
        self.writingChanged.emit()
        return result is not None

    @Slot()
    def resetToFactory(self):
        """Ask the pad to restore the open profile. Destructive, and no undo.

        Deliberately takes no argument: it acts on the profile that is open,
        which is the one the pad is running, which is the one the page is
        describing. A slot id from QML could name a profile the user is not
        looking at.
        """
        if self.apex6 or self._cfg_id < 0 or self._edited is None:
            return
        self._request_reset(all_slots=False)

    @Slot()
    def resetAllProfiles(self):
        """Ask the firmware to restore all four -- command 175.

        No slot argument, because the command has none that works: it ignores
        the id it is given and resets everything. Offering a per-slot choice
        here would be repeating Flydigi's own mistake, whose UI has a
        per-profile item wired to this and loses the other three.
        """
        if not self.apex6:
            self._request_reset(all_slots=True)

    def _request_reset(self, *, all_slots):
        if self.writing or self.reloadRequired or self._reading_slot is not None:
            return
        request = LegacyReset(self._cfg_id, self._uid, self.generation, all_slots)
        self._maintenance_pending = request
        self.writingChanged.emit()
        self.dirtyChanged.emit()
        self.resetRequested.emit(request)

    def finishReset(self, request, result):
        """Install the returned slot once. Edits made during reset stay local."""
        if request is not self._maintenance_pending:
            return False
        self._maintenance_pending = None
        if result is None or not result.saved:
            self.requireReload(request.cfg_id)
            if result is not None:
                self.saveRefused.emit("Factory save unconfirmed. Reload the controller before writing.")
            self.dirtyChanged.emit()
            self.writingChanged.emit()
            return False
        slot, blob = result.slot, result.profile
        if request.all_slots:
            self._slots.setCount(self._slots.count)
            self._staged.clear()
        actual = legacy.unpack_config(blob, result.raw)
        self._slots.setStored(slot, blob, actual.title)
        self._staged.pop(result.raw, None)
        self._saved = True
        if self.generation == request.revision:
            self._cfg_id = slot
            self._slots.setCurrent(slot)
            self.cfgIdChanged.emit()
            self._open(blob, result.raw)
        else:
            if result.raw == self.config.cfg_id and actual.proto_version == self.config.proto_version:
                self.edited().data_version = actual.data_version
            else:
                self.requireReload(self._cfg_id)
            self.markChanged()
        self.writingChanged.emit()
        return True

    @Slot()
    def copyToSwitch(self):
        """Copy the open profile into the matching Switch slot -- command 171.

        Same reasoning as above about acting on the open profile, and a harder
        constraint behind it: 171 commits whatever the pad is *running*, so a
        slot id that was not the open one would copy the wrong profile.
        """
        if self.apex6 or self._cfg_id < 0 or self._edited is None or self.writing or self.reloadRequired:
            return
        if self.config.cfg_id != self._cfg_id:
            self.saveRefused.emit("Open the XInput profile before copying to Switch.")
            return
        if self.dirty:
            self.saveRefused.emit("Apply your edits before copying the running profile.")
            return
        reviewed = self._slots.stored(self._cfg_id)
        if reviewed:
            request = LegacySwitchCopy(self._cfg_id, self._uid, reviewed)
            self._maintenance_pending = request
            self.writingChanged.emit()
            self.dirtyChanged.emit()
            self.switchCopyRequested.emit(request)

    def finishSwitchCopy(self, request, *, source_verified):
        """A missing destination reply need not invalidate a verified source."""
        if request is not self._maintenance_pending:
            return False
        self._maintenance_pending = None
        if not source_verified:
            self.requireReload(request.cfg_id)
        self.dirtyChanged.emit()
        self.writingChanged.emit()
        return True

    @Property(int, notify=cfgIdChanged)
    def switchSlot(self):
        """Which Switch slot the open profile copies into, for the label."""
        if self._cfg_id < 0:
            return -1
        return legacy.switch_cfg_id(self._cfg_id)

    # -- backup and restore ------------------------------------------------

    @Slot(str)
    def backup(self, where):
        if self.apex6 or self._edited is None:
            return
        # Packed, so a v3.2 pad's backup carries its macros too -- they are
        # not in the profile blob, and a backup without them would restore a
        # profile whose macros were somebody else's.
        blob = self._slots.stored(self._cfg_id) or legacy.pack_config(self._edited)
        with open(local_path(where), "wb") as fh:
            fh.write(blob)

    @Slot(str)
    def restore(self, where):
        if self.apex6 or self._edited is None:
            return
        try:
            with open(local_path(where), "rb") as fh:
                blob = fh.read()
        except OSError as exc:
            self.restoreFailed.emit(str(exc))
            return
        # Older packed backups used the SDK's 81-packet store. A backup
        # made from a full 7.1.5.4 read has 83 packets, even in beta 1.
        blob_len = len(self._edited.blob)
        accepted = [blob_len]
        if blob_len == legacy.PROFILE_BYTES and self._edited.macro_store is not None:
            accepted.extend(blob_len + size for size in macro_codec.MACRO_STORE_SIZES)
        if len(blob) not in accepted:
            self.restoreFailed.emit(
                f"That file is {len(blob)} bytes; this pad's profiles are "
                f"{' or '.join(str(n) for n in accepted)}. Refusing to write it.")
            return
        restored = legacy.unpack_config(blob, self.config.cfg_id)
        if restored.proto_version != self._edited.proto_version:
            self.restoreFailed.emit("This backup uses a different profile format from the controller.")
            return
        try:
            restored.validate_macros()
        except ValueError as exc:
            self.restoreFailed.emit(str(exc))
            return
        if restored.macros_in_blob:
            restored.macro_store = None
        elif self._edited.macro_store is not None:
            target = self._edited.macro_store.empty_copy()
            if restored.macro_store is not None:
                source = restored.macro_store.blob
                if len(source) > len(target.blob):
                    self.restoreFailed.emit("This backup has a larger macro store than the controller.")
                    return
                end = min(len(source), macro_codec.MACRO_STORE_DATA_BYTES)
                # The leading version belongs to the target firmware.
                # 7.1.5.4 sets it back to 0x0100 during command 166.
                target.blob[2:end] = source[2:end]
            restored.macro_store = target
            # An SDK-sized source can exceed 7.1.5.4's playback limits.
            try:
                restored.validate_macros()
            except ValueError as exc:
                self.restoreFailed.emit(str(exc))
                return
        restored.data_version = self._edited.data_version
        self._replace(restored)
        self.titleChanged.emit()
        self._keys.refresh()
        self._macros.refresh()
        self._vibration.refresh()
        self._triggers.refresh()
        self._sticks.refresh()
        self._motion.refresh()
        self.markChanged()
