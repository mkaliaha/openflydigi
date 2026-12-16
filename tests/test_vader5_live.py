#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Vader GPA6 recorder and vibration test with synthetic Linux gamepad input."""
from contextlib import ExitStack
from functools import partial
import os
from pathlib import Path
import struct
import sys
import threading
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import evdev, evdev_rumble, gpa6, identity, macros
from flydigi.domain.devices import Driver
from flydigi.drivers import feedback, gpa6_live
from flydigi.drivers.vader5 import Gpa6Vader5
from flydigi.mock.apex6 import FakeApex6, FakeVader5


record = partial(gpa6_live.record, driver=Driver.VADER5)


def vibrate(ctrl, *, expected_uid, **options):
    feedback.test_vibration(Gpa6Vader5(ctrl, expected_uid), **options)


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeVader5()
        self.pad.fd = 17
        self.pad.change_profile(2)
        self.stop = threading.Event()
        self.target = dict(expected_uid=self.pad.uid, expected_slot=2, stop=self.stop)
        self.original = self.snapshot()

    def snapshot(self):
        return {ram: self.pad.ram(ram) for ram in (1, 4, 5, 6)}

    def tearDown(self):
        self.assertFalse(set(cmd for cmd, _ in self.pad.history) - {1, 4, 7, 0xa1, 0xa3})

    def test_requires_verified_vader_and_selected_slot_before_evdev(self):
        with patch.object(evdev, 'usb_device_of_hidraw') as root:
            for operation in (record, vibrate):
                for field, value in (("slot", 1), ("uid", "02" * 13 + "000000"),
                                     ("main_firmware", 0x7229), ("versions", (25, 110, 10))):
                    with self.subTest(operation=operation, field=field), patch.object(self.pad, field, value), \
                         self.assertRaises((gpa6.ProtocolError, identity.WrongDevice)):
                        operation(self.pad, **self.target)
                with self.assertRaises(identity.WrongDevice):
                    operation(FakeApex6(), **self.target)
            root.assert_not_called()

    def test_queued_stop_does_not_open_input_or_query_controller(self):
        self.stop.set()
        for operation in (record, vibrate):
            self.assertIsNone(operation(self.pad, **self.target))
        self.assertFalse(self.pad.history)

    def test_record_capture_keeps_selected_pad_and_finishes_held_keys(self):
        with patch.object(evdev, "usb_device_of_hidraw", return_value="/usb/b"), \
             patch.object(evdev, "find_device", return_value=("/event2", "gamepad")) as find, \
             patch.object(evdev, "input_belongs_to", return_value=True) as belongs, \
             patch.object(evdev, "Reader") as opened, \
             patch.object(macros.select, "select", return_value=([18], [], [])):
            reader = opened.return_value.__enter__.return_value
            reader.fileno.return_value = 18
            reader.axes = {evdev.ABS_HAT0Y: -1}
            reader.frame_time_us = 1000000
            reader.axis.side_effect = lambda code: float(code == evdev.ABS_RZ)
            reader.pressed.side_effect = lambda code: code == evdev.BTN_X
            ready = Mock()
            def read(on_frame):
                ready.assert_called_once_with()
                on_frame(reader)
                self.stop.set()
                return True
            reader.read.side_effect = read
            steps = record(self.pad, **self.target, ready=ready)
            ready.assert_called_once_with()
            find.assert_called_once_with(usb_root="/usb/b", axes=True, require_gamepad=True)
            self.assertEqual(belongs.call_args_list, [call(17, self.pad.path, "/usb/b"), call(18, "/event2", "/usb/b")])
            opened.return_value.__exit__.assert_called_once()
        expected = [(key, event) for event in (1, 0) for key in ("x", "up", "rt")]
        self.assertEqual([(s["key"], s["event"]) for s in steps], expected)
        self.assertEqual(self.snapshot(), self.original)

    def test_stop_while_opening_gamepad_never_announces_recording(self):
        ready = Mock()
        with patch.object(evdev, "usb_device_of_hidraw", return_value="/usb/b"), \
             patch.object(evdev, "find_device", return_value=("/event2", "gamepad")), \
             patch.object(evdev, "input_belongs_to", return_value=True), \
             patch.object(evdev, "Reader") as opened:
            opened.return_value.__enter__.side_effect = lambda: self.stop.set() or Mock()
            self.assertIsNone(record(self.pad, **self.target, ready=ready))
            ready.assert_not_called()
            opened.return_value.__exit__.assert_called_once()

    def test_record_whole_tap_in_one_input_batch(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        for sec, usec, down in ((1, 990000, 1), (2, 9000, 0)):
            os.write(write_fd, struct.pack(evdev._EVENT_FMT, sec, usec, evdev.EV_KEY, evdev.BTN_X, down))
            os.write(write_fd, struct.pack(evdev._EVENT_FMT, sec, usec, evdev.EV_SYN, evdev.SYN_REPORT, 0))
        with patch.object(evdev, "usb_device_of_hidraw", return_value="/usb/b"), \
             patch.object(evdev, "find_device", return_value=(f"/proc/self/fd/{read_fd}", "gamepad")), \
             patch.object(evdev, "input_belongs_to", return_value=True):
            steps = record(self.pad, seconds=.05, **self.target)
        self.assertEqual(steps, [dict(key="x", event=1, delay=0), dict(key="x", event=0, delay=19)])

    def test_record_limit_can_fall_inside_a_chord_in_one_input_batch(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        # 15 taps and three simultaneous presses fit one 64-event evdev read.
        for i in range(31):
            sec, usec = divmod(i * 125000, 1000000)
            keys = (evdev.BTN_X,) if i < 30 else (evdev.BTN_SOUTH, evdev.BTN_EAST, evdev.BTN_X)
            for key in keys:
                os.write(write_fd, struct.pack(evdev._EVENT_FMT, sec, usec, evdev.EV_KEY, key, 1 - i % 2))
            os.write(write_fd, struct.pack(evdev._EVENT_FMT, sec, usec, evdev.EV_SYN, evdev.SYN_REPORT, 0))
        with patch.object(evdev, "usb_device_of_hidraw", return_value="/usb/b"), \
             patch.object(evdev, "find_device", return_value=(f"/proc/self/fd/{read_fd}", "gamepad")), \
             patch.object(evdev, "input_belongs_to", return_value=True):
            steps = record(self.pad, seconds=.1, **self.target)
        self.assertEqual(len(steps), 32)
        self.assertEqual(steps[-2:], [dict(key="a", event=1, delay=125), dict(key="b", event=1, delay=0)])
        self.assertEqual(self.snapshot(), self.original)

    def test_record_drops_capture_after_slot_or_controller_change(self):
        for field, value in (("slot", 0), ("uid", "02" * 13 + "000000")):
            def capture(ctrl, seconds, should_stop, ready, step_limit):
                setattr(ctrl, field, value)
                return [dict(key="a", event=1, delay=0)]
            with self.subTest(field=field), patch.object(self.pad, field, getattr(self.pad, field)), \
                 patch.object(macros, "record_from_pad", side_effect=capture), \
                 self.assertRaises((gpa6.ProtocolError, identity.WrongDevice)):
                record(self.pad, **self.target)

    def test_record_rejects_transient_slot_and_identity_changes_mid_capture(self):
        for field, value, error in (("slot", 1, gpa6.ReloadRequired),
                                    ("uid", "02" * 13 + "000000", identity.WrongDevice)):
            def capture(ctrl, seconds, should_stop, ready, step_limit):
                self.assertFalse(should_stop())
                with patch.object(ctrl, field, value):
                    clock.monotonic.return_value += .1
                    should_stop()
                return [dict(key="a", event=1, delay=0)]
            with self.subTest(field=field), patch.object(macros, "time") as clock, \
                    patch.object(macros, "record_from_pad", capture), self.assertRaises(error):
                clock.monotonic.return_value = 10
                record(self.pad, **self.target)
            self.assertEqual(self.pad.slot, 2)
            self.assertEqual(self.pad.uid, self.target["expected_uid"])

    def test_record_limits_vendor_reads_and_honors_stop_between_checks(self):
        def capture(ctrl, seconds, should_stop, ready, step_limit):
            self.assertFalse(should_stop())
            before = list(ctrl.history)
            for _ in range(100):
                self.assertFalse(should_stop())
            self.stop.set()
            self.assertTrue(should_stop())
            self.assertEqual(list(ctrl.history), before)
            return []
        with patch.object(macros, "time") as clock, patch.object(macros, "record_from_pad", capture):
            clock.monotonic.return_value = 10
            self.assertEqual(record(self.pad, **self.target), [])

    def prepare_rumble(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.reader = Mock(abs={evdev.ABS_Z: 1, evdev.ABS_RZ: 1})
        self.reader.fileno.return_value = 18
        self.reader.axis.side_effect = lambda code: .3 if code == evdev.ABS_Z else 0
        self.output = Mock(fd=19)
        stack.enter_context(patch.object(evdev, "usb_device_of_hidraw", return_value="/usb/b"))
        self.find = stack.enter_context(patch.object(evdev, "find_device", return_value=("/event2", "gamepad")))
        stack.enter_context(patch.object(evdev, "Reader", return_value=self.reader))
        stack.enter_context(patch.object(evdev_rumble, "RumbleOutput", return_value=self.output))
        self.belongs = stack.enter_context(patch.object(evdev, "input_belongs_to", return_value=True))
        stack.enter_context(patch.object(feedback.select, "select", return_value=([], [], [])))

    def test_rumble_matches_both_open_gamepad_fds_and_stops_without_hid_writes(self):
        self.prepare_rumble()
        self.output.play.side_effect = lambda *_: self.stop.set()
        vibrate(self.pad, seconds=1, **self.target)
        self.find.assert_called_once_with(axes=True, usb_root="/usb/b", require_gamepad=True)
        self.assertEqual(self.belongs.call_args_list, [call(17, self.pad.path, "/usb/b"),
                         call(18, "/event2", "/usb/b"), call(19, "/event2", "/usb/b")])
        self.output.require_gamepad_rumble.assert_called_once()
        self.output.play.assert_called_once_with(65535, 65535, 150)
        self.output.stop.assert_called_once()
        self.output.close.assert_called_once()
        self.reader.close.assert_called_once()
        self.assertEqual(self.snapshot(), self.original)

    def test_rumble_refuses_replaced_output_and_cleans_up(self):
        self.prepare_rumble()
        self.belongs.side_effect = [True, True, False]
        with self.assertRaisesRegex(gpa6.ProtocolError, "changed"):
            vibrate(self.pad, **self.target)
        self.output.play.assert_not_called()
        self.output.close.assert_called_once()
        self.reader.close.assert_called_once()

    def test_held_rumble_stops_on_disconnect_before_refresh(self):
        self.prepare_rumble()
        self.output.play.side_effect = lambda *_: setattr(self.pad, "present", False)
        with self.assertRaisesRegex(OSError, "disconnected"):
            vibrate(self.pad, seconds=1, **self.target)
        self.output.play.assert_called_once_with(65535, 65535, 150)
        self.output.stop.assert_called_once()

    def test_held_rumble_is_passive_until_next_press_checks_slot_and_uid(self):
        self.prepare_rumble()
        for field, value, error in (("slot", 1, gpa6.ReloadRequired),
                                    ("uid", "02" * 13 + "000000", identity.WrongDevice)):
            with self.subTest(field=field), patch.object(self.pad, field, getattr(self.pad, field)):
                self.output.reset_mock()
                held = True
                self.reader.axis.side_effect = lambda code: .3 if held else 0
                pad = Gpa6Vader5(self.pad, self.pad.uid)
                with feedback.ProfileVibrationTest(pad, expected_slot=2, stop=self.stop) as test:
                    self.assertTrue(test.tick())
                    self.pad.history.clear()
                    setattr(self.pad, field, value)
                    self.assertTrue(test.tick())
                    held = False
                    self.assertFalse(test.tick())
                    self.output.stop.assert_called_once()
                    self.assertFalse(self.pad.history)
                    held = True
                    with self.assertRaisesRegex(error, "Reload"):
                        test.tick()
                self.assertEqual(self.output.play.call_count, 2)

    def test_rumble_rechecks_target_before_first_effect(self):
        self.prepare_rumble()
        self.output.require_gamepad_rumble.side_effect = lambda: self.pad.change_profile(1)
        with self.assertRaises(gpa6.ReloadRequired):
            vibrate(self.pad, seconds=1, **self.target)
        self.output.play.assert_not_called()
        self.output.close.assert_called_once()

    def test_rumble_rejects_non_ff_node_before_start(self):
        self.prepare_rumble()
        self.output.require_gamepad_rumble.side_effect = OSError("no FF_RUMBLE")
        with self.assertRaisesRegex(OSError, "FF_RUMBLE"):
            vibrate(self.pad, **self.target)
        self.output.play.assert_not_called()
        self.output.close.assert_called_once()
        self.reader.close.assert_called_once()

    def test_stop_during_startup_cannot_play_an_effect(self):
        self.prepare_rumble()
        self.output.require_gamepad_rumble.side_effect = self.stop.set
        vibrate(self.pad, **self.target)
        self.output.play.assert_not_called()
        self.output.close.assert_called_once()
        self.reader.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
