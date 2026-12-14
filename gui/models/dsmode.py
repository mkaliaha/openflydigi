# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""DualSense mode as state a view can bind to.

Each model belongs to one physical pad: the virtual pad presents
a DualSense and any DS5-aware game gets it, including games Flydigi has never
heard of. `flydigi.dsmode` owns everything factual here -- the command line, the
module, what counts as running -- so this page and the CLI cannot disagree.

**The relay is not this window's child in any meaningful sense.** It is a device
the system now has, so closing the settings window does not take it away from a
running game, and the app can be started again to find DS mode already on. That
is why the state is read back from the pad’s session record on a timer rather than
remembered, and why nothing here holds a thread that lives as long as the relay:
its output goes to a file, which needs no reader alive to keep it from filling.

Starting is a `fork`+`exec` and returns at once -- the polkit dialog blocks the
*relay*, not us -- so only stopping needs a thread, because it waits for the
relay to put the pad's motors and triggers back.
"""
from PySide6.QtCore import Property, QObject, QSettings, QThread, QTimer, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi import dsmode, host_client
from flydigi.ds5_session import Capability, RelayControls

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

# How often the session record and the relay's log are re-read while the page is
# open. The relay can go on its own -- the pad sleeps and leaves the bus, the
# authentication is refused -- and a switch still showing "on" afterwards is
# worse than one that takes two seconds to notice.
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
        self._fusion_key = f"dualsense/{selector}/fusionTriggers"
        self._fusion = self._settings.value(self._fusion_key, False, type=bool) if self.supportsFusion else False
        self._controls = RelayControls()
        self._state = dsmode.state(self.selector, sessions={})
        self._helper_error = ""
        self._proc = None
        self._stopper = None
        self._motors = self._state.get("motors", True)
        self._stats = {}
        self._detail = ""
        self._starting = False
        self._asked_to_stop = False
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
        the relay loads it as root at the moment DS mode is switched on. No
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
        """Starting or stopping. Covers the polkit dialog, which is not quick."""
        return self._starting or self._stopper is not None

    @Property(bool, notify=changed)
    def motors(self):
        """Whether haptic audio should drive this pad’s motors."""
        return self._motors

    @motors.setter
    def motors(self, value):
        value = bool(value)
        if self._motors != value:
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
        return self._state.get("fusion_triggers", False) if self.running else self._fusion

    @fusionTriggers.setter
    def fusionTriggers(self, value):
        if self.supportsFusion and self.selector and not self.running and not self.busy and self._fusion != bool(value):
            self._fusion = bool(value)
            self._settings.setValue(self._fusion_key, self._fusion)
            self._settings.sync()
            self.changed.emit()

    @Property(bool, notify=changed)
    def physicalHidden(self):
        return self._state.get("masked", False)

    @Property(str, notify=statsChanged)
    def detail(self):
        """The relay's own last word, shown rather than paraphrased."""
        return self._detail

    @Property(int, notify=statsChanged)
    def outputReports(self):
        """HID output reports received from the host."""
        return self._stats.get("out", 0)

    @Property(int, notify=statsChanged)
    def hapticUrbs(self):
        """USB audio transfers received, including silence."""
        return self._stats.get("iso_urbs", 0)

    @Property(int, notify=statsChanged)
    def inputReports(self):
        """Reports served to the host -- proof the virtual pad is alive."""
        return self._stats.get("reports", 0)

    @Property(bool, notify=statsChanged)
    def padConnected(self):
        """Whether the Apex 5 itself is on the bus. Not whether DS mode is on.

        The two used to be the same thing and are not any more: the pad leaves
        the bus whenever it sleeps, and the relay now stays up without it. So
        the page can say "asleep" where it would once have said nothing,
        because the whole thing had died.

        True when the key is missing, which is how a relay from before this
        existed reads -- there is no way to tell from its output that the pad
        went away, and claiming it did would be worse than assuming it did not.
        """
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
            # Turning the poll on takes its own first reading, so asking for
            # one here as well would walk /proc twice for one refresh.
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
        self._stats = {}
        self._asked_to_stop = False
        self._detail = "Waiting for permission to attach a USB device…"
        self._starting = True
        self.statsChanged.emit()
        try:
            self._proc = dsmode.start(device=self.selector, route=self._route,
                                      motors=self._motors, haptics=False, hide_physical=self._hide,
                                      fusion_triggers=self._fusion)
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
        """Poll the selected session and its log while the page is visible."""
        return self._poll.isActive()

    @polling.setter
    def polling(self, value):
        if bool(value) == self.polling:
            return
        if value:
            # Whoever turned this on is about to show the answer, and the last
            # one may be two seconds old -- or, on the first page visit of a
            # session, as old as the app.
            self._repoll()
            self._poll.start()
        else:
            self._poll.stop()
        self.pollingChanged.emit()

    def _repoll(self):
        self.refreshRequested.emit()

    def update_sessions(self, sessions, error=""):
        if error != self._helper_error:
            self._helper_error = error
            self.changed.emit()
        if error:
            return
        was = self._state
        self._state = dsmode.state(self.selector, sessions=sessions)
        running = self._state.get("running")
        if running:
            self._motors = self._state.get("motors", self._motors)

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

        if running and self._state.get("logged", True):
            self._stats = dsmode.latest_status(log=self.logPath)
            lines = dsmode.tail(count=1, log=self.logPath)
            if lines and not dsmode.parse_status(lines[0]):
                self._detail = lines[0]
            self.statsChanged.emit()
        elif running:
            self._stats = {}
            self._detail = "Relay output is in the terminal that started it."
            self.statsChanged.emit()
        elif was.get("running"):
            self._stats = {}
            self._detail = ""
            self.statsChanged.emit()

        if bool(running) != bool(was.get("running")):
            self.sessionChanged.emit()
        if self._state != was:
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
        said = [line for line in dsmode.tail(count=4, log=self.logPath)
                if not dsmode.parse_status(line)]
        self.failed.emit(f"DualSense mode stopped (status {code})"
                         + (":\n" + "\n".join(said) if said else
                            f". See {self.logPath}"))

    # -- shutdown ----------------------------------------------------------

    def wait(self, msecs=None):
        """For shutdown: dropping a running QThread is a qFatal.

        Only the stop thread can be running here, and it finishes on its own.
        The relay is deliberately left alone -- see the module docstring.
        """
        try:
            # Through the property, so anything bound to `polling` is told. The
            # timer is the state, but for QML the notification *is* the state:
            # without this a binding goes on reporting a poll that has stopped.
            self.polling = False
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
