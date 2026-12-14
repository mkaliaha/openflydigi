# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Legacy motor and trigger-effect controls."""
from PySide6.QtCore import Property, QAbstractListModel, QModelIndex, QObject, Qt, Signal, Slot
from PySide6.QtQml import QmlElement
from flydigi import effects
from flydigi.domain import controls, models
from .profile_common import Decodes

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


# Effect ids as stored in the profile, using the same vocabulary as the live
# SetForceTrigger command. The whole of Flydigi's AdapterTriggerType, in their
# order, so the combo box index is the stored mode byte -- see flydigi/effects.py
# for what each one's parameters mean and where they land in the blob.
TRIGGER_MODES = [(effect.label, effect.mode) for effect in effects.EFFECTS]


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
        if not models.can(self._profile.modelCode, "adaptive_triggers"):
            return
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
