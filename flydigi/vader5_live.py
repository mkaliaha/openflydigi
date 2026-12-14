# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Record Linux gamepad input and test ordinary rumble on a selected GPA6 Vader.

Only identification and configuration reads go over the vendor interface.
The shared evdev paths verify the physical USB parent of the open descriptors.
"""
from . import gpa6, identity
from .drivers import feedback, native_live, vader5


def record(ctrl, *, expected_uid, expected_slot, stop, seconds=30, ready=None):
    """Record an unbound draft. Discard input if the pad or active slot changed."""
    if stop.is_set():
        return None
    with ctrl.claim(timeout=0):
        protocol, uid, _ = vader5.reader(ctrl)
        if uid != expected_uid:
            raise identity.WrongDevice("selected Vader UUID changed before recording")
        target = native_live.Target(uid, expected_slot)
        return native_live.capture(ctrl, protocol, target, stop=stop, seconds=seconds, ready=ready)


class _VibrationTest(feedback.VibrationTest):
    """Use the Vader identity and format checks, including factory XMUL 1.8."""

    def __init__(self, ctrl, *, expected_uid, expected_slot, stop):
        super().__init__(ctrl, expected_uid=expected_uid, stop=stop)
        self._target = native_live.Target(expected_uid, expected_slot)

    def _read_config(self):
        config = vader5.read_config(self.ctrl, expected_uid=self.expected_uid)
        self._target.check_slot(config.cfg_id)
        return config

    def _start_output(self, stack):
        # The device worker owns the HID claim. Keep checks and effect
        # refreshes on that thread so no effect can race a failed check.
        self._protocol = gpa6.Protocol(vader5.ReadOnly(self.ctrl))
        stack.callback(self.output.stop)

    def tick(self):
        self.ctrl.check_connected()
        self._target.verify(self._protocol)
        if not self._requested_stop.is_set():
            self._tick_output()
        return self._active


def test_vibration(ctrl, *, expected_uid, expected_slot, stop, seconds=10):
    """Use the settings on the pad, regardless of unapplied editor changes."""
    if stop.is_set():
        return
    with _VibrationTest(ctrl, expected_uid=expected_uid, expected_slot=expected_slot, stop=stop) as test:
        native_live.refresh_rumble(test.tick, stop, seconds)
