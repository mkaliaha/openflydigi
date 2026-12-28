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
needs neither. `flydigi/codecs/cd2.py` owns the arithmetic.

`custom` is the mode with a picture behind it, and most of this file is that
half: a source image framed on a 334x304 canvas, one pixel per LED out of it,
and the result played back on the wedge before any of it goes to the dock.
`flydigi/codecs/dock_picture.py` owns the sampler and the geometry; Qt does the decoding,
because a zero-dependency backend has no business reading a GIF.

Stock mappings already contain 162 RGB triples per frame. Keep the reviewed
bytes and destination together, outside the picture sampler and preset editor.
"""
from dataclasses import dataclass, replace
import math
import os
from pathlib import Path

from PySide6.QtCore import (Property, QAbstractListModel, QModelIndex, QObject,
                            Qt, QThreadPool, QUrl, Signal, Slot)
from PySide6.QtQml import QmlElement

from flydigi import charger, dock_stock
from flydigi.application import dock as operations
from flydigi.codecs import cd2 as lighting, dock_picture
from flydigi.domain import cd2
from flydigi.domain.dock import DockLights, DockSelection, DockSession, DockTarget

from .dock_image import (IMAGE_FIT_MODES, INTERVAL_MAX_MS, INTERVAL_MIN_MS, PERIOD_MS,
                         STAGE_HEIGHT, STAGE_WIDTH, DockImage, to_hex)
from .imaging import ZOOM_MAX, ZOOM_MIN
from .stock import StockDownload, edition_rows

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

MODES = tuple((effect.label, effect.mode) for effect in cd2.EFFECTS)
MODE_NAMES = [name for name, _id in MODES]
DIRECTIONS = tuple((name.capitalize(), value) for name, value in cd2.DIRECTIONS.items())
DIRECTION_NAMES = [name for name, _id in DIRECTIONS]
SWITCHES = tuple((item.name, item.label, item.help) for item in cd2.SWITCHES)
SWITCH_LABELS = {item.name: item.label for item in cd2.SWITCHES}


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


INITIAL_LIGHTS = cd2.EFFECT_BY_MODE[cd2.MODE_PULSE].preset


@dataclass(frozen=True, eq=False)
class StockLoad:
    target: DockTarget
    path: Path
    sku: int | None
    download: bool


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
    stockEditionsChanged = Signal()
    _stockLoaded = Signal(object, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.session = DockSession(DockSelection(""), INITIAL_LIGHTS)
        self._retained: DockTarget | None = None
        self._present = False
        self._info = {}
        self._uid = ""
        self._nickname = ""
        self._docked = None
        self._dock_battery = -1
        self._progress = 0.0
        self._error = ""
        self._stock = None
        self._cached = {}
        self._loading = None
        self._awaiting_stock = None
        self._download = StockDownload("flydigi-charger", self)
        self._download.finished.connect(self._download_finished)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        pool = self._pool
        self.destroyed.connect(lambda: pool.waitForDone())
        self._stockLoaded.connect(self._stock_finished, Qt.QueuedConnection)
        self.picture = DockImage()
        self._submitted_picture = self._confirmed_picture = None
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
        self._model_name = charger.name_for(self._info.get("device_type"), self._info.get("usb_product")) or ""
        self._docked_state = self._describe_docked()
        self.changed.emit()

    def _relit(self):
        """The lighting config moved: its mode, colours, period or direction."""
        effect = cd2.EFFECT_BY_MODE.get(self.session.draft.mode)
        self._period_range = (1, effect.maximum if effect else 1)
        self._mode_index = next(
            (i for i, (_name, mode) in enumerate(MODES) if mode == self.session.draft.mode),
            -1)
        self._direction_index = next(
            (i for i, (_name, value) in enumerate(DIRECTIONS)
             if value == self.session.draft.direction), 0)
        self._colours_used = effect.swatches if effect else 0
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
        if self._stock is not None:
            self._image_name = charger.name_for(self._stock.source.device_type)
            self._frame_count = len(self._stock.source.lights.frames) // (3 * cd2.LED_COUNT)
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
    def setSelector(self, selector, *, wanted=""):
        """Only a live selector authorizes a read. The wanted UID owns the draft."""
        selector = str(selector or "")
        target = self.session.target or self._retained
        retain = target if target and (selector or wanted) == "uid:" + target.uid else None
        if selector == self.session.selector and (selector or retain == self._retained):
            return
        self._reset_selection(selector, retain=retain)
        self.reload()

    def _reset_selection(self, selector, *, retain=None):
        # Revoke the write target, pending requests and queued switch intents
        # on every unplug. Keep only the last verified display and local edits.
        self._retained = retain
        if retain is not None:
            self._loading = self._awaiting_stock = None
            self._download.cancel()
            self._pool.clear()
            old = self.session
            self.session = DockSession(DockSelection(selector), old.draft, old.observed,
                                       confirmed=old.confirmed.copy())
        else:
            self._discard_stock()
            self.session = DockSession(DockSelection(selector), INITIAL_LIGHTS)
            self._confirmed_picture = None
            self.picture.clear()
            self._nickname = self._uid = ""
            self._info = {}
        self._submitted_picture = None
        self._present = False
        self._progress = 0.0
        self._error = ""
        self._docked, self._dock_battery = None, -1
        self.selectionChanged.emit(self.session.selection)
        self.busyChanged.emit()
        self._restated()
        self._new_picture()
        self.stockEditionsChanged.emit()

    @Property(str, notify=changed)
    def selector(self):
        return self.session.selector

    @Property(bool, notify=changed)
    def present(self):
        """Whether the selected dock has answered. False before the first read."""
        return self._present

    @Property(bool, notify=changed)
    def loaded(self):
        return self._present or self._retained is not None

    @Slot()
    def reload(self):
        if self.session.selector:
            self.refreshRequested.emit(self.session.refresh())

    @Slot(object, dict)
    def readFinished(self, request, state):
        if request is not self.session.read:
            return
        self.session.read = None
        target = self.stateReceived(state, request=request)
        if self._awaiting_stock is not None:
            if target == self._awaiting_stock.target:
                self._finish_stock(self._awaiting_stock, "")
            else:
                self._finish_stock(None, "The selected dock changed. Pick the animation again.")

    def stateReceived(self, state, *, request=None):
        """One whole read: heartbeat, uid, nickname and the LED header."""
        if state.get("selector") and state["selector"] != self.session.selector:
            # A reply for a dock that is no longer on screen. Dropped rather
            # than shown: the read was started before the picker moved.
            return
        info = dict(state.get("info") or {})
        uid = state.get("uid") or ""
        target = None
        if uid and self.session.selector == "uid:" + uid and "device_type" in info:
            try:
                target = DockTarget(uid, info["device_type"], info.get("usb_product"))
            except ValueError:
                pass  # Partial diagnostic states cannot authorize a stock upload.
        previous = self.session.target or self._retained
        if previous is not None and target != previous:
            self._reset_selection(self.session.selector)
        self._retained = None
        target_changed = target != self.session.target
        self.session.target = target
        self._present = True
        if request is None or not request.recovering:
            self._error = ""
        self._info = info
        self.session.switches_read({key: bool(self._info.get(key)) for key in SWITCH_LABELS})
        self._uid = uid
        self._nickname = state.get("nickname") or ""
        lighting = state.get("lighting") or {}
        if lighting:
            fallback = self.session.observed or INITIAL_LIGHTS
            fresh = DockLights(
                int(lighting.get("mode", fallback.mode)),
                int(lighting.get("brightness", fallback.brightness)),
                int(lighting.get("period", fallback.period)),
                int(lighting.get("direction", fallback.direction)),
                tuple(tuple(c) for c in lighting.get("colours", fallback.colours)))
            # Local pictures live outside the header draft. A switch recovery
            # read must preserve edits even if the old header still matches.
            picture = self.picture.edit_key
            editing_picture = (self.session.draft.mode == cd2.MODE_CUSTOM and picture is not None
                               and picture != self._confirmed_picture)
            self.session.lighting_read(fresh, keep_draft=self.loadingStock or editing_picture)
            # A refresh may replace a previously confirmed header. Never
            # associate that new header with the old preview or file.
            if self._stock is not None and not self.session.dirty and (
                    self.session.draft != replace(self._stock.lights, frames=b"")):
                self._stock = None
                self.picture.clear()
                self._new_picture()
            elif self.isDefault and self.picture.images:
                self.picture.clear()
                self._new_picture()
        status = state.get("status")
        if status is None:
            self._docked, self._dock_battery = None, -1
        else:
            self._docked = bool(status.get("docked"))
            self._dock_battery = int(status.get("battery", -1))
        self._restated()
        self._relit()
        if target_changed:
            self.stockEditionsChanged.emit()
        return target

    @Slot(object)
    def unavailable(self, request):
        if request is self.session.read:
            self.setSelector("", wanted=request.selector)

    @Slot(object, str)
    def failed(self, request, message):
        if self.session.current(request):
            if request is self.session.read:
                self.session.read = None
                if self._awaiting_stock is not None:
                    self._finish_stock(None, "Could not verify the selected dock. Pick the animation again.")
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

    @Slot(object, bool, object)
    def writeFinished(self, request, ok, observed):
        if not self.session.finish_upload(request, ok, observed):
            return
        if ok:
            self._confirmed_picture = self._submitted_picture
        self._submitted_picture = None
        self._progress = 0.0
        self.busyChanged.emit()
        if observed is not None:
            self._relit()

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
        if not self.session.selector or self._retained is not None or name not in SWITCH_LABELS:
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
            if not ok:
                # A missing acknowledgement can follow a successful change.
                # Recover the actual levels once, without retrying the setter
                # or silently dismissing its error.
                self.refreshRequested.emit(self.session.refresh(recovering=True))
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
        if self.hasStock or self.loadingStock or self.isDefault:
            self.clearImage()
        preset = cd2.EFFECT_BY_MODE[mode].preset
        self.session.draft = replace(preset, brightness=self.session.draft.brightness,
                                     colours=preset.colours or self.session.draft.colours)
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
        value = max(cd2.BRIGHTNESS_MIN,
                    min(cd2.BRIGHTNESS_MAX, int(value)))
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
        return self.session.draft.mode in (cd2.MODE_CUSTOM, cd2.MODE_DEFAULT)

    @Property(bool, notify=lightingChanged)
    def isDefault(self):
        return self.session.draft.mode == cd2.MODE_DEFAULT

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
        effect = cd2.EFFECT_BY_MODE.get(self.session.draft.mode)
        return effect is not None and effect.directional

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

    # -- CD2 mappings ------------------------------------------------------

    @Slot()
    def refreshStockCache(self):
        cached = dock_stock.cached_files()
        if cached != self._cached:
            self._cached = cached
            self.stockEditionsChanged.emit()

    @Property(list, notify=stockEditionsChanged)
    def stockEditions(self):
        current = self.session.target.device_type if self.session.target else None
        sizes = {sku: asset.size for sku, asset in dock_stock.MAPPINGS.items()}
        return edition_rows(current, self._cached, charger.DOCK_TYPES, sizes, "KiB")

    @Property(bool, notify=stockEditionsChanged)
    def hasStockEdition(self):
        return self.session.target is not None and self.session.target.device_type in dock_stock.MAPPINGS

    @Property(bool, notify=imageChanged)
    def loadingStock(self):
        return self._loading is not None

    @Property(bool, notify=imageChanged)
    def hasStock(self):
        return self._stock is not None

    @Slot(int, bool)
    def pickStock(self, sku, allow_download):
        if sku in dock_stock.MAPPINGS:
            self._load_stock(dock_stock.path_for(sku), sku=sku,
                             download=allow_download and sku not in self._cached)

    def _load_stock(self, path, *, sku=None, download=False):
        target = self.session.target
        if target is None or self.busy or self.loadingStock:
            return False
        self._discard_stock()
        self.picture.clear()
        self.session.draft = self._picture_preset()
        token = self._loading = StockLoad(target, Path(path), sku, download)
        self.picture.image_message = ("Downloading from Flydigi…" if download
                                      else "Verifying stock animation…")
        self._new_picture()
        if token is self._loading:
            if download:
                self._download.start(sku)
            else:
                self._decode_stock(token)
        return True

    def _download_finished(self, sku, error):
        token = self._loading
        if token is None or token.sku != sku:
            return
        if error:
            self._finish_stock(None, error)
            return
        self._decode_stock(token)

    def _decode_stock(self, token):
        completed = self._stockLoaded

        def load():
            try:
                source = dock_stock.load(token.path, downloaded_for=token.sku)
                review = operations.review_stock(source, token.target)
            except Exception as exc:
                completed.emit(token, None, str(exc) or type(exc).__name__)
            else:
                completed.emit(token, review, "")

        self._pool.start(load)

    @Slot(object, object, str)
    def _stock_finished(self, token, review, error):
        # Even a return to the same UID has revoked the original token.
        if token is not self._loading:
            return
        if token.download and review is not None:
            # Downloads can outlive a physical connection. Wait for a new
            # verified read before enabling the preview on the original dock.
            self._awaiting_stock = review
            self.picture.image_message = "Checking the connected dock…"
            self._repictured()
            if token is self._loading:
                self.reload()
            return
        self._finish_stock(review, error)

    def _finish_stock(self, review, error):
        self._loading = self._awaiting_stock = None
        self.picture.image_message = error
        if review is not None and review.target == self.session.target:
            self._stage_stock(review)
        self.refreshStockCache()
        self._new_picture()

    def _stage_stock(self, review):
        self._stock = review
        self.session.draft = review.lights
        self.picture.interval = review.period * PERIOD_MS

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
        if path.lower().endswith(".dat"):
            return self._load_stock(path)
        self._discard_stock()
        loaded = self.picture.open(path)
        self._new_picture()
        return loaded

    @Slot()
    def clearImage(self):
        self._discard_stock()
        self.picture.clear()
        self._new_picture()

    def _picture_preset(self):
        return replace(cd2.EFFECT_BY_MODE[cd2.MODE_CUSTOM].preset, brightness=self.brightness)

    def _discard_stock(self):
        if self._stock is not None or self.isDefault:
            self.session.draft = self._picture_preset()
        self._stock = self._loading = self._awaiting_stock = None
        self._download.cancel()
        self._pool.clear()

    def shutdown(self):
        self._loading = self._awaiting_stock = None
        self._download.cancel(wait=True)
        self._pool.clear()
        self._pool.waitForDone()

    def _new_picture(self):
        self._repictured()
        self._reframed(moved=False)
        self.previewChanged.emit()
        self._relit()

    # what the page binds to

    @Property(bool, notify=imageChanged)
    def hasImage(self):
        return self.hasStock or bool(self.picture.images)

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
        return dock_picture.CROP_WIDTH

    @Property(int, constant=True)
    def holeHeight(self):
        return dock_picture.CROP_HEIGHT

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
            if self._stock is not None:
                period = lighting.js_round(value / PERIOD_MS)
                self._stage_stock(operations.review_stock(
                    self._stock.source, self._stock.target, period=period))
                self._relit()
            else:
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
        if self._stock is not None:
            return self.picture.stock_colours(self._stock.source.lights.frames)
        return self.picture.colours()

    @Property(list, constant=True)
    def wedgeCentres(self):
        """[x0, y0, x1, y1, …] for the preview, flat so nothing is unpacked."""
        flat = []
        for x, y in dock_picture.wedge_centres():
            flat += [x, y]
        return flat

    @Property(str, constant=True)
    def wedgeOutline(self):
        return dock_picture.WEDGE_OUTLINE

    @Property(int, constant=True)
    def wedgeViewWidth(self):
        return dock_picture.WEDGE_VIEW[0]

    @Property(int, constant=True)
    def wedgeViewHeight(self):
        return dock_picture.WEDGE_VIEW[1]

    @Property(float, constant=True)
    def wedgeRadius(self):
        return dock_picture.WEDGE_RADIUS

    # what it will cost

    @Property(int, notify=imageChanged)
    def imagePackets(self):
        return self._packets

    def _count_packets(self):
        """Packets, counted the way `charger.write_led_config` counts them."""
        if not self._frame_count:
            return 0
        palette = len(self._stock.lights.colours) if self._stock else 0
        blob = 6 + 3 * palette + self._frame_count * cd2.LED_COUNT * 3
        return math.ceil(blob / cd2.PACK_BYTES)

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
        return self.hasImage and self._frame_count > 0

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
        if self.busy or self.loadingStock or not self.session.selector or self._retained is not None:
            return
        draft = self.session.draft
        if self._stock is not None:
            if self._stock.target != self.session.target:
                return
            wanted = self._stock
        elif draft.mode == cd2.MODE_DEFAULT:
            return  # Command 20 alone has no frames.
        elif draft.mode == cd2.MODE_CUSTOM:
            if not self.canApplyImage:
                return
            period = (1 if self.frameCount == 1
                      else max(1, lighting.js_round(self.picture.interval / PERIOD_MS)))
            wanted = DockLights(draft.mode, 100, period, cd2.DIR_NONE, (), self.picture.pack())
        else:
            wanted = replace(draft, colours=draft.colours[:self.coloursUsed])
        request = self.session.start_upload()
        self._submitted_picture = self.picture.edit_key if draft.mode == cd2.MODE_CUSTOM else None
        self._progress = 0.0
        self._error = ""
        self._restated()
        self.busyChanged.emit()
        if request is self.session.upload:
            self.lightingRequested.emit(request, wanted)
