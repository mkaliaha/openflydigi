#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Input queue overruns must not retain missed trigger/button releases."""
import errno
from io import StringIO
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydigi import evdev, macros, relay


def event(kind, code, value=0):
    return struct.pack(evdev._EVENT_FMT, 0, 0, kind, code, value)


class RecorderInputTests(unittest.TestCase):
    def test_selects_gamepad_of_second_controller_skipping_sibling_sensor(self):
        events = [f"/dev/input/event{i}" for i in range(3)]
        roots = {"event0": "usb-a", "event1": "usb-b", "event2": "usb-b"}
        ctrl = SimpleNamespace(path="/dev/hidraw7", fd=17)
        word, bit = divmod(evdev.BTN_SOUTH, struct.calcsize("L") * 8)
        gamepad_keys = " ".join([format(1 << bit, "x")] + ["0"] * word)

        def attribute(path):
            if path.endswith("/name"):
                return StringIO("Flydigi")
            if path.endswith("/abs"):
                return StringIO("3")
            if path.endswith("/key"):
                return StringIO("0" if "event1/" in path else gamepad_keys)
            raise FileNotFoundError(path)

        with patch.object(evdev, "usb_device_of_hidraw", return_value="usb-b") as hid_root, \
             patch.object(evdev.glob, "glob", return_value=events), \
             patch.object(evdev, "usb_device", side_effect=lambda path: roots[Path(path).parent.name]), \
             patch.object(evdev, "open", create=True, side_effect=attribute), \
             patch.object(evdev, "Reader") as open_reader, \
             patch.object(evdev, "input_belongs_to", return_value=True) as belongs:
            macros.record_from_pad(ctrl, 0)
            hid_root.assert_called_once_with(ctrl.path)
            open_reader.assert_called_once_with(events[2])
            reader = open_reader.return_value.__enter__.return_value
            self.assertEqual([c.args for c in belongs.call_args_list],
                             [(17, ctrl.path, "usb-b"), (reader.fileno(), events[2], "usb-b")])
            belongs.side_effect = [True, False]
            with self.assertRaisesRegex(OSError, "changed"):
                macros.record_from_pad(ctrl, 0)
            self.assertEqual(open_reader.return_value.__exit__.call_count, 2)

    def test_missing_usb_parent_never_starts_an_unscoped_search(self):
        ctrl = SimpleNamespace(path="/dev/hidraw7", fd=17)
        with patch.object(evdev, "usb_device_of_hidraw", return_value=None), \
             patch.object(evdev, "find_device") as find:
            with self.assertRaisesRegex(OSError, "selected controller"):
                macros.record_from_pad(ctrl, 0)
            find.assert_not_called()


