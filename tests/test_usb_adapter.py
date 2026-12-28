#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Hardware-free checks of the Orange Pi adapter. No libusb or ALSA needed."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiments.usb_adapter import gadget, passthrough as bridge, switch, worker
from flydigi import ds5_usbip, waveform


def receiver(apex5=False):
    # Build a synthetic topology. No physical HID report data or serials.
    device = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 512, 0, 0, 0, 64 if apex5 else 8,
                         0x37d7, 0x2501 if apex5 else 0x2502, 1, int(apex5), 2, 0 if apex5 else 3, 1)
    interfaces = ((129, 2), (130,), (131, 3)) if apex5 else ((129, 5), (130,), (131, 6), (132,))
    body = bytearray()
    for i, addresses in enumerate(interfaces):
        cls = [3, int(apex5 and i == 1), 0] if i else [255, 0x5d, 1]
        body.extend([9, 4, i, 0, len(addresses), *cls, 0])
        if i:
            body.extend([9, 33, 17, 1, 0, 1, 34, 20, 0])
        else:
            xusb = bytearray(16 if apex5 else 17)
            xusb[:2] = bytes([len(xusb), 33])
            xusb[6], xusb[-4] = addresses
            body.extend(xusb)
        for address in addresses:
            interval = {2: 4, 3: 4, 6: 2}.get(address, 1)
            body.extend([7, 5, address, 3, 64 if apex5 or i else 32, 0, interval])
    return device + struct.pack("<BBHBBBBB", 9, 2, len(body)+9, len(interfaces), 1, 0, 128, 250) + body


class PassThrough(unittest.TestCase):
    def test_apex5_preserves_three_interfaces_and_both_out_addresses(self):
        device, config, classes, endpoints = bridge.translate(receiver(apex5=True))
        self.assertEqual(bridge.product_id(device), 0x2501)
        self.assertEqual((len(config), config[4], classes[0][12]), (105, 3, 2))
        self.assertEqual({k: (v[2], v[6]) for k, v in endpoints.items()},
                         {129: (129, 4), 2: (2, 6), 130: (130, 4), 131: (131, 4), 3: (3, 6)})

    def test_two_ports_never_fall_back_to_each_other(self):
        settings = dict(user="tester", device="uid:" + "12"*16, port="8-1", motors=True,
                        second_device="uid:" + "14"*13, second_port="6-1")
        for mode in ("ds5", "pass"):
            argv = switch.command(mode, settings, second=True)
            self.assertNotIn("8-1", argv)
            self.assertIn("6-1", argv)
        argv = switch.command("dual", settings)
        self.assertEqual(argv[argv.index("--second-device")+1], settings["second_device"])
        self.assertEqual(argv[argv.index("--device")+1], settings["device"])
        for change in (dict(second_device=None), dict(second_port=None), dict(second_port="8-1"),
                       dict(second_device=settings["device"].upper())):
            with self.assertRaises(ValueError):
                switch.command("dual", dict(settings, **change))

    def test_sleep_reopens_the_original_port_in_each_single_device_mode(self):
        for mode in ("ds5", "pass"):
            with self.subTest(mode=mode):
                self.check_sleep(mode)

    def test_one_unplug_interrupts_the_bridge_only_once(self):
        adapter = bridge.Bridge(99, Mock(), {}, {})
        with patch.object(bridge.os, "kill") as wake, patch("builtins.print") as log:
            for address in (0x81, 0x82, 0x83, 0x84):
                adapter.stop_transfer(address, OSError("receiver removed"))
            wake.assert_called_once_with(bridge.os.getpid(), bridge.signal.SIGUSR1)
            log.assert_called_once()
            self.assertTrue(adapter.stopping.is_set())
        with self.assertRaises(SystemExit) as result:
            bridge.failed(bridge.signal.SIGUSR1, None)
        self.assertEqual(result.exception.code, 1)

    def test_fast_replug_stops_old_gadget_even_if_port_never_polled_empty(self):
        settings = dict(user="tester", device="uid:" + "12"*16, port="8-1", motors=False,
                        second_device="uid:" + "14"*13, second_port="6-1")
        for mode in ("ds5", "pass"):
            with self.subTest(mode=mode):
                stop, old, new = Mock(), Mock(), Mock()
                old.poll.return_value = None
                old.returncode = 0
                new.poll.return_value = 0
                stop.wait.return_value = False
                with patch.object(switch, "generation", side_effect=[("5",)]*2 + [("6",)]*4), \
                        patch.object(switch, "validate"), patch.object(switch, "descriptors"), \
                        patch.object(switch.subprocess, "Popen",
                                     side_effect=[nullcontext(old), nullcontext(new)]) as spawn:
                    stop.is_set.side_effect = lambda: spawn.call_count >= 2
                    switch.supervise(mode, settings, True, stop)
                old.terminate.assert_called_once_with()
                old.wait.assert_called_once()
                self.assertEqual(spawn.call_count, 2)
                for call in spawn.call_args_list:
                    self.assertEqual(call.args[0], switch.command(mode, settings, second=True))

    def check_sleep(self, mode):
        settings = dict(user="tester", device="uid:" + "12"*16, port="8-1", motors=False)
        stop, child = Mock(), Mock()
        child.poll.return_value = child.returncode = 0
        with patch.object(switch, "generation", side_effect=[("1",), ("1",), None, None, ("2",), ("2",)]), \
                patch.object(switch, "validate"), patch.object(switch, "descriptors"), \
                patch.object(switch.subprocess, "Popen", return_value=nullcontext(child)) as spawn:
            stop.is_set.side_effect = lambda: spawn.call_count >= 2
            switch.supervise(mode, settings, False, stop)
        self.assertEqual(spawn.call_count, 2)
        for call in spawn.call_args_list:
            self.assertEqual(call.args[0], switch.command(mode, settings))

    def test_remap_only_out_addresses_and_retime_interrupts(self):
        raw = receiver()
        device, config, classes, endpoints = bridge.translate(raw)
        self.assertEqual(device[7], 64)
        self.assertEqual(device[8:], raw[8:18])
        self.assertEqual(config[9+9+13], 1)
        self.assertEqual(classes[0][13], 1)
        self.assertEqual({k: (v[2], v[6]) for k, v in endpoints.items()},
                         {129: (129, 4), 5: (1, 4), 130: (130, 4), 131: (131, 4),
                          6: (3, 5), 132: (132, 4)})
        for desc in endpoints.values():
            self.assertIn(desc, config)

    def test_reject_other_devices_and_changed_interfaces(self):
        raw = receiver()
        for bad in (raw[:-1], raw + bytes(3), raw[:8] + bytes(2) + raw[10:],
                    raw[:-5] + bytes([135]) + raw[-4:], raw[:33] + bytes(1) + raw[34:]):
            with self.assertRaises(ValueError):
                bridge.translate(bad)
        for port in ("", "1-4:1.0", "../1-4", "1-4/"):
            with self.assertRaises(ValueError):
                bridge.receiver_path(port)
        self.assertEqual(bridge.receiver_path("8-1.4").name, "8-1.4")

    def test_descriptor_control_lengths_and_unknown_requests(self):
        handle = Mock()
        adapter = bridge.Bridge(99, handle, {(0x80, 0x200, 0): bytes(64)}, {})
        with patch.object(bridge, "send") as send, patch.object(bridge.fcntl, "ioctl") as ioctl:
            adapter.control(0x80, 6, 0x200, 0, 9)
            send.assert_called_with(99, bridge.EP0_WRITE, 0, bytes(9), False)
            adapter.control(0x80, 6, 0x200, 0, 255)
            send.assert_called_with(99, bridge.EP0_WRITE, 0, bytes(64), True)
            adapter.control(0x40, 0xff, 0, 0, 8)
            ioctl.assert_called_once_with(99, bridge.STALL)
            self.assertFalse(handle.mock_calls)

    def test_modes_keep_receiver_commands_separate(self):
        settings = dict(user="tester", port="8-1", device="uid:" + "12"*16, motors=True)
        args = switch.command("ds5", settings)
        self.assertIn("--motors", args)
        self.assertEqual(args[args.index("--device")+1], settings["device"])
        args = switch.command("pass", settings)
        self.assertNotIn("--device", args)
        self.assertNotIn("--motors", args)
        with self.assertRaises(ValueError):
            switch.command("unknown", settings)


