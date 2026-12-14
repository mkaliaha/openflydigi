# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Controller settings, verified readback and optimistic Qt controls.

The active target determines how a control is interpreted. Only its current
request can settle an edit, even after selecting the same controller again.
"""
from __future__ import annotations

from ..jobs.requests import SettingsTarget, SettingsRequest, SettingsReply

from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi import settings
from flydigi.application.settings import PendingSettings, SettingChange, reviewed_settings
from flydigi.domain.devices import SettingsRoute, selected_driver
from flydigi.domain.settings import SettingsControls
from .gpa6_settings import Gpa6SettingsModel, SettingsView

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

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
    screenObserved = Signal(dict)
    transportObserved = Signal(dict)
    failed = Signal(str, bool)
    status = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state = {}
        self._controls = SettingsControls(SettingsRoute.COMMAND)
        self._edits = PendingSettings(self._controls.route)
        self._pending = {}
        self._loaded = False
        self._recovery_required = False
        self._target = None
        self._review = None
        self._controller = None
        self._standalone = None
        self._sequence = self._last_observation = 0
        self._gpa6_settings = Gpa6SettingsModel(
            self, self._settings_view, self._enqueue, lambda message: self.failed.emit(message, False))
        self.changed.connect(self._gpa6_settings.sync)

    @Property(Gpa6SettingsModel, constant=True)
    def gpa6Settings(self):
        return self._gpa6_settings

    def bindGpa6(self, controller):
        self._controller = controller
        controller.changed.connect(self._gpa6_settings.sync)

    def connect_worker(self, worker):
        self._standalone = worker.settings_job
        self.readRequested.connect(self._standalone)
        self.writeRequested.connect(self._dispatch)
        worker.settings_finished.connect(self.finished)

    def _dispatch(self, request):
        if request.baseline is None and request.target.driver.settings is not SettingsRoute.EDITOR:
            self._standalone(request)
        elif not self._controller.submit_setting(request):
            self._settle(SettingsReply(request, error="Settings changed. Reload the controller."), submitted=False)

    def _can_edit(self):
        return self._controller is None or self._controller.can_edit_settings(self._review)

    def writing_standalone(self):
        return any(req.change and req.baseline is None for req in self._pending.values())

    def _settings_view(self):
        if not self._target or self._target.driver.settings is SettingsRoute.COMMAND or not self.loaded:
            return SettingsView()
        return SettingsView(
            self._target.uid, self._can_edit(),
            self._state.copy(), {key: edit.value for key, edit in self._edits.wanted.items()})

    def retire(self):
        if not self._target:
            return
        self._target.retired.set()
        self._review = None
        self._target = None
        self._pending.clear()
        self._edits.wanted.clear()
        self._loaded = False
        self._recovery_required = False
        self.changed.emit()

    def bind(self, code, uid):
        self.bind_target(uid, selected_driver(code) if uid else None)

    def bind_target(self, uid, driver):
        if self._target and (self._target.uid, self._target.driver) == (uid, driver):
            return
        self.retire()
        self._state = {}
        if uid:
            self._target = SettingsTarget(uid, driver)
            self._controls = SettingsControls(driver.settings)
            self._edits = PendingSettings(driver.settings)
        self.changed.emit()

    def _value(self, name, default=None):
        field = self._controls.field(name)
        edit = self._edits.wanted.get(field)
        return edit.value if edit else self._state.get(field, default)

    def _notify_observation(self):
        target = self._target
        transport = self._controls.transport(self._state)
        if transport is not None:
            self.transportObserved.emit(transport)
        elif self._controls.route is SettingsRoute.COMMAND:
            self.screenObserved.emit(self._state)
        if self._target is target:
            self.observed.emit(self._state)

    @Slot()
    def refresh(self):
        if not self._target:
            return
        # A settings-only read cannot advance a complete profile review.
        # Preserve drafts and revalidate the same snapshot used for writes.
        if (self._controller is not None and self._controller.loaded
                and self._controller.connected and not self._recovery_required):
            self._controller.refresh()
        elif self._controls.route is not SettingsRoute.EDITOR:
            self._sequence += 1
            request = SettingsRequest(self._target, self._sequence)
            self._pending[""] = request
            self.readRequested.emit(request)

    @Slot(str, bool)
    def setScreenSetting(self, name, value):
        if name in settings.SCREEN_FEATURES:
            self._write(name, value)

    def _write(self, name, value):
        field = self._controls.field(name)
        if not field or not self.loaded or not self._target:
            return
        if self._controls.route is not SettingsRoute.COMMAND:
            self.gpa6Settings.write(field, value)
        elif self._value(name) != value:
            self._enqueue(SettingChange(self._target.uid, field, value))

    def _enqueue(self, change):
        if self._edits.offer(change, self._pending):
            self._submit(change)
        self.changed.emit()

    def _submit(self, change):
        self._sequence += 1
        request = SettingsRequest(self._target, self._sequence, change.name, change, self._review)
        self._pending[change.name] = request
        if self._controller and self._controls.route is not SettingsRoute.COMMAND:
            self._controller.cancel_probe()
        self.writeRequested.emit(request)

    @Slot(object)
    def finished(self, reply):
        self._settle(reply, submitted=True)

    def _settle(self, reply, *, submitted):
        request = reply.request
        name = request.name
        reviewed = self._review is request.baseline
        installed = False
        if submitted and request.baseline is not None and self._controller is not None:
            # Even a detached operation owes its controller a final settlement.
            # Publishing an accepted snapshot also advances our verified state.
            installed = self._controller.finish_setting(reply, reviewed=reviewed)
            if installed is None:
                return
            reviewed = reviewed and installed and self._review is reply.snapshot
        if self._target is not request.target or self._pending.get(name) is not request:
            return
        if reply.reload_required and reply.job is not None and reply.job.dispatched.is_set():
            self.setRecoveryRequired(True)
        # Another command can read this same block. It can update the verified
        # baseline, but only the owning request can settle an optimistic edit.
        fresh = request.sequence > self._last_observation and (not request.change or reviewed)
        if request.change is None and self._controller is not None and self._review is not None:
            fresh = False
        if fresh and reply.observed is not None:
            self._last_observation = request.sequence
            if not installed:
                self._state = self._controls.observed(reply.observed)
                self._loaded = True
                self._notify_observation()
                if self._target is not request.target:
                    return
        if self._pending.get(name) is not request:
            return
        del self._pending[name]
        route = request.target.driver.settings
        follow = None
        if request.change is not None:
            follow = self._edits.complete(
                request.change, self._state, confirmed=reply.confirmed and not reply.error,
                reviewed=fresh and reply.observed is not None and self.loaded and self._can_edit(),
                baseline=request.baseline, current=self._review, observed=reply.global_data)
            if follow:
                self._submit(follow)
                if self._target is not request.target:
                    return
        if reply.error:
            self.failed.emit(reply.error, reply.disconnected)
        elif request.change:
            if not reply.confirmed:
                message = (describe_setting(name, self._state) if route is SettingsRoute.COMMAND
                           else "Controller setting")
                self.failed.emit(message + " (change not confirmed)", False)
            elif fresh and (not follow or route is not SettingsRoute.COMMAND):
                message = (describe_setting(name, self._state) if route is SettingsRoute.COMMAND
                           else "Controller setting verified")
                if reply.recovery_path:
                    message += f". Recovery copy at {reply.recovery_path}"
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

    def gpa6Snapshot(self, snapshot):
        """Project the same RAM 1 that the GPA6 editor reviewed for Save."""
        if (not self._target or self._target.driver.settings is SettingsRoute.COMMAND
                or self._target.uid != snapshot.uid):
            return
        # A complete review supersedes prior passive reads, even when the
        # reviewed values are unchanged. Keep pending writes bound to their own replies.
        self._pending.pop("", None)
        self._review = snapshot
        was_loaded = self.loaded
        self._recovery_required = False
        state = reviewed_settings(snapshot)
        if was_loaded == bool(state) and self._state == state:
            return
        self._state = state
        self._loaded = bool(state)
        if state:
            self._notify_observation()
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
        return self.loaded and self._controls.usable(name, self._state, debounce=self.stickDebounce)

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
        return self._usable("auto_calibration")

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
        return self._controls.sleep_max

    @Property(str, notify=changed)
    def sleepText(self):
        if not self._loaded:
            return ""
        return f"{self.sleepMinutes} min" if self.sleepMinutes else "never"

    # -- the two stick numbers ---------------------------------------------

    def _index(self, name):
        values = self._controls.choices(name)
        current = self._value(name)
        return values.index(current) if current in values else -1

    def _choose(self, name, index):
        values = self._controls.choices(name)
        if 0 <= index < len(values):
            self._write(name, values[index])

    @Property("QStringList", notify=changed)
    def precisionNames(self):
        return [f"{bits}-bit" for bits in self._controls.precision_bits()]

    @Property(int, notify=changed)
    def precision(self):
        return self._index("precision")

    @precision.setter
    def precision(self, index):
        self._choose("precision", int(index))

    @Property(list, notify=changed)
    def sensitivityNames(self):
        return [settings.sensitivity_name(value) for value in self._controls.choices("sensitivity")]

    @Property(int, notify=changed)
    def sensitivity(self):
        return self._index("sensitivity")

    @sensitivity.setter
    def sensitivity(self, index):
        self._choose("sensitivity", int(index))

    @Property("QStringList", notify=changed)
    def reportRateNames(self):
        return [f"{rate} Hz" for rate in self._controls.choices("report_rate")]

    @Property(int, notify=changed)
    def reportRate(self):
        return self._index("report_rate")

    @reportRate.setter
    def reportRate(self, index):
        self._choose("report_rate", int(index))

    @Property(str, notify=changed)
    def reportRateText(self):
        if not self.loaded:
            return ""
        value = int(self._value("report_rate", 0))
        rate = self._controls.rate_hz(value)
        return f"{rate} Hz" if rate is not None else f"default ({value})"