class ReaderTests(unittest.TestCase):
    def reader(self):
        reader = evdev.Reader.__new__(evdev.Reader)
        reader.fd = 12
        reader.abs = {code: evdev.AbsInfo(struct.pack('6i', 255, 0, 255, 0, 0, 0))
                      for code in (evdev.ABS_Z, evdev.ABS_RZ)}
        reader.axes = {evdev.ABS_Z: 255, evdev.ABS_RZ: 255}
        reader.keys = {evdev.BTN_SOUTH: 1}
        reader._dropped = False
        return reader

    def snapshot(self, fd, request, buf, mutate):
        self.assertEqual(fd, 12)
        if len(buf) == 24:
            buf[:] = struct.pack('6i', 0, 0, 255, 0, 0, 0)
        else:
            self.assertEqual(request & 255, 0x18)
            buf[evdev.BTN_EAST // 8] |= 1 << (evdev.BTN_EAST % 8)

    def test_frame_callback_preserves_tap_in_one_read(self):
        reader = self.reader()
        report = event(evdev.EV_SYN, evdev.SYN_REPORT)
        data = b"".join(event(evdev.EV_KEY, evdev.BTN_EAST, down) + report for down in (1, 0))
        states = []
        with patch.object(evdev.os, "read", return_value=data):
            self.assertTrue(reader.read(on_frame=lambda pad: states.append(pad.pressed(evdev.BTN_EAST))))
        self.assertEqual(states, [True, False])

    def test_pad_link_forwards_release_and_pull_in_one_read(self):
        link = relay.PadLink(want_ctrl=False, want_motion=False)
        link.reader = self.reader()
        sync = event(evdev.EV_SYN, evdev.SYN_REPORT)
        data = b"".join(event(evdev.EV_ABS, evdev.ABS_RZ, v) + sync for v in (51, 230))
        positions = []
        with patch.object(evdev.os, "read", return_value=data):
            self.assertTrue(link.read_input(on_frame=lambda r: positions.append(r.axes[evdev.ABS_RZ])))
        self.assertEqual(positions, [51, 230])

    def test_ordinary_frames_do_not_query_or_discard_input(self):
        reader = self.reader()
        data = event(evdev.EV_ABS, evdev.ABS_Z, 0) + event(evdev.EV_SYN, evdev.SYN_REPORT)
        with patch.object(evdev.os, 'read', return_value=data), \
             patch.object(evdev.fcntl, 'ioctl') as ioctl:
            self.assertTrue(reader.read())
            self.assertEqual(reader.axis(evdev.ABS_Z), 0)
            self.assertEqual(reader.axis(evdev.ABS_RZ), 1)
            ioctl.assert_not_called()

    def test_overrun_recovers_both_releases_and_buttons_from_kernel(self):
        reader = self.reader()
        reader.frame_time_us = 1000000
        stale = event(evdev.EV_ABS, evdev.ABS_Z, 255)
        data = (event(evdev.EV_SYN, evdev.SYN_DROPPED) + stale +
                event(evdev.EV_SYN, evdev.SYN_REPORT) + stale)
        with patch.object(evdev.os, 'read', side_effect=[data, stale]) as read, \
             patch.object(evdev.select, 'select', side_effect=[([reader], [], []), ([], [], [])]), \
             patch.object(evdev.fcntl, 'ioctl', side_effect=self.snapshot):
            self.assertTrue(reader.read())
            self.assertEqual(read.call_count, 2)
        self.assertEqual([reader.axis(c) for c in (evdev.ABS_Z, evdev.ABS_RZ)], [0, 0])
        self.assertFalse(reader.pressed(evdev.BTN_SOUTH))
        self.assertTrue(reader.pressed(evdev.BTN_EAST))
        self.assertFalse(reader._dropped)
        self.assertIsNone(reader.frame_time_us)

    def test_overrun_ignores_events_until_report_in_later_read(self):
        reader = self.reader()
        data = [event(evdev.EV_SYN, evdev.SYN_DROPPED),
                event(evdev.EV_ABS, evdev.ABS_Z, 50),
                event(evdev.EV_SYN, evdev.SYN_REPORT)]
        with patch.object(evdev.os, 'read', side_effect=data), \
             patch.object(evdev.select, 'select', return_value=([], [], [])), \
             patch.object(evdev.fcntl, 'ioctl', side_effect=self.snapshot) as ioctl:
            self.assertFalse(reader.read())
            self.assertFalse(reader.read())
            self.assertEqual(reader.axes[evdev.ABS_Z], 255)
            ioctl.assert_not_called()
            self.assertTrue(reader.read())
        self.assertEqual(reader.axes[evdev.ABS_Z], 0)

    def test_resync_error_is_reported_instead_of_using_stale_axes(self):
        reader = self.reader()
        data = event(evdev.EV_SYN, evdev.SYN_DROPPED) + event(evdev.EV_SYN, evdev.SYN_REPORT)
        with patch.object(evdev.os, 'read', return_value=data), \
             patch.object(evdev.select, 'select', return_value=([], [], [])), \
             patch.object(evdev.fcntl, 'ioctl', side_effect=OSError(errno.ENODEV, 'gone')):
            with self.assertRaises(OSError):
                reader.read()

    def test_eof_is_reported_instead_of_retaining_held_triggers(self):
        reader = self.reader()
        with patch.object(evdev.os, 'read', return_value=b''):
            with self.assertRaises(OSError) as caught:
                reader.read()
        self.assertEqual(caught.exception.errno, errno.ENODEV)


if __name__ == '__main__':
    unittest.main()