class DualSense(unittest.TestCase):
    def test_receiver_sleep_releases_only_the_previous_node_grant(self):
        events = []

        @contextmanager
        def acquire(port, account, selector):
            events.append(("grant", port))
            try:
                yield
            finally:
                events.append(("release", port))

        with patch.object(gadget, "receiver_access", acquire), \
                patch.object(Path, "read_text", side_effect=["2", "2", FileNotFoundError(), "3", "3"]):
            access = gadget.ReceiverAccess("6-1", None, "uid:" + "41"*13)
            for _ in range(5):
                access.refresh()
            access.lease.close()
        self.assertEqual(events, [("grant", "6-1"), ("release", "6-1")]*2)

    def test_feature_ioctl_layout_and_identity(self):
        uid = "uid:" + "ab"*16
        expected = ds5_usbip.feature_reports(uid)
        self.assertEqual(gadget.HID_REPORT.size, 72)
        actual = {}
        for data in gadget.feature_table(uid):
            rid, flags, length, body = gadget.HID_REPORT.unpack(data)
            self.assertEqual((flags, body[0]), (0, rid))
            actual[rid] = body[1:length]
        self.assertEqual(actual, expected)

    def test_timeout_releases_buttons_and_holds_motion_clock(self):
        source = worker.Input()
        frame = bytearray(source.neutral)
        frame[8] |= 32
        frame[1] = 15
        struct.pack_into("<I", frame, 28, 0xfffffff0)
        source.update(bytes(frame), 10)
        source.sent = 255
        self.assertEqual(source.frame(10.08)[7:9], bytes([255, frame[8]]))
        source.sent += 1
        idle = source.frame(10.11)
        self.assertEqual(idle[:28], source.neutral[:28])
        self.assertEqual(idle[28:32], frame[28:32])
        self.assertEqual(idle[32:], source.neutral[32:])

    def test_four_channel_filter_matches_reference_across_chunks(self):
        audio = waveform.StereoResampler(4, gain=1.5)
        signal = [(i * 911 % 64000 - 32000, i * 233 % 16000) for i in range(960)]
        pcm = b"".join(struct.pack("<4h", 4444, -999, l, r) for l, r in signal)
        frames = audio.feed(pcm[:67]) + audio.feed(pcm[67:])
        self.assertEqual(len(frames), 20)
        history = [(0, 0)] * 769 + signal
        for i, frame in enumerate(frames, 1):
            window = history[i*48:i*48+769]
            for side in range(2):
                value = sum(row[side]/32768 * tap for row, tap in zip(window, audio.taps))
                self.assertAlmostEqual(frame[side], value * 1.5, places=12)


if __name__ == "__main__":
    unittest.main()
