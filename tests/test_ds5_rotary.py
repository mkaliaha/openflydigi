#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Base Apex 6 grip output, without creating a virtual pad or playing effects."""
from contextlib import ExitStack
import errno
import math
import os
from pathlib import Path
import stat
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import ds5_rotary, evdev, evdev_rumble, haptics


def tone(hz, offset=0, left=1, right=0):
    data = bytearray()
    for frame in range(offset, offset + 192):
        sample = int(math.sin(math.tau * hz * frame / 48000) * 11000)
        data.extend(struct.pack("<hhhh", 30000, -20000, left * sample, right * sample))
    return data


class RotaryTests(unittest.TestCase):
    def setUp(self):
        self.output = Mock()
        self.defaults = dict(gain=haptics.USB_GAIN, crossover=haptics.USB_CROSSOVER_HZ,
                             gate=haptics.GATE, curve=haptics.CURVE)
        self.grips = ds5_rotary.RotaryGrips(self.output, **self.defaults)

    def test_idle_changes_held_hid_stop_and_restart(self):
        for levels in ((0, 0), (0, 0), (255, 1), (255, 1), (2, 255),
                       (0, 0), (0, 0), (2, 255)):
            self.grips.write(None, levels, now=0)
        self.assertEqual(self.output.method_calls, [
            call.play(65535, 257, duration_ms=150), call.play(514, 65535, duration_ms=150),
            call.stop(), call.play(514, 65535, duration_ms=150)])

    def test_constant_rumble_renews_a_finite_hold_and_silence_never_rearms_it(self):
        for now in (0, .04, .08, .10):
            self.grips.write(None, (255, 0), now)
        self.grips.write(None, (0, 0), .11)
        self.grips.write(None, (0, 0), 1)
        self.assertEqual(self.output.method_calls, [
            call.play(65535, 0, duration_ms=150), call.play(65535, 0, duration_ms=150), call.stop()])

    def test_matches_apex5_usb_levels_on_consecutive_urbs(self):
        # Golden 8-bit outputs of the original Apex 5 USB relay chain. Each
        # row starts from silence and retains filter state across three URBs.
        vectors = [
            (50, 1, 0, [(93, 26), (144, 9), (73, 34)]),
            (50, 0, 1, [(93, 26), (144, 9), (73, 34)]),
            (1400, 1, 0, [(29, 98), (26, 100), (27, 100)]),
            (50, 1, 1, [(156, 51), (238, 27), (124, 63)]),
            (50, 1, -1, [(0, 0)] * 3),
            (50, 0, 0, [(0, 0)] * 3),  # jack and speaker still carry signal
        ]
        for hz, left, right, expected in vectors:
            with self.subTest(hz=hz, left=left, right=right):
                grips = ds5_rotary.RotaryGrips(Mock(), **self.defaults)
                for offset, levels in zip((0, 192, 384), expected):
                    grips.write(tone(hz, offset, left, right), (0, 0), now=0)
                    self.assertEqual(grips.playing, levels)

    def test_custom_tuning_and_incomplete_decimation_group_match_apex5(self):
        grips = ds5_rotary.RotaryGrips(self.output, gain=.8, crossover=620, gate=.025, curve=1.25)
        for offset, expected in zip((0, 192, 384), [(23, 4), (24, 4), (24, 4)]):
            # Seven extra full frames and one incomplete frame cannot form
            # another eight-frame average in this URB.
            data = tone(320, offset) + struct.pack("<hhhh", 0, 0, 30000, 30000) * 7 + b"x"
            grips.write(data, (0, 0), now=0)
            self.assertEqual(grips.playing, expected)

    def test_audio_is_held_between_urbs_and_mixed_with_hid_per_motor(self):
        self.grips.write(tone(50), (0, 0), now=0)
        self.grips.write(None, (0, 0), now=0)
        self.grips.write(None, (255, 0), now=0)
        self.grips.write(None, (0, 255), now=0)
        self.grips.write(None, (0, 0), now=0)
        self.assertEqual(self.output.method_calls, [
            call.play(93 * 257, 26 * 257, duration_ms=150),
            call.play(65535, 26 * 257, duration_ms=150),
            call.play(93 * 257, 65535, duration_ms=150),
            call.play(93 * 257, 26 * 257, duration_ms=150)])

    def test_reset_discards_both_held_levels_and_filter_tail(self):
        self.grips.write(tone(50), (0, 0), now=0)
        self.grips.reset_filter()
        self.grips.write(None, (0, 0), now=0)
        self.output.stop.assert_called_once_with()
        self.grips.write(tone(50), (0, 0), now=0)
        self.assertEqual(self.grips.playing, (93, 26))

    def test_failed_change_is_retried(self):
        self.output.play.side_effect = [OSError(errno.ENODEV, "unplugged"), None]
        with self.assertRaises(OSError):
            self.grips.write(None, (1, 2), now=0)
        self.grips.write(None, (1, 2), now=0)
        self.assertEqual(self.output.play.call_count, 2)


