# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Device settings: the pad's own state, as opposed to a profile's.

Everything here survives switching profiles and belongs to the controller
rather than to one of its four slots. That is the whole organising idea of the
page, and it is why there is no apply/save footer: these commands take effect as
they land and there is nothing to commit.

**What is written is not what is shown.** Every write is followed by a read of
the whole block, and the model takes its state from that read. The pad forces
this rather than caution doing it: a command-19 reply echoes the value and never
the sub-id, so an acknowledgement says "a setting was written" and nothing about
which. The switch moves optimistically so the UI does not lag a second behind a
click, and the read-back is what it settles on.

Two of the ten features are not here. **Always-on display** and **status bar**
are the same command and the same reply, but they are the screen's, and they are
on the Screen page where someone looking for them will be. Two more are absent
because the pad says so: motion debounce and audio come back unsupported on a
k5, and `usable` is what hides them rather than a hard-coded list.
"""
from __future__ import annotations

from ..jobs.requests import SettingsTarget, SettingsRequest, SettingsReply

from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi import settings
from flydigi.application.settings import SettingChange
from flydigi.domain.devices import SettingsRoute, selected_driver
from ..apex6 import SETTING_FIELDS, settings_state
from .gpa6_settings import Gpa6SettingsModel, REPORT_RATES, RESOLUTIONS, SettingsView

PAGE_FIELDS = {field: name for name, field in SETTING_FIELDS.items()}

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

# The picker's order is by resolution; the wire's is the order Flydigi declared
# the enum in, which puts 9- and 11-bit after 12. Sorting here rather than
# renumbering there keeps the one thing that must not move -- the wire value --
# exactly as the pad reports it.
PRECISION_WIRE = tuple(value for value, _bits in sorted(
    ((value, bits) for value, bits in enumerate(settings.PRECISION_BITS) if bits),
    key=lambda pair: pair[1]))
PRECISION_NAMES = [settings.precision_name(value) for value in PRECISION_WIRE]

# Seven wire values, ascending, which runs from most to least sensitive. Space
# Station collapses them into three choices; this does not, because the pad can
# report any of the seven and a three-way picker could not show four of them.
SENSITIVITY_WIRE = settings.SENSITIVITY_VALUES
SENSITIVITY_NAMES = [settings.sensitivity_name(value) for value in SENSITIVITY_WIRE]

# The switches this page owns, in the order they appear on it.
SWITCHES = ("quick_switch", "stick_debounce", "auto_calibration",
            "stick_rebound", "mapping_switch")

# What each setting is called in a sentence. Here rather than in the QML because
# both pages share one command block and report readback in the status bar.
SETTING_LABELS = {
    "quick_switch": "Quick-switch config",
    "xbox_home": "The Xbox home button",
    "motion_debounce": "Motion debounce",
    "mapping_switch": "Turbo button shortcuts",
    "stick_debounce": "Stick debounce",
    "auto_calibration": "Stick auto-calibration",
    "stick_rebound": "The rebound filter",
    "status_bar_always_on": "The status bar",
    "always_on": "The always-on display",
    "audio": "Audio",
    "sleep_minutes": "Sleep",
    "precision": "Stick precision",
    "sensitivity": "Centre sensitivity",
    "report_rate": "Report rate",
}


def describe_setting(name, state):
    """One sentence about a setting, taken from the block the pad read back.

    From the read-back and not from what was requested, which is the whole point
    of reading it back: the pad acknowledges settings it does not have.
    """
    label = SETTING_LABELS.get(name, name)
    if name == "sleep_minutes":
        return f"{label}: {settings.describe(state)['sleep']}"
    if name == "precision":
        return f"{label}: {settings.precision_name(state['precision'])}"
    if name == "sensitivity":
        return f"{label}: {settings.sensitivity_name(state['sensitivity'])}"
    if name == "report_rate":
        return f"{label}: {settings.describe(state)['report_rate']}"
    if not state.get(f"{name}_usable"):
        # The honest answer when the pad acknowledged a feature it does not
        # have. Silence here would read as success.
        return f"{label}: not supported on this pad"
    return f"{label}: {'on' if state.get(name) else 'off'}"


@QmlElement
class SettingsModel(QObject):
    """One verified block, with optimistic edits kept separately per field."""

    changed = Signal()
    readRequested = Signal(object)
    writeRequested = Signal(object)
    observed = Signal(dict)
    globalVerified = Signal(object, object)
    reviewStale = Signal(object)
    failed = Signal(str, bool)
    status = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state = {}
        self._wanted = {}
        self._pending = {}
        self._loaded = False
        self._recovery_required = False
        self._target = None
        self._review = None
        self._can_edit = lambda: True
        self._cancel_probe = lambda: None
        self._sequence = self._last_observation = 0
        self._native_settings = Gpa6SettingsModel(
            self, self._settings_view, self._enqueue, lambda message: self.failed.emit(message, False))
        self.changed.connect(self._native_settings.sync)

    @Property(Gpa6SettingsModel, constant=True)
    def nativeSettings(self):
        return self._native_settings

    def bindNative(self, controller):
        # The independent settings endpoint still serves standalone pages.
        # An open profile must honor the same conflict and recovery gates.
        self._can_edit = lambda: not (controller.reloadRequired or controller.profile_busy)
        self._cancel_probe = controller.cancel_probe
        controller.stateChanged.connect(self._native_settings.sync)

    def writing_native(self):
        return self.apex6 and any(self._pending)

    def _settings_view(self):
        if not self._target or self._target.driver.settings is not SettingsRoute.INDEPENDENT or not self.loaded:
            return SettingsView()
        return SettingsView(
            self._target.uid, self._can_edit(),
            {field: self._state[name] for name, field in SETTING_FIELDS.items()},
            {change.name: change.value for change in self._wanted.values()})

    def retire(self):
        if not self._target:
            return
        self._target.retired.set()
        self._review = None
        self._target = None
        self._pending.clear()
        self._wanted.clear()
        self._loaded = False
        self._recovery_required = False
        self.changed.emit()

    def bind(self, code, uid):
        driver = selected_driver(code) if uid else None
        if self._target and (self._target.uid, self._target.driver) == (uid, driver):
            return
        self.retire()
        self._state = {}
        if uid:
            self._target = SettingsTarget(uid, driver)
        self.changed.emit()

    @Property(bool, notify=changed)
    def apex6(self):
        return bool(self._state.get("apex6"))

    def _value(self, name, default=None):
        return self._wanted[name].value if name in self._wanted else self._state.get(name, default)

    @Slot()
    def refresh(self):
        if self._target:
            self._sequence += 1
            request = SettingsRequest(self._target, self._sequence)
            self._pending[""] = request
            self.readRequested.emit(request)

    @Slot(int, bool)
    def setScreenSetting(self, sub_id, value):
        name = {settings.SUB_OFF_SCREEN: "always_on",
                settings.SUB_STATUS_BAR: "status_bar_always_on"}.get(sub_id)
        if name and not self.apex6:
            self._write(name, value)

    def _write(self, name, value):
        if not self.loaded or not self._target:
            return
        if self.apex6:
            if name in SETTING_FIELDS:
                self.nativeSettings.write(SETTING_FIELDS[name], value)
        elif self._value(name) != value:
            self._enqueue(SettingChange(self._target.uid, name, value))

    def _enqueue(self, change):
        name = PAGE_FIELDS[change.name] if self.apex6 else change.name
        self._wanted[name] = change
        # A0 verifies a whole RAM block. Only dispatch the next field once
        # the previous readback has rebased the review. An empty key is a read.
        if name not in self._pending and (not self.apex6 or not any(self._pending)):
            self._submit(name, change)
        self.changed.emit()

    def _submit(self, name, change):
        self._sequence += 1
        request = SettingsRequest(self._target, self._sequence, name, change, self._review)
        self._pending[name] = request
        if self.apex6:
            self._cancel_probe()
        self.writeRequested.emit(request)

    def _advance_native(self, reply, wanted, *, reviewed):
        """Continue a burst only after verifying and adopting the previous A0."""
        request = reply.request
        if not (reviewed and reply.confirmed and not reply.error
                and reply.observed is not None and self.loaded and self._can_edit()):
            self._wanted.clear()
            return
        if request.baseline is not None and (self._review is None
                                             or self._review.global_data != reply.global_data):
            self._wanted.clear()
            return
        if wanted != request.change:
            self._wanted[request.name] = wanted
        for field in tuple(self._wanted):
            change = self._wanted[field]
            if change.value != self._state.get(field):
                self._submit(field, change)
                return
            del self._wanted[field]

    @Slot(object)
    def finished(self, reply):
        request = reply.request
        name = request.name
        if self._target is not request.target or self._pending.get(name) is not request:
            return
        reviewed = self._review is request.baseline
        # Another command can read this same block. It can update the verified
        # baseline, but only the owning request can settle an optimistic edit.
        fresh = request.sequence > self._last_observation and (not request.change or reviewed)
        if fresh and reply.observed is not None:
            self._last_observation = request.sequence
            self._state = (settings_state(reply.observed) if self._target.driver.settings is SettingsRoute.INDEPENDENT
                           else dict(reply.observed))
            self._loaded = True
            if (request.change is not None and reply.confirmed and not reply.error
                    and reply.global_data is not None):
                self.globalVerified.emit(request.change, reply.global_data)
                if self._target is not request.target:
                    return
            self.observed.emit(self._state)
            if self._target is not request.target:
                return
        if self._pending.get(name) is not request:
            return
        del self._pending[name]
        wanted = self._wanted.pop(name, None)
        route = request.target.driver.settings
        if request.change is not None and route is SettingsRoute.INDEPENDENT:
            self._advance_native(reply, wanted, reviewed=fresh)
            if self._target is not request.target:
                return
        if reply.error:
            if reply.review_stale and request.baseline is not None:
                self.reviewStale.emit(request.baseline)
                if self._target is not request.target:
                    return
            self.failed.emit(reply.error, reply.disconnected)
        elif request.change:
            if not reply.confirmed:
                self.failed.emit(describe_setting(name, self._state) + " (change not confirmed)", False)
            elif route is SettingsRoute.COMMAND and wanted != request.change and wanted.value != self._state.get(name):
                # Multiple edits during one exchange collapse to the last one.
                # Never schedule another write after uncertain verification.
                self._wanted[name] = wanted
                self._submit(name, wanted)
            elif fresh:
                message = "Controller setting verified" if self.apex6 else describe_setting(name, self._state)
                if reply.recovery_path:
                    message += ". Recovery copy saved."
                self.status.emit(message)
        self.changed.emit()

    @Property(bool, notify=changed)
    def xboxHome(self):
        return self._flag("xbox_home")

    @xboxHome.setter
    def xboxHome(self, value):
        self._set_flag("xbox_home", value)

    @Property(bool, notify=changed)
    def thirdParty(self):
        return self._flag("third_party")

    @thirdParty.setter
    def thirdParty(self, value):
        self._set_flag("third_party", value)

    def nativeSnapshot(self, snapshot):
        """Project the same RAM 1 that the native editor reviewed for Save."""
        if (not self._target or self._target.driver.settings is not SettingsRoute.INDEPENDENT
                or self._target.uid != snapshot.uid):
            return
        view = SettingsView.from_snapshot(snapshot, editable=True)
        self._review = snapshot
        was_loaded = self.loaded
        self._recovery_required = False
        state = settings_state(view.values) if view.values else {}
        if was_loaded == bool(state) and self._state == state:
            return
        self._state = state
        self._loaded = bool(state)
        if state:
            self.observed.emit(state)
        self.changed.emit()

    def setRecoveryRequired(self, required):
        # A settings-only poll can refresh the display data, but cannot
        # authorize further writes while the active profile is uncertain.
        if self._recovery_required != required:
            self._recovery_required = required
            if required:
                self._loaded = False
            self.changed.emit()

    @Property(bool, notify=changed)
    def loaded(self):
        """False until the first verified read or while recovering from an uncertain A0."""
        return self._loaded and not self._recovery_required

    # -- the switches -------------------------------------------------------

    def _flag(self, name):
        return bool(self._value(name))

    def _usable(self, name):
        # Unread means unavailable, not unsupported: a page built before the
        # first reply would otherwise announce that the pad supports nothing.
        return self._loaded and bool(self._state.get(f"{name}_usable"))

    def _set_flag(self, name, value):
        self._write(name, bool(value))

    @Property(bool, notify=changed)
    def quickSwitch(self):
        return self._flag("quick_switch")

    @quickSwitch.setter
    def quickSwitch(self, value):
        self._set_flag("quick_switch", value)

    @Property(bool, notify=changed)
    def quickSwitchUsable(self):
        return self._usable("quick_switch")

    @Property(bool, notify=changed)
    def stickDebounce(self):
        return self._flag("stick_debounce")

    @stickDebounce.setter
    def stickDebounce(self, value):
        self._set_flag("stick_debounce", value)

    @Property(bool, notify=changed)
    def stickDebounceUsable(self):
        return self._usable("stick_debounce")

    @Property(bool, notify=changed)
    def autoCalibration(self):
        return self._flag("auto_calibration")

    @autoCalibration.setter
    def autoCalibration(self, value):
        self._set_flag("auto_calibration", value)

    @Property(bool, notify=changed)
    def autoCalibrationUsable(self):
        """Supported, and only reachable while stick debounce is on.

        Flydigi's own string for the debounce toggle says turning it off
        disables auto-calibration, so the dependency is theirs and not an
        invention here -- the page greys the row rather than leaving a switch
        that silently does nothing.
        """
        return self._usable("auto_calibration") and (self.apex6 or self._flag("stick_debounce"))

    @Property(bool, notify=changed)
    def stickRebound(self):
        return self._flag("stick_rebound")

    @stickRebound.setter
    def stickRebound(self, value):
        self._set_flag("stick_rebound", value)

    @Property(bool, notify=changed)
    def stickReboundUsable(self):
        return self._usable("stick_rebound")

    @Property(bool, notify=changed)
    def mappingSwitch(self):
        return self._flag("mapping_switch")

    @mappingSwitch.setter
    def mappingSwitch(self, value):
        self._set_flag("mapping_switch", value)

    @Property(bool, notify=changed)
    def mappingSwitchUsable(self):
        return self._usable("mapping_switch")

    # -- sleep --------------------------------------------------------------

    @Property(int, notify=changed)
    def sleepMinutes(self):
        return int(self._value("sleep_minutes", 0))

    @sleepMinutes.setter
    def sleepMinutes(self, value):
        value = max(0, min(self.sleepMax, int(value)))
        self._write("sleep_minutes", value)

    @Property(int, notify=changed)
    def sleepMax(self):
        return self.nativeSettings.sleepMax if self.apex6 else settings.SLEEP_MAX_MINUTES

    @Property(str, notify=changed)
    def sleepText(self):
        if not self._loaded:
            return ""
        return f"{self.sleepMinutes} min" if self.sleepMinutes else "never"

    # -- the two stick numbers ---------------------------------------------

    @Property("QStringList", notify=changed)
    def precisionNames(self):
        return self.nativeSettings.resolutionNames if self.apex6 else PRECISION_NAMES

    def _precision_values(self):
        return RESOLUTIONS if self.apex6 else PRECISION_WIRE

    @Property(int, notify=changed)
    def precision(self):
        """Index into `precisionNames`, or -1 for a value outside the enum."""
        wire = int(self._value("precision", -1))
        values = self._precision_values()
        return values.index(wire) if wire in values else -1

    @precision.setter
    def precision(self, index):
        values = self._precision_values()
        if not 0 <= int(index) < len(values) or self.precision == int(index):
            return
        self._write("precision", values[int(index)])

    @Property(list, constant=True)
    def sensitivityNames(self):
        return SENSITIVITY_NAMES

    @Property(int, notify=changed)
    def sensitivity(self):
        wire = int(self._value("sensitivity", -1))
        return SENSITIVITY_WIRE.index(wire) if wire in SENSITIVITY_WIRE else -1

    @sensitivity.setter
    def sensitivity(self, index):
        if not 0 <= int(index) < len(SENSITIVITY_WIRE) or self.sensitivity == int(index):
            return
        self._write("sensitivity", SENSITIVITY_WIRE[int(index)])

    @Property("QStringList", constant=True)
    def reportRateNames(self):
        return self.nativeSettings.rateNames

    @Property(int, notify=changed)
    def reportRate(self):
        value = self._value("report_rate")
        return REPORT_RATES.index(value) if value in REPORT_RATES else -1

    @reportRate.setter
    def reportRate(self, index):
        if self.apex6:
            self.nativeSettings.choose("usb_report_rate_hz", int(index))

    # -- report rate, which is shown and not offered -----------------------

    @Property(str, notify=changed)
    def reportRateText(self):
        """What the pad reports, in words. Read-only, and deliberately.

        This pad answers 0, which is not in Flydigi's `{1000: 1, 500: 2, ...}`
        map, so what a write would do to it has never been observed -- and both
        its input endpoints already declare the 1 ms interval that is the
        ceiling for a full-speed device. There is nothing to gain and a working
        rate to lose. `tools/flydigi-settings report-rate --i-know` exists for
        the bench; a control here would be an invitation.
        """
        if not self._loaded:
            return ""
        value = int(self._value("report_rate", 0))
        if self.apex6:
            return f"{value} Hz"
        rate = settings.report_rate_hz(value)
        return f"{rate} Hz" if rate else f"default ({value})"
