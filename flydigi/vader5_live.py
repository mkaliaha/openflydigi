# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Record Linux gamepad input and test ordinary rumble on a selected GPA6 Vader.

Only identification and configuration reads go over the vendor interface.
The shared evdev paths verify the physical USB parent of the open descriptors.
"""
import time

from . import gpa6, gpa6_haptics, identity, macros, vader5, vader5_backup


def _check_slot(current, expected):
    if type(expected) is not int or current != expected:
        raise gpa6.ReloadRequired("Vader profile changed. Reload before continuing.")


def record(ctrl, *, expected_uid, expected_slot, stop, seconds=30):
    """Record an unbound draft. Discard input if the pad or active slot changed."""
    if stop.is_set():
        return None
    with ctrl.claim(timeout=0):
        protocol, uid, _ = vader5.reader(ctrl, identity.identify(ctrl))
        if uid != expected_uid:
            raise identity.WrongDevice("selected Vader UUID changed before recording")
        _check_slot(protocol.slot(), expected_slot)
        if stop.is_set():
            return None
        steps = macros.record_from_pad(ctrl, seconds, should_stop=stop.is_set)
        _check_slot(protocol.slot(), expected_slot)
        if protocol.uid() != uid:
            raise identity.WrongDevice("selected Vader UUID changed during recording")
        return steps


class _VibrationTest(gpa6_haptics.VibrationTest):
    """Use the Vader identity and format checks, including factory XMUL 1.8."""

    def __init__(self, ctrl, *, expected_uid, expected_slot, stop):
        super().__init__(ctrl, expected_uid=expected_uid, stop=stop)
        self._expected_slot = expected_slot

    def _read_config(self):
        config = vader5_backup.read_config(self.ctrl, expected_uid=self.expected_uid)
        _check_slot(config.cfg_id, self._expected_slot)
        return config

    def _start_output(self, stack):
        # The device worker owns the HID claim. Keep checks and effect
        # refreshes on that thread so no effect can race a failed check.
        self._protocol = gpa6.Protocol(vader5._ReadOnly(self.ctrl))
        stack.callback(self.output.stop)

    def tick(self):
        self.ctrl.check_connected()
        if self._protocol.uid() != self.expected_uid:
            raise identity.WrongDevice("Vader UUID changed during vibration test. Reload before continuing.")
        _check_slot(self._protocol.slot(), self._expected_slot)
        if not self._requested_stop.is_set():
            self._tick_output()
        return self._active


def test_vibration(ctrl, *, expected_uid, expected_slot, stop, seconds=10):
    """Use the settings on the pad, regardless of unapplied editor changes."""
    if stop.is_set():
        return
    with _VibrationTest(ctrl, expected_uid=expected_uid, expected_slot=expected_slot, stop=stop) as test:
        deadline = time.monotonic() + seconds
        while not stop.is_set() and time.monotonic() < deadline:
            start = time.monotonic()
            test.tick()
            stop.wait(max(0, .05 - (time.monotonic() - start)))