class RumbleOpenTests(unittest.TestCase):
    input_path = "/dev/input/event9"
    hidraw_path = "/dev/hidraw6"
    root = "/sys/devices/usb3/3-2"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.hid = stack.enter_context(patch.object(evdev, "usb_device_of_hidraw",
                                                    return_value=self.root))
        self.usb = stack.enter_context(patch.object(evdev, "usb_device", return_value=self.root))
        self.open = stack.enter_context(patch.object(os, "open", return_value=88))
        self.close = stack.enter_context(patch.object(os, "close"))
        self.write = stack.enter_context(patch.object(os, "write"))
        opened = SimpleNamespace(st_mode=stat.S_IFCHR, st_dev=1, st_ino=7,
                                 st_rdev=os.makedev(13, 73))
        self.fstat = stack.enter_context(patch.object(os, "fstat", return_value=opened))
        self.stat = stack.enter_context(patch.object(os, "stat", return_value=opened))
        self.codes = {0x21: [evdev.BTN_SOUTH],
                      0x23: [evdev.ABS_X, evdev.ABS_Y, evdev.ABS_Z, evdev.ABS_RZ],
                      0x35: [evdev_rumble.FF_RUMBLE]}
        self.slots = 8
        self.ioctl = stack.enter_context(patch.object(evdev_rumble.fcntl, "ioctl",
                                                      side_effect=self.read_ioctl))

    def read_ioctl(self, fd, request, buf, mutate):
        self.assertEqual(fd, 88)
        self.assertTrue(mutate)
        self.assertEqual(request >> 30, 2)  # query only
        self.assertEqual((request >> 16) & 0x3fff, buf.itemsize * len(buf))
        number = request & 255
        if number == 0x84:
            buf[0] = self.slots
        else:
            for code in self.codes[number]:
                word, bit = divmod(code, buf.itemsize * 8)
                buf[word] |= 1 << bit

    def open_rumble(self):
        return ds5_rotary.open_rumble(self.input_path, self.hidraw_path)

    def test_open_checks_fd_usb_parent_capabilities_and_output_slot(self):
        output = self.open_rumble()
        self.open.assert_called_once_with(self.input_path, os.O_RDWR | os.O_NONBLOCK)
        self.fstat.assert_called_once_with(88)
        self.usb.assert_called_once_with("/sys/dev/char/13:73/device")
        self.stat.assert_called_once_with(self.input_path)
        self.assertEqual(self.ioctl.call_count, 4)
        self.assertEqual(output.fd, 88)
        self.close.assert_not_called()
        output.close()
        self.close.assert_called_once_with(88)
        self.write.assert_not_called()

    def test_masked_handoff_erases_only_effects_owned_by_the_retained_handle(self):
        # A previous client died after upload. The kernel still has its effect
        # because the proxy retains the same open file description.
        owners = {1: 88, 2: 99}

        def ioctl(fd, request, arg, *args):
            if request & 255 != 0x81:
                return self.read_ioctl(fd, request, arg, *args)
            if arg not in owners:
                raise OSError(errno.EINVAL, "empty")
            if owners[arg] != fd:
                raise OSError(errno.EACCES, "different owner")
            del owners[arg]

        self.ioctl.side_effect = ioctl
        nodes = Mock()
        nodes.rumble_fd.return_value = 88
        output = ds5_rotary.open_rumble(self.input_path, self.hidraw_path, nodes=nodes)
        nodes.rumble_fd.assert_called_once_with(self.input_path)
        self.open.assert_not_called()
        self.assertEqual(owners, {2: 99})
        output.close()
        self.write.assert_not_called()

    def test_identity_or_topology_change_rejects_before_capabilities_or_output(self):
        for cause in ("replaced node", "sibling USB", "changed hidraw", "regular file"):
            with self.subTest(cause=cause):
                self.hid.side_effect = [self.root, "/new"] if cause == "changed hidraw" else None
                self.usb.return_value = "/sibling" if cause == "sibling USB" else self.root
                self.stat.return_value = SimpleNamespace(st_ino=10 if cause == "replaced node" else 7,
                                                         st_dev=1)
                self.fstat.return_value.st_mode = stat.S_IFREG if cause == "regular file" else stat.S_IFCHR
                with self.assertRaises(OSError) as caught:
                    self.open_rumble()
                self.assertEqual(caught.exception.errno, errno.ENODEV)
                self.close.assert_called_once_with(88)
                self.close.reset_mock()
        self.ioctl.assert_not_called()
        self.write.assert_not_called()

    def test_missing_root_or_path_never_opens_an_output(self):
        with self.assertRaises(OSError):
            ds5_rotary.open_rumble(None, self.hidraw_path)
        self.hid.return_value = None
        with self.assertRaises(OSError):
            self.open_rumble()
        self.open.assert_not_called()

    def test_missing_capabilities_close_without_rumbling(self):
        for number, expected in ((0x21, errno.ENODEV), (0x23, errno.ENODEV),
                                 (0x35, errno.EOPNOTSUPP), (0x84, errno.EOPNOTSUPP)):
            with self.subTest(number=number):
                self.slots = 0 if number == 0x84 else 8
                with patch.dict(self.codes, {number: []}), self.assertRaises(OSError) as caught:
                    self.open_rumble()
                self.assertEqual(caught.exception.errno, expected)
                self.close.assert_called_once_with(88)
                self.close.reset_mock()
        self.write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
