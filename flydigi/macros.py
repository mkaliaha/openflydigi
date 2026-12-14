# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Recording a macro by playing it on the pad.

The legacy macro codec owns the profile and macro store layouts. This
recorder watches the pad and turns button presses into macro steps.

Input comes from the xpad evdev node, the same source every relay here uses.
That is the whole button set a step may contain: a step's key has to be one a
host can receive, and M1-M4 and C/Z have no XInput id, so a paddle is a key a
macro can be *bound* to and never a key it can *press*. Space Station records
off the vendor stream instead, which can see the paddles -- and then has the
same reason not to offer them as steps.

**Third-party control has to be off.** Whatever takes the pad over switches
`controller_data` off, and the evdev node is built from that report: the node
stays present and stops producing events. A recording made in that state is
silently empty, which is why the app blocks the page rather than the button.

Triggers are recorded as buttons. LT and RT arrive as absolute axes, so they
cross a threshold rather than being pressed, and a macro step has no room for
how far -- `MacroActionEvent` is press, release or hold.
"""
import select
import time

from . import evdev
from .codecs.gpa6 import macros as gpa6_macros
from .domain import controls

# evdev code -> ControllerKey name, for everything a step may carry.
BUTTONS = {
    evdev.BTN_SOUTH: "a",
    evdev.BTN_EAST: "b",
    evdev.BTN_X: "x",
    evdev.BTN_Y: "y",
    evdev.BTN_TL: "lb",
    evdev.BTN_TR: "rb",
    evdev.BTN_SELECT: "select",
    evdev.BTN_START: "start",
    evdev.BTN_MODE: "home",
    evdev.BTN_THUMBL: "thl",
    evdev.BTN_THUMBR: "thr",
}

# The d-pad is one two-axis hat, so each axis carries two keys and the sign
# picks which.
HATS = {
    evdev.ABS_HAT0X: ("left", "right"),
    evdev.ABS_HAT0Y: ("up", "down"),
}

TRIGGERS = {evdev.ABS_Z: "lt", evdev.ABS_RZ: "rt"}

# Half travel. A trigger rests at 0 and a light touch is not a press; this is
# the same line Steam Input draws by default, and nothing about it is subtle
# enough to be worth a setting.
TRIGGER_THRESHOLD = 0.5


class Recorder:
    """Turns what is played on the pad into macro steps.

    Owns nothing it did not open: pass a `Reader` and it stays yours. `poll`
    blocks for at most `timeout` seconds so a caller can stop between calls
    rather than being stuck in a read -- which is what makes a Stop button in
    the app work at all.

    `clock` is injectable so a test can record a whole sequence without
    sleeping through it.
    """

    def __init__(self, reader, clock=time.monotonic, *, step_limit=None):
        self.reader = reader
        self.clock = clock
        self._step_limit = step_limit
        self.steps = []
        self._down = {}          # key name -> True while held
        self._last = None        # when the previous step happened
        self._last_frame_us = None

    @property
    def full(self):
        return self._step_limit is not None and len(self.steps) >= self._step_limit

    def _emit(self, key, event, when, frame_us):
        # A read may contain both edges of a tap. Use kernel timestamps
        # between input frames and elapsed host time for synthetic releases,
        # resyncs and backwards clock changes. Never mix the two clocks.
        if self._last is None:
            delay = 0
        elif frame_us is not None and self._last_frame_us is not None and frame_us >= self._last_frame_us:
            delay = round((frame_us - self._last_frame_us) / 1000)
        else:
            delay = round((when - self._last) * 1000)
        self.steps.append({"delay": max(0, delay), "key": key, "event": event})
        self._last = when
        self._last_frame_us = frame_us

    def _change(self, key, down, when, frame_us=None):
        # A read may contain several frames, and even one frame can fill
        # the last slot mid-chord. Keep the same prefix as Space Station.
        if self.full or bool(self._down.get(key)) == bool(down):
            return
        self._down[key] = bool(down)
        self._emit(key, controls.MACRO_PRESS if down else controls.MACRO_RELEASE,
                   when, frame_us)

    def poll(self, timeout=0.1):
        """Read what the pad has sent. True if any step was added."""
        ready, _, _ = select.select([self.reader.fileno()], [], [], timeout)
        if not ready:
            return False
        before = len(self.steps)
        self.reader.read(on_frame=self._frame)
        return len(self.steps) > before

    def _frame(self, reader):
        when = self.clock()
        frame_us = reader.frame_time_us
        for code, key in BUTTONS.items():
            self._change(key, reader.pressed(code), when, frame_us)
        for code, (low, high) in HATS.items():
            value = reader.axes.get(code, 0)
            self._change(low, value < 0, when, frame_us)
            self._change(high, value > 0, when, frame_us)
        for code, key in TRIGGERS.items():
            self._change(key, reader.axis(code) >= TRIGGER_THRESHOLD, when, frame_us)

    def finish(self):
        """Release held keys in the remaining space without replacing captured events."""
        when = self.clock()
        for key, down in list(self._down.items()):
            if down:
                self._change(key, False, when)
        return self.steps


def record(seconds, reader, clock=time.monotonic, should_stop=None, *, step_limit=None):
    """Capture a timed sequence from an already opened input reader."""
    recorder = Recorder(reader, clock=clock, step_limit=step_limit)
    deadline = clock() + seconds
    while not recorder.full and clock() < deadline and not (should_stop and should_stop()):
        recorder.poll(timeout=0.05)
    return recorder.finish()


def record_checked(ctrl, seconds, *, verify, stopped, ready=None):
    """Keep evdev input bound to the reviewed pad and profile under the HID claim."""
    verify()
    if stopped():
        return None
    # evdev wakes at least every 50 ms, or much faster under input. Verify
    # after pairing, then bound HID traffic independently of the input rate.
    next_check = 0.0

    def should_stop() -> bool:
        nonlocal next_check
        if stopped():
            return True
        if time.monotonic() >= next_check:
            verify()
            next_check = time.monotonic() + .05
        return stopped()

    steps = record_from_pad(ctrl, seconds, should_stop=should_stop, ready=ready)
    if steps is not None:
        verify()
    return steps


def record_from_pad(ctrl, seconds, should_stop=None, *, ready=None):
    """Pair the selected open controller with its physical gamepad input."""
    root = evdev.usb_device_of_hidraw(ctrl.path)
    if not root:
        raise OSError("Cannot locate the selected controller's USB device.")
    path, _ = evdev.find_device(usb_root=root, axes=True, require_gamepad=True)
    if not path:
        raise OSError("No gamepad input for the selected controller. Check its connection and input mode.")
    with evdev.Reader(path) as reader:
        # Either pathname could have been reused between discovery and open.
        if not (evdev.input_belongs_to(ctrl.fd, ctrl.path, root)
                and evdev.input_belongs_to(reader.fileno(), path, root)):
            raise OSError("The selected controller changed while opening its gamepad input.")
        if ready is not None:
            if should_stop and should_stop():
                return None
            ready()
        limit = gpa6_macros.LIMITS.steps if getattr(ctrl, "dialect", None) == "gpa6" else None
        return record(seconds, reader, should_stop=should_stop, step_limit=limit)


def describe(steps):
    """One line per step, for a CLI or a tooltip."""
    lines = []
    for step in steps:
        event = controls.MACRO_EVENTS.get(step["event"], step["event"])
        lines.append(f"+{step['delay']:>5} ms  {event:<8} {step['key']}")
    return lines


def total_ms(steps):
    """How long a macro takes to play once."""
    return sum(max(0, step.get("delay", 0)) for step in steps)
