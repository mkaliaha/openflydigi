# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""DualSense mode as state a view can bind to.

Each model belongs to one physical pad: the virtual pad presents
a DualSense and any DS5-aware game gets it, including games Flydigi has never
heard of. `flydigi.dsmode` owns everything factual here -- the command line, the
module, what counts as running -- so this page and the CLI cannot disagree.

The relay can also start from a terminal. Read the pad's session record
to track it, including after the window returns from the tray. DesktopTray
stops all active relays before quitting, even if this page was never opened.

Starting a proxy or replacing its controller client returns at once.
A separate stop thread waits for the relay to put the pad's motors and
triggers back.
"""
from PySide6.QtCore import Property, QObject, QSettings, QThread, QTimer, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi import dsmode, host_client
from flydigi.ds5_session import Capability, RelayControls
from .trigger_tuning import TriggerTuningModel

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

# Refresh the selected session while the page is open.
POLL_MS = 2000


class StopThread(QThread):
    """SIGTERM, then wait. On a thread because the wait is up to five seconds.

    Short-lived by construction, which is what makes it safe to `wait()` on at
    shutdown -- unlike anything that lives as long as the relay does.
    """

    def __init__(self, selector, parent):
        super().__init__(parent)
        self.selector = selector
        self.outcome = False, "Relay stop did not complete."

    def run(self):
        try:
            ok = host_client.stop_relay(self.selector)
        except (host_client.HelperError, OSError, ValueError) as exc:
            self.outcome = False, str(exc)
        else:
            self.outcome = ok, ""


@QmlElement
class DsModeModel(QObject):
    """What the DualSense page binds to."""

    changed = Signal()
    busyChanged = Signal()
    settingsChanged = Signal()
    sessionChanged = Signal()
    refreshRequested = Signal()
    statsChanged = Signal()
    pollingChanged = Signal()
    failed = Signal(str)
    # Ordinary news, which is most of it. Stopping is something the user asked
    # for, and even an unasked-for clean exit is not a fault -- reporting either
    # through `failed` put a red banner and the relay's whole closing summary on
    # screen for pressing the switch off.
    note = Signal(str)

    def __init__(self, parent=None, *, selector="", route=None):
        super().__init__(parent)
        self.selector = selector
        self._route = route
        self._features = route.capabilities if route else frozenset()
        self._settings = QSettings("openflydigi", "openflydigi")
        self._hide_key = f"dualsense/{selector}/hidePhysical"
        self._hide = self._settings.value(self._hide_key, False, type=bool) if selector else False
        # Both routes stage one alternate renderer with grip audio. Keep
        # the previous preference keys so existing controller choices survive.
        self._trigger_field = "fusion_triggers" if self.supportsFusion else "adjustable_triggers"
        key = "fusionTriggers" if self.supportsFusion else "generalTriggers"
        self._trigger_key = f"dualsense/{selector}/{key}"
        self._alternate = self._settings.value(self._trigger_key, False, type=bool) if selector else False
        self._controls = RelayControls()
        self._state = dsmode.state(self.selector, sessions={})
        self._helper_error = ""
        self._proc = None
        self._stopper = None
        self._client = None
        self._replacing = None
        self._staged = None
        self.changed.connect(self.settingsChanged)
        self._tuning = None
        self._saving_for = None
        self._tuning_pending = False
        self._motors = self._state.get("motors", True)
        self._stats = {}
        self._detail = ""
        self._starting = False
        self._asked_to_stop = False
        self._polling = False
        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self._repoll)

    # -- state -------------------------------------------------------------

    @Property(bool, constant=True)
    def experimental(self):
        return Capability.EXPERIMENTAL in self._features

    @Property(bool, constant=True)
    def supportsFusion(self):
        return Capability.FUSION_TRIGGERS in self._features

    @Property(bool, notify=changed)
    def supportsAdjustable(self):
        return (Capability.ADJUSTABLE_TRIGGERS in self._features
                and (not self.running or self._trigger_field in self._state))

    @Property(bool, constant=True)
    def exclusive(self):
        return Capability.EXCLUSIVE_HANDLE in self._features

    @Property(bool, constant=True)
    def stereoWaveforms(self):
        return Capability.STEREO_WAVEFORMS in self._features

    @Property(bool, constant=True)
    def replaysTriggers(self):
        return Capability.REPLAY_TRIGGERS in self._features

    @Property(bool, notify=changed)
    def inputConflict(self):
        return self._controls.input_conflict

    @Property(bool, notify=changed)
    def canStart(self):
        return self._controls.can_start and not self._helper_error

    @Property(bool, notify=changed)
    def waitingForController(self):
        return self._state.get("client_pid") == 0

    @Property(str, notify=changed)
    def controllerError(self):
        error = self._state.get("controller_error")
        if not error:
            return ""
        hint = f"See {self.logPath}" if self._state["logged"] else "See the terminal that started the proxy."
        return f"{error}\n{hint}"

    @Property(str, constant=True)
    def attachCommand(self):
        if not self._route or not self.selector:
            return ""
        return dsmode.attach_command(self.selector, self._route)

    @Property(bool, notify=changed)
    def canConfigure(self):
        if not self.running:
            return self.canStart
        return bool(self._state.get("client_pid") and self._state.get("restartable") and not self._helper_error)

    @Property(TriggerTuningModel, constant=True)
    def triggerTuning(self):
        if self._tuning is None:
            self._tuning = TriggerTuningModel(self)
            self._tuning.changed.connect(self.settingsChanged)
            self._tuning.saved.connect(self._tuning_saved)
        return self._tuning

    def _tuning_dirty(self):
        # Applying a switch back to Space Station also saves the edits
        # made while the adjustable renderer was in use.
        return (self._tuning is not None and self._tuning.dirty
                and (self.adjustableTriggers or self._state.get("adjustable_triggers", False)))

    @Property(bool, notify=settingsChanged)
    def hasChanges(self):
        return self._staged is not None or self._tuning_dirty() or (self.adjustableTriggers and self._tuning_pending)

    @Property(str, notify=changed)
    def helperError(self):
        return self._helper_error

    def set_controls(self, controls):
        if controls != self._controls:
            self._controls = controls
            self.changed.emit()

    @Property(bool, notify=changed)
    def available(self):
        """Whether this kernel has vhci-hcd at all.

        Apart from `moduleLoaded` on purpose: not loaded is not a problem, since
        the privileged helper loads it when DS mode is switched on. No
        module in the kernel is a problem, and a different sentence.
        """
        return bool(self._state.get("available"))

    @Property(bool, notify=changed)
    def moduleLoaded(self):
        return bool(self._state.get("loaded"))

    @Property(bool, notify=changed)
    def running(self):
        return bool(self._state.get("running"))

    @Property(bool, notify=busyChanged)
    def busy(self):
        return (self._starting or self._stopper is not None or self._replacing is not None
                or self._saving_for is not None)

    @Property(bool, notify=changed)
    def motors(self):
        """Whether haptic audio should drive this pad’s motors."""
        return self._staged[0] if self._staged else self._motors

    @motors.setter
    def motors(self, value):
        value = bool(value)
        if self.busy or not self.canConfigure or self.motors == value:
            return
        if self.running:
            self._stage(value, self._alternate_selected())
        else:
            self._motors = value
        self.changed.emit()

    @Property(bool, notify=changed)
    def hidePhysical(self):
        if self.running:
            return self._state.get("hide_physical", False)
        return self._hide

    @hidePhysical.setter
    def hidePhysical(self, value):
        if self.selector and not self.running and not self.busy and self._hide != bool(value):
            self._hide = bool(value)
            self._settings.setValue(self._hide_key, self._hide)
            self._settings.sync()
            self.changed.emit()

    @Property(bool, notify=changed)
    def fusionTriggers(self):
        return self.supportsFusion and self._alternate_selected()

    @fusionTriggers.setter
    def fusionTriggers(self, value):
        if self.supportsFusion:
            self._select_renderer(bool(value))

    @Property(bool, notify=changed)
    def adjustableTriggers(self):
        return self.supportsAdjustable and self._alternate_selected()

    @adjustableTriggers.setter
    def adjustableTriggers(self, value):
        if self.supportsAdjustable:
            self._select_renderer(bool(value))

    def _alternate_selected(self):
        if self._staged:
            return self._staged[1]
        return self._state.get(self._trigger_field, False) if self.running else self._alternate

    def _select_renderer(self, value):
        if self.busy or not self.canConfigure or self._alternate_selected() == value:
            return
        if self.running:
            self._stage(self.motors, value)
        else:
            self._remember_renderer(value)
        self.changed.emit()

    def _remember_renderer(self, value):
        self._alternate = value
        self._settings.setValue(self._trigger_key, value)
        self._settings.sync()

    @Property(bool, notify=changed)
    def physicalHidden(self):
        return self._state.get("masked", False)

    @Property(str, notify=statsChanged)
    def detail(self):
        return self._detail

    @Property(bool, notify=statsChanged)
    def statsAvailable(self):
        return "reports" in self._stats

    @Property(int, notify=statsChanged)
    def outputReports(self):
        """HID output reports received from the host."""
        return self._stats.get("out", 0)

    @Property(int, notify=statsChanged)
    def hapticUrbs(self):
        """Audio blocks accepted by the controller client, including silence."""
        return self._stats.get("iso_urbs", 0)

    @Property(int, notify=statsChanged)
    def inputReports(self):
        """Input reports sent by the active controller client."""
        return self._stats.get("reports", 0)

    @Property(bool, notify=statsChanged)
    def padConnected(self):
        """Assume connected until the client reports the physical pad has gone away."""
        return bool(self._stats.get("pad", 1))

    @Property(int, notify=statsChanged)
    def padDrops(self):
        """How many times the pad has left the bus this session."""
        return self._stats.get("drops", 0)

    @Property(str, constant=True)
    def ignoreDevices(self):
        """SDL fallback when the selected physical pad remains visible."""
        return dsmode.ignore_devices(self._route) if self._route else ""

    @Property(str, constant=True)
    def logPath(self):
        return dsmode.log_path(self.selector) if self.selector else ""

    # -- actions -----------------------------------------------------------

    def _active_settings(self):
        return self._state["motors"], self._state.get(self._trigger_field, False)

    def _stage(self, motors, alternate):
        draft = (motors, alternate)
        self._staged = None if draft == self._active_settings() else draft

    @Slot()
    def applyChanges(self):
        if self.busy or not self.running or not self.canConfigure or not self.hasChanges:
            return
        if self._tuning_dirty():
            self._save_before_launch()
            return
        self._restart_client()

    def _save_before_launch(self):
        if not self._tuning.ready:
            return
        # The write is asynchronous. A different controller process may
        # have attached by the time the saved configuration is available.
        self._saving_for = self._state.get("pid"), self._state.get("client_pid")
        self.busyChanged.emit()
        self._tuning.save()

    @Slot(bool)
    def _tuning_saved(self, ok):
        target = self._saving_for
        if target is None:
            return
        self._saving_for = None
        if not ok:
            self.failed.emit(f"Could not save Apex 5 trigger tuning: {self._tuning.error}")
        elif target == (self._state.get("pid"), self._state.get("client_pid")):
            if not self.running:
                self._start()
            else:
                # Saving changes the file, but the original client still
                # needs a restart, including after a failed launch.
                self._tuning_pending = True
                if self.canConfigure:
                    self._restart_client()
        self.busyChanged.emit()
        self.changed.emit()

    def _restart_client(self):
        pid = self._state["client_pid"]
        try:
            self._client = dsmode.restart_controller(
                self.selector, pid, self._route, motors=self.motors, **{self._trigger_field: self._alternate_selected()})
        except (OSError, ValueError) as exc:
            self.failed.emit(f"Could not restart the controller client: {exc}")
            return
        self._replacing = pid
        self.busyChanged.emit()
        # A save can finish after this pad's page has been left. Poll
        # through replacement without taking ownership of page visibility.
        self._poll.start()
        self._repoll()

    @Slot()
    def refresh(self):
        """Re-read the system's state, and keep re-reading it.

        Unchanged for the QML that calls this: still "now, and every couple of
        seconds after". What is new is that `polling` can turn the second half
        of that back off again.
        """
        if self.polling:
            self._repoll()
        else:
            # Enabling polling takes the first reading immediately.
            self.polling = True

    @Slot(bool)
    def setRunning(self, value):
        if value:
            self._start()
        else:
            self._stop()

    def _start(self):
        if self.running or self.busy or not self.canStart or not self.selector:
            return
        if not self.available:
            # The switch is disabled in this state, so getting here means
            # something else asked. Say why rather than spending an
            # authentication on a modprobe that cannot succeed.
            self.failed.emit("DualSense mode needs the vhci-hcd kernel module, "
                             "and this kernel does not have it.")
            return
        if self._tuning_dirty():
            self._save_before_launch()
            return
        self._stats = {}
        self._asked_to_stop = False
        self._detail = "Waiting for permission to attach a USB device…"
        self._starting = True
        self.statsChanged.emit()
        try:
            self._proc = dsmode.start(device=self.selector, route=self._route,
                                      motors=self._motors, haptics=False, hide_physical=self._hide,
                                      **{self._trigger_field: self._alternate})
        except (OSError, ValueError) as exc:
            self._starting = False
            self._proc = None
            self._detail = ""
            self.statsChanged.emit()
            self.failed.emit(f"Could not start DualSense mode: {exc}")
            return
        self.busyChanged.emit()
        self.refresh()

    def _stop(self):
        if not self.running or self.busy:
            return
        self._asked_to_stop = True
        self._detail = "Stopping…"
        self.statsChanged.emit()
        self._stopper = StopThread(self.selector, self)
        self._stopper.finished.connect(self._stopped)
        self._stopper.start()
        self.busyChanged.emit()

    @Slot()
    def _stopped(self):
        if self._stopper is None or self.sender() is not self._stopper:
            return
        ok, error = self._stopper.outcome
        self._stopper.deleteLater()
        self._stopper = None
        self._repoll()
        self.busyChanged.emit()
        if not ok:
            # It is still running, so whatever it does next is not something
            # this asked for any more.
            self._asked_to_stop = False
            self.failed.emit(error or f"The DualSense relay for {self.selector} is still running.")

    # -- polling -----------------------------------------------------------

    @Property(bool, notify=pollingChanged)
    def polling(self):
        """Poll the selected session while the page is visible."""
        return self._polling

    @polling.setter
    def polling(self, value):
        if bool(value) == self.polling:
            return
        self._polling = bool(value)
        if value:
            # Whoever turned this on is about to show the answer, and the last
            # one may be two seconds old -- or, on the first page visit of a
            # session, as old as the app.
            self._poll.start()
            self._repoll()
        elif self._replacing is None:
            # A switch to a different pad must still let Apply finish.
            self._poll.stop()
        self.pollingChanged.emit()

    def _repoll(self):
        self.refreshRequested.emit()

    def _update_client(self, was):
        pid = self._state.get("client_pid")
        managed = self.running and self.canConfigure
        if managed or (self.running and pid is None):
            self._motors = self._state.get("motors", self._motors)
        same_proxy = self._state.get("pid") == was.get("pid")
        code = self._client.poll() if self._client else None
        if code is not None:
            self._client = None
            if code and same_proxy and self.running and not self._asked_to_stop:
                self.failed.emit(f"Controller client exited with status {code}. See {self.logPath}")

        if self._replacing is not None:
            # The proxy can briefly report no client or an unpublished client.
            if same_proxy and self._client and (not managed or pid == self._replacing):
                return
            if (same_proxy and managed and pid != self._replacing and not code
                    and self._trigger_field in self._state and self._staged == self._active_settings()):
                self._remember_renderer(self._staged[1])
            retry = self._tuning_pending and same_proxy and managed and pid == self._replacing
            self._replacing = None
            if not self.polling:
                self._poll.stop()
            if retry:
                return
        elif same_proxy and pid == was.get("client_pid") and managed:
            return
        self._staged = None
        self._tuning_pending = False

    def update_sessions(self, sessions, error=""):
        if error != self._helper_error:
            self._helper_error = error
            self.changed.emit()
        if error:
            return
        was = self._state
        was_busy = self.busy
        self._state = dsmode.state(self.selector, sessions=sessions)
        running = self._state.get("running")
        self._update_client(was)

        if self._proc is not None and self._proc.poll() is not None:
            # It exited. Whether that is worth saying depends on what is running
            # now: with `host-spawn` in front, the handle is the wrapper's and
            # it can finish while the relay it started keeps going.
            code = self._proc.returncode
            self._proc = None
            self._starting = False
            if not running:
                self._report_exit(code)
        elif running:
            self._starting = False

        if running or was.get("running"):
            self._stats = self._state.pop("stats", {})
            if self.waitingForController:
                self._detail = "The USB device stays attached and sends neutral input."
            elif running and not self._state.get("logged", True):
                self._detail = "Relay output is in the terminal that started it."
            else:
                self._detail = ""
            self.statsChanged.emit()

        if bool(running) != bool(was.get("running")):
            self.sessionChanged.emit()
        if self._state != was or self.busy != was_busy:
            self.changed.emit()
            self.busyChanged.emit()

    def _report_exit(self, code):
        """Say what happened, and only shout when something went wrong.

        The relay exits 0 on SIGTERM, which is what pressing the switch off
        sends -- so treating every exit as a failure meant turning DualSense
        mode off produced a red banner quoting the relay's closing summary.
        Three cases, and only the last is an error:

          * asked to stop, or exited cleanly -- ordinary news, if news at all;
          * 126/127 -- pkexec's own codes for a dismissed dialog or a refused
            password, which is a decision rather than a fault, but is worth
            saying because nothing else on screen would explain the switch
            going back;
          * anything else -- the relay explained itself before exiting, and its
            own words beat any summary: "no free hs port", "Apex 5 gamepad not
            found", "not readable as uid 1000 -- install the udev rules".
        """
        asked = self._asked_to_stop
        self._asked_to_stop = False
        self._detail = ""
        self.statsChanged.emit()
        self.busyChanged.emit()

        if asked or code == 0:
            # Nothing at all when it was asked for: the switch moving back is
            # the feedback, and a notification for an action just taken is
            # noise. An unasked-for clean exit does need a word -- Ctrl-C in a
            # terminal, or someone else's pkill -- or the switch would appear to
            # move on its own.
            if not asked:
                self.note.emit("DualSense mode stopped")
            return
        if code in (126, 127):
            self.failed.emit("DualSense mode was not started — the "
                             "authentication was cancelled or refused")
            return
        said = dsmode.tail(count=4, log=self.logPath)
        self.failed.emit(f"DualSense mode stopped (status {code})"
                         + (":\n" + "\n".join(said) if said else
                            f". See {self.logPath}"))

    # -- shutdown ----------------------------------------------------------

    def wait(self, msecs=None):
        """For shutdown: dropping a running QThread is a qFatal.

        Only the stop thread can be running here, and it finishes on its own.
        """
        try:
            self.polling = False
            self._poll.stop()
        except RuntimeError:
            # Shutdown can arrive after the QML engine has already taken the
            # object graph down, leaving a Python wrapper around a deleted
            # QTimer. Nothing to stop in that case, and refusing to notice it
            # would turn a clean quit into a traceback.
            pass
        thread = self._stopper
        if thread is not None and (thread.wait() if msecs is None else thread.wait(msecs)):
            thread.deleteLater()
            self._stopper = None
