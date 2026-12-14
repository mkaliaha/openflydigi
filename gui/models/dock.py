# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The charging dock's own state: its four switches and its lighting.

A device of its own, not an accessory of the pad -- and there may be more than
one, so nothing here says "the dock". Which dock this is showing comes from
`gui/models/devices.py`; this holds what that one answered.

**Lighting is frames, not a mode byte.** The dock has no effect generator: it
plays what it is given, so choosing an effect computes fifty frames of 162 LEDs
here and uploads about 24 kB in 487 packets, which takes a few seconds. That is
why writing has a busy state and a progress signal, where the pad's lighting
needs neither. `flydigi/charger.py` owns the arithmetic.

`custom` is the mode with a picture behind it, and most of this file is that
half: a source image framed on a 334x304 canvas, one pixel per LED out of it,
and the result played back on the wedge before any of it goes to the dock.
`flydigi/charger.py` owns the sampler and the geometry; Qt does the decoding,
because a zero-dependency backend has no business reading a GIF.

One of Flydigi's ten modes is still missing, and stays missing: `default` needs
a file their installer ships and this repository does not have.
"""
from dataclasses import replace
import math
import os

from PySide6.QtCore import (Property, QAbstractListModel, QModelIndex, QObject,
                            Qt, QUrl, Signal, Slot)
from PySide6.QtQml import QmlElement

from flydigi import charger
from flydigi.domain.dock import DockLights, DockSelection, DockSession

from .dock_image import (IMAGE_FIT_MODES, INTERVAL_MAX_MS, INTERVAL_MIN_MS, PERIOD_MS,
                         STAGE_HEIGHT, STAGE_WIDTH, DockImage, to_hex)
from .imaging import ZOOM_MAX, ZOOM_MIN

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1

# Space Station's dropdown order, minus the two that cannot be computed, plus
# `solid` -- which is in the firmware's enum, absent from their dropdown, works,
# and is an obvious thing to want. Same list as `tools/flydigi-charger`.
MODES = [
    ("Off", charger.MODE_CLOSE),
    ("Solid", charger.MODE_SOLID),
    ("Breath", charger.MODE_BREATH),
    ("Diagonal flow", charger.MODE_DIAGONAL_FLOW),
    ("Gradient", charger.MODE_GRADIENT),
    ("Wave gradient", charger.MODE_WAVE_GRADIENT),
    ("Rainbow", charger.MODE_RAINBOW),
    ("Pulse", charger.MODE_PULSE),
    ("Picture", charger.MODE_CUSTOM),
]
MODE_NAMES = [name for name, _id in MODES]

DIRECTIONS = [("Right", charger.DIR_RIGHT), ("Left", charger.DIR_LEFT),
              ("Down", charger.DIR_DOWN), ("Up", charger.DIR_UP)]
DIRECTION_NAMES = [name for name, _id in DIRECTIONS]

# How many colours each mode's generator actually reads, and which read a
# direction. Straight off the generators, so the page can grey out a control
# that would do nothing rather than accept a setting the dock ignores.
USES_COLOUR = {charger.MODE_SOLID: 1, charger.MODE_BREATH: 1,
               charger.MODE_PULSE: 1, charger.MODE_DIAGONAL_FLOW: 2,
               charger.MODE_WAVE_GRADIENT: 2}
USES_DIRECTION = (charger.MODE_RAINBOW, charger.MODE_WAVE_GRADIENT)

# The switches, in the order the page shows them, with what each actually does
# and Flydigi's own name for it kept alongside -- their labels are what Space
# Station shows and what a search finds, and "Intelligent start" says nothing
# whatever about turning two devices' lighting off.
SWITCHES = [
    ("sleep_when_charging", "Sleep while docked",
     "both the pad and the dock go dark while a pad sits in it "
     "— Flydigi call this “Intelligent start”"),
    ("led_sync", "Lighting sync",
     "keep the dock's lighting in step with the pad's"),
    ("close_with_system", "Close when shut down",
     "go dark when the host powers off"),
    ("show_animation_when_charging", "Power display",
     "play the charge animation while a pad is docked"),
]

# The two that sleep-while-docked overrides. Named here rather than in the page
# so the CLI and the app agree about what conflicts with what.
DIMMED_BY_SLEEP = ("led_sync", "show_animation_when_charging")
SWITCH_LABELS = {name: label for name, label, _note in SWITCHES}


def from_hex(text):
    text = str(text).lstrip("#")
    # QML hands back "#AARRGGBB" whenever the colour carries an alpha channel.
    if len(text) == 8:
        text = text[2:]
    if len(text) != 6:
        return (0, 0, 0)
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


@QmlElement
class DockColoursModel(QAbstractListModel):
    """The swatches the chosen effect reads, one row each.

    **A model rather than a count and a list beside it**, for the reason
    `gui/models/lighting.py`'s `ColourListModel` is one. The page's Repeater ran
    to `coloursUsed` and each delegate then read `colours` twice -- once for its
    length and once for its element -- off a property that rebuilt a Python list
    of hex strings on every read, notified by the model-wide `lightingChanged`.
    Moving the brightness slider therefore rebuilt that list twice per swatch,
    per step of the drag.

    Not the defect the Triggers page had, and worth being exact about, because
    the fix looks identical: there the Repeater's model *was* the rebuilt list,
    so a knob move replaced it and destroyed the delegate under the pointer --
    see `EffectParamsModel` in `gui/models/profile.py`. Here the Repeater's
    model was an integer that did not change, so the delegates survived and only
    the reads were wasted. Rows fix both, for different reasons.

    The rows are the colours the *current mode* reads, not every colour the
    model remembers, because that is what the page has always drawn -- its
    Repeater ran to `coloursUsed` and read `colours[index]` out of a longer
    list, falling back to black where the list was shorter. Same swatches, one
    row apiece.
    """

    ColourRole = Qt.UserRole + 1

    countChanged = Signal()

    def __init__(self, dock):
        super().__init__(dock)
        self._dock = dock
        self._rows = []                # "#rrggbb", one per swatch on screen

    def roleNames(self):
        # The name the pad's own colour list uses, so a delegate written against
        # one of the two reads the other unchanged.
        return {self.ColourRole: b"colour"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.DisplayRole):
        row = index.row()
        if not 0 <= row < len(self._rows):
            return None
        if role in (self.ColourRole, Qt.DisplayRole):
            return self._rows[row]
        return None

    @Property(int, notify=countChanged)
    def count(self):
        return len(self._rows)

    @Slot(int, str)
    def setColour(self, row, text):
        """Edit a swatch, for a caller holding this model rather than the dock.

        `DockModel` owns the colours -- this is a view of them -- so the write
        goes there. `App.dock.setColour` is the same call and both are kept: the
        page's colour dialog knows which dock it is editing and not which list.
        """
        self._dock.setColour(row, text)

    def refresh(self):
        """Take the swatches the chosen mode shows, saying only what moved.

        A reset only when the number of swatches really changes, which means a
        different effect was picked -- those really are different rows. Editing
        a colour is `dataChanged`, which updates the delegates in place, so the
        button under the pointer survives being clicked.
        """
        rows = [to_hex(colour) for colour in self._dock._swatch_colours()]
        if rows == self._rows:
            return
        if len(rows) == len(self._rows):
            self._rows = rows
            self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, 0),
                                  [self.ColourRole])
            return
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()
        self.countChanged.emit()


INITIAL_LIGHTS = DockLights(charger.MODE_PULSE, 50, 2, charger.DIR_NONE, (charger.BLUE,))


@QmlElement
class DockModel(QObject):
    """What the Dock page binds to, for whichever dock is selected."""

    changed = Signal()
    lightingChanged = Signal()
    busyChanged = Signal()
    # The picture half: which file, how much of it, what it will cost to send.
    # Kept apart from `lightingChanged` because the effect controls have no
    # reason to re-evaluate when a trim handle moves.
    imageChanged = Signal()
    # Where the picture sits on the stage, which is the half that has to keep up
    # with a pointer. Split out of `imageChanged` because a drag emitted that on
    # every event, and twenty-five properties hang off it -- including the trim
    # slider's, which has to be written to rather than bound, so a drag on the
    # stage wrote to the *other* control on every move. What a drag actually
    # moves is four numbers, and this is the signal that says so.
    framingChanged = Signal()
    # And the preview cursor is kept apart from both, because it ticks ten
    # times a second while an animation plays. On one signal, every framing
    # property would re-evaluate per tick.
    previewChanged = Signal()
    # Requests out. The selector rides along on every one of them: the page
    # binds to whichever dock is chosen, and a write must not land on the dock
    # that happened to be selected when the worker last looked.
    selectionChanged = Signal(object)
    refreshRequested = Signal(object)
    switchRequested = Signal(object)
    lightingRequested = Signal(object, object)
    status = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.session = DockSession(DockSelection(""), INITIAL_LIGHTS)
        self._present = False
        self._info = {}
        self._uid = ""
        self._nickname = ""
        self._docked = None
        self._dock_battery = -1
        self._progress = 0.0
        self._error = ""
        self.picture = DockImage()
        self.destroyed.connect(self.picture.close)
        self._swatches = DockColoursModel(self)
        # Everything below this line is derived state, and the four calls at the
        # end of this constructor are what derive it: `_restated` for the
        # device, `_relit` for the lighting, `_repictured` for the file and what
        # sending it costs, `_reframed` for where the picture sits. Seeding the
        # fields by hand here would be a second copy of that arithmetic to keep
        # in step, so they are seeded by the same calls that maintain them; the
        # signals reach nothing, since nothing can be connected to a model still
        # in its constructor.
        self._restated()
        self._relit()
        self._repictured()
        self._reframed(moved=False)

    # -- deriving once, where the state moves ------------------------------
    #
    # **Each of these four is the only place its signal is emitted.** A property
    # read from QML is an interpreter call wrapping whatever the getter does,
    # and one signal here invalidates a dozen bindings at once: `lightingChanged`
    # carried twelve properties, of which one rebuilt a list of colour strings
    # per read, two handed a combo box a fresh copy of a list that never
    # changes, and two walked a table to turn a stored id into an index.
    # Deriving inside the getters meant paying for each of those once per
    # binding rather than once per change.
    #
    # So the work is on the write side, and what keeps it from going stale is
    # that pairing: `changed` is emitted by `_restated` and nowhere else,
    # `lightingChanged` by `_relit` and nowhere else, and so on down. A mutator
    # cannot forget to re-derive, because the call that tells the page is the
    # call that re-derives. Anything added here has to keep that -- notify
    # through the helper, never `emit()` on your own account.

    def _restated(self):
        """The dock answered, or one of its switches moved."""
        self._model_name = charger.name_for(self._info.get("device_type")) or ""
        self._docked_state = self._describe_docked()
        self.changed.emit()

    def _relit(self):
        """The lighting config moved: its mode, colours, period or direction."""
        self._period_range = charger.MODE_PERIOD_RANGE.get(
            self.session.draft.mode, charger.PERIOD_RANGE_FALLBACK)
        self._mode_index = next(
            (i for i, (_name, mode) in enumerate(MODES) if mode == self.session.draft.mode),
            -1)
        self._direction_index = next(
            (i for i, (_name, value) in enumerate(DIRECTIONS)
             if value == self.session.draft.direction), 0)
        self._colours_used = USES_COLOUR.get(self.session.draft.mode, 0)
        # Before the signal, so a handler that reads the swatches sees the
        # colour it has just set rather than the one before it.
        self._swatches.refresh()
        self.lightingChanged.emit()

    def _repictured(self):
        """The file, the trim or the frame time moved."""
        self._image_name = os.path.basename(self.picture.source) if self.picture.source else ""
        self._source_url = (QUrl.fromLocalFile(self.picture.source).toString()
                            if self.picture.source else "")
        self._filmstrip_url = (QUrl.fromLocalFile(self.picture.filmstrip).toString()
                               if self.picture.filmstrip else "")
        first = self.picture.images[0] if self.picture.images else None
        self._source_size = (first.width(), first.height()) if first else (0, 0)
        self._frame_count = (self.picture.trim[1] - self.picture.trim[0] + 1
                             if self.picture.images else 0)
        self._packets = self._count_packets()
        self._estimate = self._describe_upload()
        self.imageChanged.emit()

    def _reframed(self, *, moved=True):
        """Refresh stage geometry immediately and sample on the next preview read."""
        if moved:
            self.picture.reframe()
        x, y = self.picture.frame.pan
        width, height = self.picture.frame.rendered_size()
        self._draw = (x, y, width, height)
        self._rendered_size = [width, height]
        self._can_pan = bool(self.picture.images) and self.picture.frame.can_pan()
        self._zoom_text = self.picture.frame.zoom_label()
        self.framingChanged.emit()

    # -- which dock --------------------------------------------------------

    @Slot(str)
    def setSelector(self, selector):
        """Point this model at a dock and read it. A no-op for the same one.

        Re-reading on every selection change rather than caching per dock: two
        docks are two devices with their own state, and showing the last one's
        lighting under the new one's name for a second is the kind of wrong a
        person acts on.
        """
        selector = str(selector or "")
        if selector == self.session.selector:
            return
        self.session = DockSession(DockSelection(selector), INITIAL_LIGHTS)
        self.selectionChanged.emit(self.session.selection)
        self._present = False
        self._progress = 0.0
        self._error = self._nickname = self._uid = ""
        self._info = {}
        self._docked, self._dock_battery = None, -1
        self.busyChanged.emit()
        self._restated()
        self._relit()
        self.reload()

    @Property(str, notify=changed)
    def selector(self):
        return self.session.selector

    @Property(bool, notify=changed)
    def present(self):
        """Whether the selected dock has answered. False before the first read."""
        return self._present

    @Slot()
    def reload(self):
        if self.session.selector:
            self.refreshRequested.emit(self.session.refresh())

    @Slot(object, dict)
    def readFinished(self, request, state):
        if request is not self.session.read:
            return
        self.session.read = None
        self.stateReceived(state)

    def stateReceived(self, state):
        """One whole read: heartbeat, uid, nickname and the LED header."""
        if state.get("selector") and state["selector"] != self.session.selector:
            # A reply for a dock that is no longer on screen. Dropped rather
            # than shown: the read was started before the picker moved.
            return
        self._present = True
        self._error = ""
        self._info = dict(state.get("info") or {})
        self.session.switches_read({key: bool(self._info.get(key)) for key in SWITCH_LABELS})
        self._uid = state.get("uid") or ""
        self._nickname = state.get("nickname") or ""
        lighting = state.get("lighting") or {}
        if lighting:
            fallback = self.session.observed or INITIAL_LIGHTS
            self.session.lighting_read(DockLights(
                int(lighting.get("mode", fallback.mode)),
                int(lighting.get("brightness", fallback.brightness)),
                int(lighting.get("period", fallback.period)),
                int(lighting.get("direction", fallback.direction)),
                tuple(tuple(c) for c in lighting.get("colours") or fallback.colours)))
        status = state.get("status")
        if status is None:
            self._docked, self._dock_battery = None, -1
        else:
            self._docked = bool(status.get("docked"))
            self._dock_battery = int(status.get("battery", -1))
        self._restated()
        self._relit()

    @Slot(object, str)
    def failed(self, request, message):
        if self.session.current(request):
            if request is self.session.read:
                self.session.read = None
            self._error = str(message or "")
            self._restated()

    @Slot(object, str)
    def reportStatus(self, request, message):
        if self.session.current(request):
            self.status.emit(message)

    @Slot(object, float)
    def progressReceived(self, request, fraction):
        if request is self.session.upload:
            self._progress = float(fraction)
            self.busyChanged.emit()

    @Slot(object, bool)
    def writeFinished(self, request, ok):
        if not self.session.finish_upload(request, ok):
            return
        self._progress = 0.0
        self.busyChanged.emit()
        if ok:
            # The acknowledgement does not report the resulting LED header.
            self.reload()

    # -- the switches ------------------------------------------------------

    # One property per switch, rather than one `switchValue(name)` a view calls.
    #
    # **A binding on a method never updates.** QML re-evaluates a binding when a
    # property it read changes, and a slot call declares no dependency at all --
    # so `checked: App.dock.switchValue("led_sync")` evaluated once, before the
    # dock had answered, and sat at false for the rest of the session while the
    # dock said otherwise. Four properties notified by `changed` is more lines
    # and is the only shape that works.

    @Slot(str, result=bool)
    def switchValue(self, name):
        """For a caller that has the wire name in hand -- a test, not a binding."""
        return self.session.switch(name)

    @Slot(str, bool)
    def setSwitch(self, name, value):
        """Show the latest intent, with at most one write in flight per switch."""
        if not self.session.selector or name not in SWITCH_LABELS:
            return
        self._emit_switch(self.session.toggle(name, bool(value)))
        self._restated()

    def _emit_switch(self, request):
        if request is not None:
            self._error = ""
            self.switchRequested.emit(request)

    @Slot(object, bool)
    def switchFinished(self, request, ok):
        if self.session.current(request):
            self._emit_switch(self.session.complete_switch(request, ok))
            self._restated()

    @Property(bool, notify=changed)
    def sleepWhenCharging(self):
        return self.session.switch("sleep_when_charging")

    @sleepWhenCharging.setter
    def sleepWhenCharging(self, value):
        self.setSwitch("sleep_when_charging", value)

    @Property(bool, notify=changed)
    def ledSync(self):
        return self.session.switch("led_sync")

    @ledSync.setter
    def ledSync(self, value):
        self.setSwitch("led_sync", value)

    @Property(bool, notify=changed)
    def closeWithSystem(self):
        return self.session.switch("close_with_system")

    @closeWithSystem.setter
    def closeWithSystem(self, value):
        self.setSwitch("close_with_system", value)

    @Property(bool, notify=changed)
    def showAnimationWhenCharging(self):
        return self.session.switch("show_animation_when_charging")

    @showAnimationWhenCharging.setter
    def showAnimationWhenCharging(self, value):
        self.setSwitch("show_animation_when_charging", value)

    # -- what the page shows -----------------------------------------------

    @Property(str, notify=changed)
    def firmware(self):
        return self._info.get("firmware") or ""

    @Property(str, notify=changed)
    def uid(self):
        return self._uid

    @Property(str, notify=changed)
    def nickname(self):
        return self._nickname

    @Property(int, notify=changed)
    def deviceType(self):
        return int(self._info.get("device_type", -1))

    @Property(str, notify=changed)
    def model(self):
        return self._model_name

    @Property(str, notify=changed)
    def dockedState(self):
        """One sentence about what is sitting in it. Built by `_restated`."""
        return self._docked_state

    def _describe_docked(self):
        """That sentence, worked out once per report rather than once per read.

        The charge goes through `charger.describe_battery`, which reads the byte
        the way a controller's own battery is read -- 0..5, with 6 meaning
        charging. A bare number here would be the same mistake this app made
        with the pad's own battery for months, and worse: a seated pad is
        charging, so the value it is most likely to carry is the one that would
        print as "battery 6".
        """
        if self._docked is None:
            return "no status report in the last second"
        if not self._docked:
            return "nothing docked"
        if self._dock_battery < 0:
            return "a controller is docked"
        return ("a controller is docked, "
                + charger.describe_battery(self._dock_battery))

    @Property(str, notify=changed)
    def error(self):
        return self._error

    # -- lighting ----------------------------------------------------------

    @Property(int, notify=lightingChanged)
    def modeIndex(self):
        return self._mode_index

    @modeIndex.setter
    def modeIndex(self, index):
        index = int(index)
        if not 0 <= index < len(MODES):
            return
        mode = MODES[index][1]
        if mode == self.session.draft.mode:
            return
        period, colours, direction = charger.MODE_DEFAULTS.get(mode, (1, (), charger.DIR_NONE))
        self.session.draft = replace(self.session.draft, mode=mode, period=period,
                                     direction=direction, colours=tuple(colours) or self.session.draft.colours)
        self._relit()

    # `constant`, not notified, for the two lists below: they are module
    # constants and never move. Notified by `lightingChanged` they were rebuilt
    # and marshalled into QML on every unrelated lighting edit -- and a combo
    # box handed a new `model` rebuilds its popup and re-reads `currentIndex`,
    # which is a great deal of work to say that "Rainbow" is still called
    # Rainbow.
    @Property(list, constant=True)
    def modeNames(self):
        return MODE_NAMES

    @Property(int, notify=lightingChanged)
    def brightness(self):
        return self.session.draft.brightness

    @brightness.setter
    def brightness(self, value):
        value = max(charger.BRIGHTNESS_MIN,
                    min(charger.BRIGHTNESS_MAX, int(value)))
        if value != self.session.draft.brightness:
            self.session.draft = replace(self.session.draft, brightness=value)
            self._relit()

    @Property(int, notify=lightingChanged)
    def period(self):
        """Flydigi's "frame interval": bigger is slower."""
        return self.session.draft.period

    @period.setter
    def period(self, value):
        low, high = self._period_range
        value = max(low, min(high, int(value)))
        if value != self.session.draft.period:
            self.session.draft = replace(self.session.draft, period=value)
            self._relit()

    @Property(int, notify=lightingChanged)
    def periodMin(self):
        return self._period_range[0]

    @Property(int, notify=lightingChanged)
    def periodMax(self):
        return self._period_range[1]

    @Property(bool, notify=lightingChanged)
    def isPicture(self):
        """Whether the chosen effect is a picture rather than a calculation.

        The page hides most of the lighting card in that state, brightness
        included: Space Station's picture path sends 100 with no control over
        it, and a slider that silently did nothing would be worse than no
        slider.
        """
        return self.session.draft.mode == charger.MODE_CUSTOM

    @Property(int, notify=lightingChanged)
    def coloursUsed(self):
        """How many colours this mode's generator reads. Zero means it ignores them."""
        return self._colours_used

    @Property(bool, notify=lightingChanged)
    def lightingDirty(self):
        """Whether what is on screen differs from what the dock last reported.

        False before the dock has answered, because there is nothing to differ
        from yet. Derived in `_relit`, which every path that moves the lighting
        ends at, so it cannot be left stale.

        The page does not draw it. It exists because `stateReceived` needs it --
        an unapplied edit has to survive a read nobody asked for -- and because
        a boolean that decides that is worth being able to assert about.
        """
        return self.session.dirty

    @Property(bool, notify=lightingChanged)
    def usesDirection(self):
        return self.session.draft.mode in USES_DIRECTION

    @Property(DockColoursModel, constant=True)
    def colours(self):
        """The swatches to draw, as rows. See `DockColoursModel` for why.

        `constant` because the model object itself never changes; what changes
        is its contents, which it reports on its own.
        """
        return self._swatches

    def _swatch_colours(self):
        """What the swatches show: one colour per swatch the mode reads.

        Black where the stored list is shorter than the mode wants, which is the
        fallback the page's own delegate used to carry. Only a mode's own
        defaults ever fill the list, so the gap is not a state a person can put
        it in -- it is what a dock reporting fewer colours than its mode reads
        would leave behind.
        """
        return [self.session.draft.colours[i] if i < len(self.session.draft.colours) else (0, 0, 0)
                for i in range(self._colours_used)]

    @Property(list, constant=True)
    def directionNames(self):
        return DIRECTION_NAMES

    @Property(int, notify=lightingChanged)
    def directionIndex(self):
        return self._direction_index

    @directionIndex.setter
    def directionIndex(self, index):
        index = int(index)
        if 0 <= index < len(DIRECTIONS) and DIRECTIONS[index][1] != self.session.draft.direction:
            self.session.draft = replace(self.session.draft, direction=DIRECTIONS[index][1])
            self._relit()

    @Slot(int, str)
    def setColour(self, index, text):
        colour = from_hex(text)
        # `grew` because filling the list out to `index` leaves the new entry
        # already equal to the colour asked for, so the comparison below decides
        # nothing happened and nothing is notified. The swatch then sat on its
        # fallback black until some unrelated lighting edit came past. Reachable
        # only from a dock that reports fewer colours than its mode reads, which
        # is why it survived this long.
        colours = list(self.session.draft.colours)
        if not 0 <= index < self._colours_used:
            return
        while len(colours) <= index:
            colours.append(colour)
        colours[index] = colour
        if tuple(colours) != self.session.draft.colours:
            self.session.draft = replace(self.session.draft, colours=tuple(colours))
            self._relit()

    @Property(bool, notify=busyChanged)
    def busy(self):
        return self.session.upload is not None

    @Property(float, notify=busyChanged)
    def progress(self):
        return self._progress

    # -- a picture ---------------------------------------------------------
    #
    # The source image sits on a 640x320 stage with the 334x304 crop window cut
    # out of the middle. What this model holds is where the image sits on that
    # stage and how big it is drawn; the page shows exactly that and reports
    # drags back. Everything else -- the crop, the 162 samples, the frames that
    # go on the wire -- falls out of those two numbers, so there is one place
    # where framing is decided and the preview cannot disagree with the upload.

    @Slot(QUrl, result=bool)
    def openImage(self, url):
        """Load a picture or an animation. False, with a message, if Qt can't.

        Every frame is decoded now, because the trim bar needs a filmstrip and
        the page needs an honest frame count before anyone starts a two-minute
        upload. Sampling is *not* done now -- that waits for a frame to be
        wanted, since the framing is about to be changed anyway.
        """
        path = url.toLocalFile() if isinstance(url, QUrl) else str(url)
        if not path:
            return False
        loaded = self.picture.open(path)
        self._new_picture()
        return loaded

    @Slot()
    def clearImage(self):
        self.picture.clear()
        self._new_picture()

    def _new_picture(self):
        self._repictured()
        self._reframed(moved=False)
        self.previewChanged.emit()
        self._relit()

    # what the page binds to

    @Property(bool, notify=imageChanged)
    def hasImage(self):
        return bool(self.picture.images)

    @Property(str, notify=imageChanged)
    def imageName(self):
        return self._image_name

    @Property(str, notify=imageChanged)
    def imageSource(self):
        """The file itself, for the page to draw on the stage."""
        return self._source_url

    # The size the page must ask Qt to decode the same file at. **Not
    # cosmetic**: the crop stage loads the picture a second time through QML,
    # and `decode_limit` bounds only this model's copy. See the comment on
    # `sourceSize` in `gui/qml/pages/DockPage.qml` for what that costs.

    @Property(int, notify=imageChanged)
    def sourceWidth(self):
        return self._source_size[0]

    @Property(int, notify=imageChanged)
    def sourceHeight(self):
        return self._source_size[1]

    @Property(str, notify=imageChanged)
    def imageMessage(self):
        return self.picture.image_message

    @Property(str, notify=imageChanged)
    def filmstripSource(self):
        return self._filmstrip_url

    # the stage, in the coordinates the page lays it out in

    @Property(int, constant=True)
    def stageWidth(self):
        return STAGE_WIDTH

    @Property(int, constant=True)
    def stageHeight(self):
        return STAGE_HEIGHT

    @Property(int, constant=True)
    def holeX(self):
        return self.picture.frame.hole_x

    @Property(int, constant=True)
    def holeY(self):
        return self.picture.frame.hole_y

    @Property(int, constant=True)
    def holeWidth(self):
        return charger.CROP_WIDTH

    @Property(int, constant=True)
    def holeHeight(self):
        return charger.CROP_HEIGHT

    # The framing block, all of it on `framingChanged`: this is what a drag
    # moves, and the only part of the model a drag is allowed to cost anything.
    # Every one of these reads a field that `_reframed` computed once for the
    # move -- `rendered_size()` alone was being run three times per read of the
    # four below.

    @Property("QVariantList", notify=framingChanged)
    def renderedSize(self):
        """How big the picture is drawn on the stage, at this fit and zoom."""
        return self._rendered_size

    @Property(float, notify=framingChanged)
    def imageX(self):
        return self._draw[0]

    @Property(float, notify=framingChanged)
    def imageY(self):
        return self._draw[1]

    @Property(float, notify=framingChanged)
    def imageDrawWidth(self):
        return self._draw[2]

    @Property(float, notify=framingChanged)
    def imageDrawHeight(self):
        return self._draw[3]

    @Property(bool, notify=framingChanged)
    def canPan(self):
        """False when the picture is smaller than the window on both axes."""
        return self._can_pan

    @Slot(float, float)
    def panBy(self, dx, dy):
        if not self.picture.images:
            return
        before = self.picture.frame.pan
        self.picture.frame.pan_by(dx, dy)
        # A drag already against an edge moves nothing, and there is a lot of
        # that: the clamp eats every event once a picture is as far over as it
        # goes. Saying so anyway would throw the sampled frames away for a
        # framing that did not change.
        if self.picture.frame.pan != before:
            self._reframed()

    @Slot()
    def framingSettled(self):
        """The drag was released or the zoom slider let go: re-read the LEDs.

        The hook `CropStage.qml` calls, and until now it did nothing, because
        `_reframed` re-sampled on every pointer event instead. It no longer
        does, so this is where a drag's one resample happens -- telling the
        preview its colours have moved is enough, since `frameColours` samples
        on demand and `DockImage.sample` will find its cache out of date.

        Quiet when the framing has not moved since the last sample was taken,
        which is a press that never became a drag, and a zoom slider pressed and
        released on the value it was already showing.
        """
        if self.picture.sampled:
            return
        self.previewChanged.emit()

    @Property(int, notify=framingChanged)
    def zoom(self):
        return self.picture.frame.zoom

    @zoom.setter
    def zoom(self, value):
        if self.picture.frame.set_zoom(value):
            self._reframed()

    @Property(int, constant=True)
    def zoomMin(self):
        return ZOOM_MIN

    @Property(int, constant=True)
    def zoomMax(self):
        return ZOOM_MAX

    @Property(str, notify=framingChanged)
    def zoomLabel(self):
        return self._zoom_text

    @Property(int, notify=framingChanged)
    def imageFitMode(self):
        return self.picture.frame.fit

    @imageFitMode.setter
    def imageFitMode(self, index):
        if self.picture.frame.set_fit(index):
            self._reframed()
            # A combo box has no drag behind it: this framing is the final one
            # the moment it is picked, so the wedge is asked for its colours now
            # rather than waiting for a release that is never coming. The zoom
            # slider is the opposite case and deliberately waits.
            self.framingSettled()

    @Property(list, constant=True)
    def imageFitModes(self):
        return IMAGE_FIT_MODES

    # the trim range, inclusive at both ends like Space Station's

    @Property(int, notify=imageChanged)
    def sourceFrameCount(self):
        return len(self.picture.images)

    @Property(int, notify=imageChanged)
    def trimMin(self):
        return self.picture.trim[0]

    @Property(int, notify=imageChanged)
    def trimMax(self):
        return self.picture.trim[1]

    @Slot(int, int)
    def setTrim(self, low, high):
        if self.picture.set_trim(low, high):
            self._repictured()
            # The first selected frame may be a different frame now, so what the
            # wedge is showing has changed even though the cursor has not.
            self.previewChanged.emit()

    @Property(int, notify=imageChanged)
    def frameCount(self):
        """How many frames the dock would be sent."""
        return self._frame_count

    @Property(bool, notify=imageChanged)
    def animated(self):
        return self._frame_count > 1

    @Property(int, notify=imageChanged)
    def intervalMs(self):
        return self.picture.interval

    @intervalMs.setter
    def intervalMs(self, value):
        value = max(INTERVAL_MIN_MS, min(INTERVAL_MAX_MS, int(value)))
        if value != self.picture.interval:
            self.picture.interval = value
            self._repictured()

    @Property(int, constant=True)
    def intervalMin(self):
        return INTERVAL_MIN_MS

    @Property(int, constant=True)
    def intervalMax(self):
        return INTERVAL_MAX_MS

    @Property(int, constant=True)
    def intervalStep(self):
        """One unit of what the dock stores, in ms. Measured, not assumed."""
        return PERIOD_MS

    # the preview

    @Property(int, notify=previewChanged)
    def previewFrame(self):
        """Which trimmed frame the wedge is showing. Not a source index."""
        return self.picture.preview_frame

    @previewFrame.setter
    def previewFrame(self, index):
        index = int(index)
        if self.frameCount:
            index %= self.frameCount
        else:
            index = 0
        if index != self.picture.preview_frame:
            self.picture.preview_frame = index
            self.previewChanged.emit()

    @Property(list, notify=previewChanged)
    def frameColours(self):
        """The 162 colours on the wedge right now. Empty for a dark panel.

        Kept as hex beside the samples they came from rather than formatted per
        read: it is 162 strings, the preview timer reads it on every tick, and
        the frames it walks are the same handful over and over. Handed out by
        reference, and read-only in the same way the samples are.
        """
        return self.picture.colours()

    @Property(list, constant=True)
    def wedgeCentres(self):
        """[x0, y0, x1, y1, …] for the preview, flat so nothing is unpacked."""
        flat = []
        for x, y in charger.wedge_centres():
            flat += [x, y]
        return flat

    @Property(str, constant=True)
    def wedgeOutline(self):
        return charger.WEDGE_OUTLINE

    @Property(int, constant=True)
    def wedgeViewWidth(self):
        return charger.WEDGE_VIEW[0]

    @Property(int, constant=True)
    def wedgeViewHeight(self):
        return charger.WEDGE_VIEW[1]

    @Property(float, constant=True)
    def wedgeRadius(self):
        return charger.WEDGE_RADIUS

    # what it will cost

    @Property(int, notify=imageChanged)
    def imagePackets(self):
        return self._packets

    def _count_packets(self):
        """Packets, counted the way `charger.write_led_config` counts them."""
        if not self._frame_count:
            return 0
        blob = 6 + self._frame_count * charger.LED_COUNT * 3
        return math.ceil(blob / charger.PACK_BYTES)

    @Property(str, notify=imageChanged)
    def imageEstimate(self):
        return self._estimate

    def _describe_upload(self):
        """The upload's size in words, before anyone commits to waiting for it.

        Measured on this dock: about a hundred packets a second, each one
        waiting for its own ack. Fifty frames is the five seconds an effect
        already takes and two hundred is about twenty -- long enough to want
        saying beforehand rather than discovering.
        """
        packets = self._packets
        if not packets:
            return ""
        seconds = packets / 100.0
        if seconds < 1.5:
            return f"{packets} packets, about a second"
        if seconds < 90:
            return f"{packets} packets, about {round(seconds)} seconds"
        return f"{packets} packets, about {seconds / 60.0:.0f} minutes"

    @Property(bool, notify=imageChanged)
    def canApplyImage(self):
        return bool(self.picture.images) and self._frame_count > 0

    @Slot()
    def apply(self):
        """Compute the frames and send them. Several seconds of packets.

        The effects' frames are generated on the worker thread, not here: fifty
        frames of 162 LEDs is a real amount of arithmetic and the UI thread is
        the one place it must not happen. A picture's frames are the exception
        and are sampled here, because the source images live in this model and
        two hundred of them take about a tenth of a second.

        They cross as one flat `bytes`. As nested lists the same animation is
        ninety-seven thousand Python integers through a queued signal, and a
        value Qt cannot marshal makes a cross-thread call vanish with no error
        at all.
        """
        if self.busy or not self.session.selector:
            return
        draft = self.session.draft
        if draft.mode == charger.MODE_CUSTOM:
            if not self.canApplyImage:
                return
            period = (1 if self.frameCount == 1
                      else max(1, charger.js_round(self.picture.interval / PERIOD_MS)))
            wanted = DockLights(draft.mode, 100, period, charger.DIR_NONE, (), self.picture.pack())
        else:
            wanted = replace(draft, colours=draft.colours[:max(1, self.coloursUsed)])
        request = self.session.start_upload()
        self._progress = 0.0
        self.busyChanged.emit()
        if request is self.session.upload:
            self.lightingRequested.emit(request, wanted)
