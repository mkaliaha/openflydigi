#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Screen protocol, selection and interrupted-upload checks without hardware."""
from collections import deque
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flydigi import gpa6, identity, screen_ota
from flydigi.application.screens import Picture, ResetUncertain, upload_screen
from flydigi.domain.devices import Driver, RecoveryPort
from flydigi.drivers.screens import ScreenTransport
from flydigi.mock.apex6 import FakeApex6
from flydigi.mock.pad import FakePad, FakeScreenChip


def frames(count):
    return [b"\x04\x80\x02\x0a" + bytes((i + frame * 17) % 256 for i in range(25600))
            for frame in range(count)]


class ScreenChip:
    """Independent bootloader model: exact lengths, erase-before-write, echoes."""
    def __init__(self, base=0x120000):
        self.base = base
        self.packets, self.replies = [], deque()
        self.erased, self.memory, self.reset = set(), bytearray(), None
        self.fault = lambda packet, reply: [reply]

    def __enter__(self): return self
    def __exit__(self, *exc): pass

    def write(self, packet):
        packet = bytes(packet)
        self.packets.append(packet)
        op, length = struct.unpack("<BH", packet[:3])
        body = packet[3:]
        if op == 11:
            assert length == 4 and len(body) == 4
            self.config = tuple(body)
            self.memory = bytearray(body[1] * 25604)
            reply = b"\0\x0b\x04\0" + struct.pack("<I", self.base)
        elif op == 10:
            assert length == 6 and not body
            reply = b"\0\x0a\x04\0\x03\x02\x00\x01"
        elif op == 3:
            assert length == 6 and len(body) == 4
            address, = struct.unpack("<I", body)
            assert address >= self.base and (address - self.base) % 4096 == 0
            self.erased.add(address)
            offset = address - self.base
            self.memory[offset: min(offset + 4096, len(self.memory))] = b"\xff" * min(4096, len(self.memory) - offset)
            reply = b"\0\x03\x04\0" + body
        elif op == 5:
            address, size = struct.unpack("<IH", body[:6])
            assert length == len(packet) == size + 9 and 0 < size <= 55
            assert len(body[6:]) == size
            offset = address - self.base
            assert 0 <= offset < offset + size <= len(self.memory)
            for at in range(address, address + size):
                assert self.base + ((at - self.base) // 4096) * 4096 in self.erased
            self.memory[offset:offset + size] = body[6:]
            reply = b"\0\x05\x06\0" + body[:6]
        elif op == 12:
            assert length == 8 and len(body) == 8
            self.reset = struct.unpack("<II", body)
            reply = b"\0\x0c\0\0"
        else:
            raise AssertionError(f"unexpected opcode {op}")
        self.replies.extend(self.fault(packet, reply))

    def read_chunk(self, timeout=None):
        return self.replies.popleft() if self.replies else None


class WiredPad(FakeApex6):
    def __init__(self, **kwargs):
        super().__init__(features=0x9f, **kwargs)
        self.connection_mode = 0

    def send(self, report, **kwargs):
        if report[3] == 31:
            body = report[1:]
            assert len(body) == 32 and body[:5] == b"\x5a\xa5\x1f\x03\x04"
            assert body[31] == sum(body[2:31]) & 255
            self.history.append((31, b"\x04"))
            return []
        replies = super().send(report, **kwargs)
        if report[3] == 1:
            reply = bytearray(replies[0])
            reply[6] = self.connection_mode
            reply[31] = sum(reply[2:31]) & 255
            return [bytes(reply)]
        return replies


class TransferTests(unittest.TestCase):
    driver = Driver.APEX6

    def setUp(self):
        self.chip, self.frames = ScreenChip(), frames(1)
        sleeper = patch("flydigi.screen_ota.time.sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def upload(self, **kwargs):
        return screen_ota.transfer(self.chip, Picture(self.driver, self.frames, **kwargs))

    def test_independent_vendor_packet_sequences(self):
        fixture = json.loads((ROOT / "tests/fixtures/apex6-screen.json").read_text())
        for case in fixture["cases"]:
            with self.subTest(count=case["count"]):
                chip = ScreenChip()
                data = frames(case["count"])
                screen_ota.transfer(chip, Picture(self.driver, data, case["interval_ms"], case["restore_default"]))
                digest = hashlib.sha256()
                for packet in chip.packets:
                    digest.update(struct.pack("<i", len(packet)))
                    digest.update(packet)
                self.assertEqual(digest.hexdigest(), case["packets_sha256"])
                self.assertEqual(len(chip.packets), case["packet_count"])
                self.assertEqual(chip.memory, b"".join(data))
                self.assertEqual(chip.packets[0].hex(), case["first"])
                self.assertEqual(chip.packets[-2].hex(), case["last_write"])
                self.assertEqual(chip.packets[-1].hex(), case["reset"])

    def test_progress_starts_before_any_serial_command(self):
        seen = []

        def progress(done, total):
            seen.append((done, total, len(self.chip.packets)))

        screen_ota.transfer(self.chip, Picture(self.driver, self.frames), progress)
        self.assertEqual(seen[0], (0, seen[-1][1], 0))
        self.assertGreater(seen[0][1], 0)

    def test_short_tail_and_round_half_up(self):
        self.upload(interval_ms=25)
        self.assertEqual(self.chip.config, (2, 1, 3, 0))
        packet = self.chip.packets[-2]
        self.assertEqual((len(packet), struct.unpack("<H", packet[1:3])[0],
                          struct.unpack("<H", packet[7:9])[0]), (38, 38, 29))

    def test_fourteen_frames_and_full_final_write(self):
        for count, size in ((14, 21), (55, 55)):
            with self.subTest(count=count):
                self.chip, self.frames = ScreenChip(), frames(count)
                self.upload()
                last = self.chip.packets[-2]
                self.assertEqual(struct.unpack("<BHIH", last[:9]),
                                 (5, size + 9, self.chip.base + count * 25604 - size, size))
                self.assertEqual(self.chip.memory, b"".join(self.frames))
                if count == 14:
                    self.assertEqual(len(self.chip.packets), 6609)

    def test_immediate_acks_and_one_base_delay(self):
        def check_delay(seconds):
            self.assertEqual([p[0] for p in self.chip.packets], [11])
            self.assertFalse(self.chip.replies)

        self.sleep.side_effect = check_delay
        with patch.object(self.chip, "read_chunk", wraps=self.chip.read_chunk) as read:
            self.upload()
        self.sleep.assert_called_once_with(0.2)
        self.assertEqual(read.call_count, len(self.chip.packets))
        for call in read.call_args_list:
            self.assertTrue(0 < call.kwargs["timeout"] <= 3)

    def test_stale_replies_cannot_extend_the_ack_deadline(self):
        now = 0
        timeouts = []

        def stale(timeout):
            nonlocal now
            timeouts.append(timeout)
            now += 1
            return b"\0\x03\x04\0" + bytes(4)

        with patch.object(screen_ota.time, "monotonic", side_effect=lambda: now), \
                patch.object(self.chip, "read_chunk", side_effect=stale):
            with self.assertRaisesRegex(screen_ota.OtaError, "4 attempts"):
                self.upload()
        self.assertEqual(timeouts, [3, 2, 1] * 4)
        self.assertEqual(self.chip.packets, [self.chip.packets[0]] * 4)
        self.sleep.assert_not_called()

    def test_stale_echo_followed_by_matching_fragmented_ack(self):
        def fault(packet, reply):
            if packet[0] in (3, 5):
                stale = bytearray(reply)
                stale[4] ^= 1
                return [stale[:3], stale[3:] + reply[:1], reply[1:]]
            if packet[0] == 12:
                return [reply[:1], reply[1:2]]
            return [reply]

        self.chip.fault = fault
        self.upload()
        self.assertEqual(len(self.chip.packets), 476)
        self.assertIsNotNone(self.chip.reset)

    def test_disconnect_stops_even_with_retries_available(self):
        for target in (3, 5, 12):
            with self.subTest(opcode=target):
                self.chip = ScreenChip()
                read = self.chip.read_chunk

                def disconnected(timeout):
                    if self.chip.packets[-1][0] == target:
                        raise screen_ota.OtaError("disconnected")
                    return read(timeout)

                error = "uncertain" if target == 12 else "disconnected"
                with patch.object(self.chip, "read_chunk", side_effect=disconnected), \
                        self.assertRaisesRegex(screen_ota.OtaError, error):
                    self.upload()
                self.assertEqual(self.chip.packets[-1][0], target)
                self.assertEqual(sum(p[0] == target for p in self.chip.packets), 1)

    def test_error_result_stops_before_next_command(self):
        for target in (11,10,3,5,12):
            self.chip = ScreenChip()
            self.chip.fault = lambda p,r: [bytes([7,p[0]])] if p[0] == target else [r]
            with self.assertRaisesRegex(screen_ota.OtaError, "device result 7"):
                self.upload()
            self.assertEqual(self.chip.packets[-1][0], target)

    def test_lost_write_ack_retries_identical_packet(self):
        lost = []
        def fault(packet, reply):
            if packet[0] == 5 and not lost:
                lost.append(packet)
                return []
            return [reply]
        self.chip.fault = fault
        self.upload()
        self.assertEqual(self.chip.packets.count(lost[0]), 2)
        self.assertEqual(self.chip.memory, self.frames[0])

    def test_silence_is_bounded_and_never_sends_reset(self):
        self.chip.fault = lambda p,r: [] if p[0] == 5 else [r]
        with self.assertRaisesRegex(screen_ota.OtaError, "4 attempts"):
            self.upload()
        self.assertEqual(sum(p[0] == 5 for p in self.chip.packets), 4)
        self.assertIsNone(self.chip.reset)

    def test_wrong_address_or_length_ack_cannot_advance(self):
        for target, index in [(3, 2), (3, 4), (5, 2), (5, 4), (5, 8)]:
            self.chip = ScreenChip()
            def fault(packet, reply):
                if packet[0] == target:
                    reply = bytearray(reply); reply[index] ^= 1
                return [bytes(reply)]
            self.chip.fault = fault
            with self.assertRaisesRegex(screen_ota.OtaError,"4 attempts"):
                self.upload()
            self.assertIsNone(self.chip.reset)
            self.assertEqual(self.chip.packets[-1][0],target)

    def test_stale_full_length_echo_cannot_confirm_short_tail(self):
        def fault(packet, reply):
            if packet[0] == 5 and len(packet) < 64:
                return [reply[:8] + struct.pack("<H", 55)]
            return [reply]

        self.chip.fault = fault
        with self.assertRaisesRegex(screen_ota.OtaError, "4 attempts"):
            self.upload()
        self.assertEqual(self.chip.packets[-4:], [self.chip.packets[-1]] * 4)
        self.assertIsNone(self.chip.reset)

    def test_split_and_coalesced_stale_replies(self):
        def fault(packet, reply):
            stale = b"\0\x0a\x04\0\0\0\0\0" if packet[0] != 10 else b"\0\x0c"
            return [stale + reply[:1], reply[1:3], reply[3:]] if len(reply)>2 else [stale+reply]
        self.chip.fault = fault
        self.upload()
        self.assertEqual(self.chip.memory,self.frames[0])

    def test_late_duplicate_split_across_final_write_and_reset(self):
        lost = []

        def fault(packet, reply):
            if packet[0] == 5 and len(packet) < 64:
                if not lost:
                    lost.append(packet)
                    return []
                # The delayed ACK and the start of the retry's ACK arrive together.
                return [reply + reply[:3], reply[3:]]
            return [reply]

        self.chip.fault = fault
        self.upload()
        self.assertEqual(self.chip.packets[-3:-1], lost * 2)
        self.assertEqual(self.chip.packets[-1][0], 12)
        self.assertFalse(self.chip.replies)

    def test_bytes_seen_before_reset_cannot_confirm_it(self):
        def fault(packet, reply):
            if packet[0] == 5 and len(packet) < 64:
                return [reply + b"\0\x0c"]
            if packet[0] == 12:
                return [b"\0\x0a\x04\0" + bytes(4)]
            return [reply]

        self.chip.fault = fault
        with self.assertRaises(ResetUncertain):
            self.upload()
        self.assertEqual(sum(p[0] == 12 for p in self.chip.packets), 1)

    def test_reset_timeout_is_uncertain_and_not_retried(self):
        self.chip.fault = lambda p,r: [] if p[0] == 12 else [r]
        with self.assertRaisesRegex(ResetUncertain, "completion is uncertain"):
            self.upload()
        self.assertEqual(sum(p[0] == 12 for p in self.chip.packets),1)

    def test_invalid_base_never_erases(self):
        for base in (0x120001,0xfffff000):
            self.chip = ScreenChip(base)
            with self.assertRaises(screen_ota.OtaError): self.upload()
            self.assertEqual([p[0] for p in self.chip.packets],[11])

    def test_interrupted_write_and_explicit_complete_restart(self):
        original = self.chip.write
        def fail(packet):
            original(packet)
            if packet[0] == 5: raise OSError("disconnected after write")
        with patch.object(self.chip,"write",side_effect=fail):
            with self.assertRaises(OSError): self.upload()
        self.assertIsNone(self.chip.reset)
        self.upload()
        self.assertEqual(self.chip.memory,self.frames[0])
        self.assertIsNotNone(self.chip.reset)


class Apex5TransferTests(TransferTests):
    driver = Driver.LEGACY


class PictureTests(unittest.TestCase):
    def setUp(self):
        self.chip, self.frames = ScreenChip(), frames(1)

    def test_preflight_rejects_bad_resources_without_serial_writes(self):
        for data, interval in [([],100), (self.frames*151,100), ([b"bad"],100),
                ([b"\x05"+self.frames[0][1:]],100), (self.frames,0),
                (self.frames,float("nan")),(self.frames,2501), (self.frames,True)]:
            with self.subTest(interval=interval, count=len(data)):
                with self.assertRaises(screen_ota.OtaError):
                    screen_ota.transfer(self.chip, Picture(Driver.APEX6, data, interval))
        self.assertEqual(self.chip.packets, [])

    def test_only_legacy_stock_restores_accept_zero(self):
        for driver, restore, interval in [
            (Driver.LEGACY, False, 0), (Driver.APEX6, True, 0),
            (Driver.LEGACY, True, False), (Driver.LEGACY, True, -1),
            (Driver.LEGACY, True, float("nan")),
        ]:
            with self.subTest(driver=driver, restore=restore, interval=interval):
                with self.assertRaises(screen_ota.OtaError):
                    Picture(driver, self.frames, interval, restore)

    def test_legacy_frame_limit_precedes_upgrade_entry(self):
        with patch.object(screen_ota,"enter_upgrade_mode") as enter:
            with self.assertRaises(screen_ota.OtaError):
                upload_screen(Picture(Driver.LEGACY, self.frames * 256), "01" * 13, ScreenTransport(object()))
            enter.assert_not_called()


class ScreenAcknowledgementTests(unittest.TestCase):
    """Exercise both drivers against the shared mock bootloader."""

    def setUp(self):
        self.frames = frames(1)
        sleeper = patch("flydigi.screen_ota.time.sleep")
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def transfer(self, driver, **kwargs):
        self.chip = FakeScreenChip(**kwargs)
        self.sent = []
        send = self.chip.write

        def capture(packet):
            self.sent.append(packet)
            send(packet)

        self.chip.write = capture
        screen_ota.transfer(self.chip, Picture(driver, self.frames))

    def test_rejection_stops_both_uploaders_without_retries(self):
        for driver in (Driver.LEGACY, Driver.APEX6):
            for name, opcode in (("_get_base", 11), ("_get_version", 10), ("_erase", 3),
                                 ("_write", 5), ("_reset", 12)):
                with self.subTest(driver=driver, opcode=opcode), patch.object(
                        FakeScreenChip, name, return_value=bytes([1, opcode])):
                    with self.assertRaisesRegex(screen_ota.OtaError, "device result 1"):
                        self.transfer(driver)
                    self.assertEqual(self.sent[-1][0], opcode)
                    self.assertEqual(sum(p[0] == opcode for p in self.sent), 1)
                    self.assertIsNone(self.chip.reset)
                    if opcode == 5:
                        self.assertEqual(self.chip.contents(), b"")

    def test_bad_echo_or_truncated_ack_never_reaches_reset(self):
        for driver in (Driver.LEGACY, Driver.APEX6):
            for name, opcode, echo in (
                    ("_erase", 3, struct.pack("<I", FakeScreenChip.BASE + 4096)),
                    ("_write", 5, struct.pack("<IH", FakeScreenChip.BASE + 55, 55)),
                    ("_write", 5, struct.pack("<IH", FakeScreenChip.BASE, 54)),
                    ("_write", 5, struct.pack("<I", FakeScreenChip.BASE))):
                with self.subTest(driver=driver, opcode=opcode, echo=echo), patch.object(
                        FakeScreenChip, name, return_value=FakeScreenChip._reply(opcode, echo)):
                    with self.assertRaises(screen_ota.OtaError):
                        self.transfer(driver)
                    packets = [p for p in self.sent if p[0] == opcode]
                    self.assertEqual(packets, [self.sent[-1]] * 4)
                    self.assertIsNone(self.chip.reset)

    def test_bad_base_stops_before_version_and_erase(self):
        for driver in (Driver.LEGACY, Driver.APEX6):
            for base in (0x120001, 0xfffff000):
                with self.subTest(driver=driver, base=base):
                    with self.assertRaisesRegex(screen_ota.OtaError, "picture address"):
                        self.transfer(driver, base=base)
                    self.assertEqual([p[0] for p in self.sent], [11])

    def test_short_reset_confirmed_once_and_missing_reset_remains_uncertain(self):
        for driver in (Driver.LEGACY, Driver.APEX6):
            with self.subTest(driver=driver):
                self.transfer(driver)
                self.assertEqual(self.chip.contents(), self.frames[0])
                self.assertEqual(self.sent[-1][0], 12)
                tail = self.sent[-2]
                self.assertEqual((tail[1], tail[7]), (38, 29))
                self.assertEqual(len(tail), 38)
                for failure in (None, OSError("disconnected")):
                    with patch.object(FakeScreenChip, "_reset", return_value=None,
                                      side_effect=failure):
                        with self.assertRaisesRegex(screen_ota.OtaError, "completion is uncertain"):
                            self.transfer(driver)
                        self.assertEqual(sum(p[0] == 12 for p in self.sent), 1)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.pad, self.chip = WiredPad(), ScreenChip()
        self.data = frames(1)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("flydigi.screen_ota.time.sleep"))
        self.root = self.stack.enter_context(patch("flydigi.evdev.usb_device_of_hidraw",return_value="/sys/usb/3-3"))
        self.ports = self.stack.enter_context(patch("flydigi.screen_ota.find_ports",return_value=[]))
        def appear(*args, **kwargs):
            self.ports.return_value = ["/dev/ttyACM8"]
            return "/dev/ttyACM8"
        self.wait = self.stack.enter_context(patch("flydigi.screen_ota.wait_for_port", side_effect=appear))
        self.tty_root = self.stack.enter_context(patch("flydigi.evdev.usb_device", return_value="/sys/usb/3-3"))
        self.link = self.stack.enter_context(patch("flydigi.screen_ota.OtaLink",return_value=self.chip))

    def upload(self):
        return upload_screen(Picture(Driver.APEX6, self.data), self.pad.uid, ScreenTransport(self.pad))

    def assert_no_switch(self):
        self.assertNotIn(31,[cmd for cmd,_ in self.pad.history])
        self.link.assert_not_called()

    def test_wired_uuid_bound_upload_and_gpa6_entry(self):
        recorded=[]; original=self.pad.send
        def send(packet,**kwargs):
            if packet[3]==31: recorded.append(bytes(packet))
            return original(packet,**kwargs)
        with patch.object(self.pad,"send",side_effect=send): self.upload()
        gpa6_frame = bytes.fromhex("5aa51f0304000000000000000000000000000000000000000000000000000026")
        self.assertEqual(recorded,[b"\0"+gpa6_frame])
        self.assertEqual(self.chip.memory,self.data[0])
        self.wait.assert_called_once_with("/sys/usb/3-3", legacy=False)
        self.link.assert_called_once_with("/dev/ttyACM8",usb_root="/sys/usb/3-3")
        self.assertTrue(all(cmd in (1,4,31) for cmd,_ in self.pad.history))

    def test_receiver_or_unknown_connection_is_refused(self):
        for mode in (1,2):
            self.pad.connection_mode=mode
            with self.assertRaisesRegex(identity.WrongDevice, "cable"): self.upload()
        self.assert_no_switch()

    def test_missing_screen_capability_and_legacy_pad_are_refused(self):
        self.pad.features &= ~8
        with self.assertRaises(identity.WrongDevice): self.upload()
        self.assert_no_switch()
        with self.assertRaises(identity.WrongDevice):
            upload_screen(Picture(Driver.APEX6, self.data), self.pad.uid, ScreenTransport(FakePad()))

    def test_changed_uuid_is_refused(self):
        with self.assertRaises(identity.WrongDevice):
            upload_screen(Picture(Driver.APEX6, self.data), "bb" * 16, ScreenTransport(self.pad))
        self.assert_no_switch()
        with patch.object(gpa6.Protocol,"uid",side_effect=[self.pad.uid,"changed"]):
            with self.assertRaises(identity.WrongDevice): self.upload()
        self.assert_no_switch()

    def test_unknown_usb_root_and_existing_bootloader_are_refused(self):
        self.root.return_value=None
        with self.assertRaises(screen_ota.OtaError): self.upload()
        self.root.return_value="/sys/usb/3-3"; self.ports.return_value=["/dev/ttyACM8"]
        with self.assertRaises(screen_ota.OtaError): self.upload()
        self.assert_no_switch()

    def test_legacy_handover_transfers_once_and_keeps_short_payload(self):
        pad = FakePad()
        self.link.return_value = chip = FakeScreenChip()
        with patch.object(pad, "send", wraps=pad.send) as sent:
            upload_screen(Picture(Driver.LEGACY, self.data), pad.uid, ScreenTransport(pad))
        switches = [call.args[0] for call in sent.call_args_list if call.args[0][3] == 31]
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0][5], screen_ota.CHIP_SCREEN)
        self.wait.assert_called_once_with("/sys/usb/3-3", legacy=True)
        self.assertEqual(chip.contents(), self.data[0])
        self.assertIsNotNone(chip.reset)

    def test_legacy_hid_can_disappear_at_switch_without_an_ack(self):
        pad = FakePad()
        send = pad.send
        switches = []
        def disappear(packet, **kwargs):
            if switches:
                self.fail("HID used after switch")
            if packet[3] == 31:
                switches.append(packet)
                self.root.return_value = None
                raise OSError("disconnected")
            return send(packet, **kwargs)

        self.link.return_value = chip = FakeScreenChip()
        appear = self.wait.side_effect
        with patch.object(pad, "send", side_effect=disappear), patch.object(pad, "close") as close:
            def after_close(*args, **kwargs):
                close.assert_called_once()
                return appear(*args, **kwargs)
            self.wait.side_effect = after_close
            upload_screen(Picture(Driver.LEGACY, self.data), pad.uid, ScreenTransport(pad))
        self.assertEqual(len(switches), 1)
        self.wait.assert_called_once_with("/sys/usb/3-3", legacy=True)
        self.assertEqual(chip.contents(), self.data[0])

    def test_disconnected_legacy_upload_never_reenters_or_resets(self):
        pad = FakePad()
        self.link.return_value = chip = FakeScreenChip()
        def unplug(done, total):
            if chip.writes:
                raise OSError("disconnected")
        with self.assertRaisesRegex(OSError, "disconnected"):
            upload_screen(Picture(Driver.LEGACY, self.data), pad.uid, ScreenTransport(pad), unplug)
        self.wait.assert_called_once()
        self.link.assert_called_once()
        self.assertEqual(chip.writes, 1)
        self.assertIsNone(chip.reset)

    def test_legacy_other_or_changed_usb_port_is_refused(self):
        pad = FakePad()
        self.root.side_effect = [None, "/sys/usb/3-3", "/sys/usb/3-4"]
        with patch.object(pad, "send", wraps=pad.send) as sent:
            for failure in (screen_ota.OtaError, identity.WrongDevice):
                with self.assertRaises(failure):
                    upload_screen(Picture(Driver.LEGACY, self.data), pad.uid, ScreenTransport(pad))
            self.assertFalse(any(call.args[0][3] == 31 for call in sent.call_args_list))
        self.wait.assert_not_called()
        self.link.assert_not_called()

    def test_legacy_late_competing_tty_refused_before_any_serial_packet(self):
        pad = FakePad()
        self.ports.side_effect = [[], ["/dev/ttyACM8"], ["/dev/ttyACM8", "/dev/ttyACM9"]]
        self.link.return_value = chip = FakeScreenChip()
        with self.assertRaisesRegex(screen_ota.OtaError, "selection changed"):
            upload_screen(Picture(Driver.LEGACY, self.data), pad.uid, ScreenTransport(pad))
        self.assertIsNone(chip.config)

    def test_cancelled_handover_stops_before_upgrade_entry(self):
        def cancel():
            raise RuntimeError("cancelled")
        for driver, pad in [(Driver.APEX6, self.pad), (Driver.LEGACY, FakePad())]:
            with patch.object(pad, "send", wraps=pad.send) as sent:
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    upload_screen(Picture(driver, self.data), pad.uid,
                                  ScreenTransport(pad, check_cancelled=cancel))
                self.assertFalse(any(call.args[0][3] == 31 for call in sent.call_args_list))
        self.wait.assert_not_called()

    def test_bad_content_rejected_before_identity_or_switch(self):
        self.data=[b"bad"]
        with self.assertRaises(screen_ota.OtaError): self.upload()
        self.assertEqual(list(self.pad.history),[])
        self.assert_no_switch()

    def test_bootloader_timeout_never_opens_unrelated_port(self):
        self.wait.side_effect=screen_ota.OtaError("timeout")
        with self.assertRaises(screen_ota.OtaError): self.upload()
        self.assertEqual(sum(cmd==31 for cmd,_ in self.pad.history),1)
        self.link.assert_not_called()

    def test_recovery_requires_explicit_matching_bootloader(self):
        with self.assertRaises(screen_ota.OtaError):
            upload_screen(Picture(Driver.APEX6, self.data), RecoveryPort("/dev/ttyACM8"), ScreenTransport())
        self.ports.return_value=["/dev/ttyACM8"]
        with patch("flydigi.evdev.usb_device",return_value="/sys/usb/3-3"):
            upload_screen(Picture(Driver.APEX6, self.data), RecoveryPort("/dev/ttyACM8"), ScreenTransport())
        self.assertEqual(self.chip.memory,self.data[0])
        self.assertEqual(list(self.pad.history),[])
        with self.assertRaises(ValueError):
            upload_screen(Picture(Driver.APEX6, self.data), RecoveryPort("/dev/ttyACM8"), ScreenTransport(self.pad))


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from flydigi.cli import screen
        cls.cli = screen

    def run_cli(self,*args):
        with patch.object(sys,"argv",["flydigi-screen",*args]), \
                patch("sys.stdout",new_callable=io.StringIO), patch("sys.stderr",new_callable=io.StringIO):
            return self.cli.main()

    def test_send_routes_to_apex6_and_never_legacy_settings(self):
        pad=WiredPad()
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"image.bin"; path.write_bytes(frames(1)[0])
            with patch.object(self.cli.registry,"open_pad",return_value=pad), \
                    patch.object(self.cli,"upload_screen",return_value=0x120000) as upload:
                self.assertEqual(self.run_cli("send",str(path),"--experimental-apex6","--device","/dev/hidraw9"),0)
                self.assertEqual(upload.call_args.args[1],pad.uid)
                self.assertEqual(upload.call_args.args[0].frames,tuple(frames(1)))

    def test_missing_optin_or_invalid_route_never_uploads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"image.bin"; path.write_bytes(frames(1)[0])
            with patch.object(self.cli.registry,"open_pad",return_value=WiredPad()), \
                    patch.object(screen_ota,"find_ports",return_value=[]), \
                    patch.object(self.cli,"upload_screen") as upload:
                self.assertEqual(self.run_cli("send",str(path),"--device","/dev/hidraw9"),1)
                for options in [[],["--device","/dev/hidraw9","--via","hid"],
                                ["--device","/dev/hidraw9","--i-know"],
                                ["--device","/dev/hidraw9","--port","/dev/ttyACM8"]]:
                    self.assertEqual(self.run_cli("send",str(path),"--experimental-apex6",*options),1)
                upload.assert_not_called()

    def test_legacy_recovery_never_overrides_an_explicit_pad(self):
        port = "/dev/ttyACM8"
        pad = FakePad()
        with patch.object(pad, "send", wraps=pad.send) as sent, tempfile.TemporaryDirectory() as tmp, \
                patch.object(screen_ota, "find_ports", return_value=[port]), \
                patch.object(screen_ota, "OtaLink") as link, \
                patch.object(self.cli.registry, "open_verified_legacy", return_value=(pad, {"uid": pad.uid})) as opened:
            path = Path(tmp) / "image.bin"
            path.write_bytes(frames(1)[0])
            args = ("send", str(path))
            self.assertEqual(self.run_cli(*args, "--device", "uid:1234"), 1)
            self.assertEqual(opened.call_count, 1)
            link.assert_not_called()
            self.assertEqual(self.run_cli(*args, "--port", port, "--device", "uid:1234"), 1)
            self.assertEqual(self.run_cli(*args, "--port", "/dev/ttyACM7"), 1)
            link.assert_not_called()
            with patch("flydigi.evdev.usb_device", return_value="/sys/usb/3-3"), \
                    patch.object(screen_ota, "transfer", return_value=0x120000) as upload:
                self.assertEqual(self.run_cli(*args, "--port", port), 0)
                link.assert_called_once_with(port, usb_root="/sys/usb/3-3")
                upload.assert_called_once()
            opened.assert_called_once()
            self.assertFalse(any(call.args[0][3] == 31 for call in sent.call_args_list))

    def test_legacy_override_cannot_send_command_31_over_receiver(self):
        pad = FakePad(wired=False)
        with tempfile.TemporaryDirectory() as tmp, patch.object(pad, "send", wraps=pad.send) as sent, \
                patch.object(self.cli.registry, "open_verified_legacy", return_value=(pad, {"uid": pad.uid})), \
                patch.object(screen_ota, "find_ports", return_value=[]) as scan:
            path = Path(tmp) / "image.bin"
            path.write_bytes(frames(1)[0])
            self.assertEqual(self.run_cli("send", str(path), "--i-know"), 1)
            self.assertFalse(any(call.args[0][3] == 31 for call in sent.call_args_list))
            scan.assert_not_called()

    def test_apex5_stock_restore_timing_on_the_wire(self):
        port = "/dev/ttyACM8"
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(screen_ota, "find_ports", return_value=[port]), \
                patch("flydigi.evdev.usb_device", return_value="/sys/usb/3-3"):
            path = Path(tmp) / "stock.bin"
            path.write_bytes(b"".join(frames(2)))
            for options, rate in [((), 10), (("--interval", "0"), 0),
                                  (("--interval", "1"), 1), (("--interval", "40"), 4)]:
                chip = FakeScreenChip()
                with self.subTest(options=options), patch.object(screen_ota, "OtaLink", return_value=chip):
                    self.assertEqual(self.run_cli("send", str(path), "--restore-default",
                                                  "--port", port, *options), 0)
                    self.assertEqual(chip.config, (1, 2, rate, 1))
                    self.assertEqual(chip.contents(), path.read_bytes())

    def test_lost_reset_reply_warns_about_sync_without_suggesting_a_power_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.bin"
            path.write_bytes(frames(1)[0])
            for flags in ([], ["--experimental-apex6"]):
                with self.subTest(flags=flags), patch("sys.stderr", new_callable=io.StringIO) as err, \
                        patch("sys.stdout", new_callable=io.StringIO) as out, \
                        patch.object(self.cli, "upload_screen", side_effect=ResetUncertain("timeout")) as send:
                    code = self.cli.main(["send", str(path), "--interval", "25", "--port", "/dev/ttyACM8", *flags])
                    self.assertEqual(code, 1)
                    send.assert_called_once()
                    self.assertIn("30 ms per frame", out.getvalue())
                    self.assertIn("completion is uncertain", err.getvalue())
                    self.assertIn("Keep the controller connected", err.getvalue())
                    self.assertNotIn("power-cycle", err.getvalue())

    def test_zero_interval_requires_serial_apex5_stock_bin_before_open(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(self.cli.registry, "open_verified_legacy") as legacy, \
                patch.object(self.cli.registry, "open_apex6") as apex6, \
                patch.object(self.cli, "frames_from_image", return_value=(frames(2), 100)):
            path = Path(tmp) / "image.bin"
            path.write_bytes(b"".join(frames(2)))
            for command, options in [
                ("send", ()), ("send", ("--experimental-apex6",)),
                ("send", ("--experimental-apex6", "--restore-default")),
                ("send", ("--via", "hid", "--restore-default")),
                ("animate", ("--restore-default",)),
            ]:
                with self.subTest(command=command, options=options):
                    self.assertEqual(self.run_cli(command, str(path), "--device", "/dev/hidraw9",
                                                  "--interval", "0", *options), 1)
                    legacy.assert_not_called()
                    apex6.assert_not_called()


class SerialLinkTests(unittest.TestCase):
    def test_chunk_read_returns_without_a_quiet_period(self):
        link = object.__new__(screen_ota.OtaLink); link.fd = 123
        with patch("flydigi.screen_ota.select.select", return_value=([123], [], [])) as select, \
                patch("flydigi.screen_ota.os.read", return_value=b"\0\x0c"):
            self.assertEqual(link.read_chunk(), b"\0\x0c")
            self.assertEqual(select.call_count, 1)

    def test_chunk_read_disconnect_and_timeout(self):
        link = object.__new__(screen_ota.OtaLink); link.fd = 123
        with patch("flydigi.screen_ota.select.select", return_value=([], [], [])):
            self.assertIsNone(link.read_chunk())
        with patch("flydigi.screen_ota.select.select", return_value=([123], [], [])), \
                patch("flydigi.screen_ota.os.read", return_value=b""):
            with self.assertRaisesRegex(screen_ota.OtaError, "disconnected"):
                link.read_chunk()

    def test_partial_write_and_would_block_are_completed(self):
        link = object.__new__(screen_ota.OtaLink); link.fd = 123
        with patch("flydigi.screen_ota.select.select",return_value=([],[123],[])), \
                patch("flydigi.screen_ota.os.write",side_effect=[2,BlockingIOError(),3]) as write:
            link.write(b"abcde")
        self.assertEqual([bytes(c.args[1]) for c in write.call_args_list],[b"abcde",b"cde",b"cde"])

    def test_open_failure_closes_descriptor_without_writing(self):
        with patch("flydigi.screen_ota.os.open",return_value=123), \
                patch("fcntl.flock",side_effect=BlockingIOError("busy")), \
                patch("flydigi.screen_ota.os.close") as close:
            with self.assertRaises(BlockingIOError): screen_ota.OtaLink("/dev/ttyACM8")
            close.assert_called_once_with(123)

    def test_changed_usb_root_is_rejected_after_open(self):
        with patch("flydigi.screen_ota.os.open",return_value=123), \
                patch("fcntl.flock"), patch("flydigi.screen_ota.os.fstat") as stat, \
                patch("flydigi.evdev.usb_device",return_value="/sys/usb/other"), \
                patch("flydigi.screen_ota.os.close") as close:
            stat.return_value.st_rdev=os.makedev(166,8)
            with self.assertRaises(screen_ota.OtaError):
                screen_ota.OtaLink("/dev/ttyACM8",usb_root="/sys/usb/3-3")
            close.assert_called_once_with(123)

    def test_replaced_tty_is_refused_before_asserting_serial_lines(self):
        with tempfile.NamedTemporaryFile() as first, tempfile.NamedTemporaryFile() as second, \
                patch.object(screen_ota.OtaLink, "_configure") as configure, \
                patch("flydigi.evdev.usb_device", return_value="/sys/usb/3-3"), \
                patch.object(screen_ota, "find_ports", return_value=[first.name]), \
                patch("flydigi.screen_ota.os.stat", return_value=os.fstat(second.fileno())):
            with self.assertRaisesRegex(screen_ota.OtaError, "changed"):
                screen_ota.OtaLink(first.name, usb_root="/sys/usb/3-3")
            configure.assert_not_called()

    def test_port_discovery_walks_usb_ancestors_and_filters_selected_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots=[]; tty_paths=[]
            for index in range(2):
                root=Path(tmp)/f"3-{index+3}"; root.mkdir()
                (root/"idVendor").write_text("ffaa"); (root/"idProduct").write_text("5555")
                interface=root/f"3-{index+3}:1.0"; interface.mkdir()
                tty=Path(tmp)/f"ttyACM{index}"; tty.mkdir(); (tty/"device").symlink_to(interface)
                roots.append(str(root)); tty_paths.append(str(tty))
            with patch("flydigi.screen_ota.glob.glob",side_effect=[tty_paths,[]]):
                self.assertEqual(screen_ota.find_ports(usb_root=roots[1]),["/dev/ttyACM1"])

    def test_legacy_does_not_adopt_a_tty_on_another_root(self):
        with patch.object(screen_ota, "find_ports", return_value=["/dev/ttyACM0"]), \
                patch("flydigi.evdev.usb_device", return_value="/sys/usb/other"):
            with self.assertRaisesRegex(screen_ota.OtaError, "different USB port"):
                screen_ota.wait_for_port("/sys/usb/3-3", legacy=True, timeout=0)

    def test_legacy_timeout_explains_manual_reconnect_before_any_image_bytes(self):
        with patch.object(screen_ota, "find_ports", return_value=[]):
            with self.assertRaisesRegex(screen_ota.OtaError, "No image data.*reconnect.*same port.*--port"):
                screen_ota.wait_for_port("/sys/usb/3-3", legacy=True, timeout=0)

    def test_gpa6_timeout_recovery_keeps_experimental_route(self):
        with patch.object(screen_ota, "find_ports", return_value=[]):
            with self.assertRaisesRegex(screen_ota.OtaError, "reconnect.*same port.*--experimental-apex6 --port"):
                screen_ota.wait_for_port("/sys/usb/3-3", timeout=0)

    def test_multiple_bootloaders_on_selected_port_are_ambiguous(self):
        with patch("flydigi.screen_ota.find_ports",return_value=["/dev/ttyACM0","/dev/ttyACM1"]):
            with self.assertRaisesRegex(screen_ota.OtaError,"multiple"):
                screen_ota.wait_for_port("/sys/usb/3-3")


if __name__=="__main__": unittest.main()
