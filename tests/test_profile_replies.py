#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Slot addressing and reply validation for legacy profile transfers."""
from functools import partial
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import blobs, device, factory_config, lighting
from flydigi.application import legacy_profiles as profiles
from flydigi.codecs.legacy import layout
from flydigi.drivers import legacy_profiles as transfers
from flydigi.drivers.legacy_sessions import LegacyProfiles
from flydigi.mock.pad import FakePad


class LightingSlotTests(unittest.TestCase):
    def test_read_and_write_header_select_the_exact_profile(self):
        for device_type in (128, 130):
            with self.subTest(device_type=device_type):
                pad = FakePad(device_type=device_type, slots=8)
                config = lighting.read_config(pad, 2)
                self.assertEqual(pad.active, 2)
                original = config.brightness
                config.brightness = 11

                # Command 168 selects even before the first 169 data packet.
                header = bytes([6, 0, 1, blobs.PKG_SIZE])
                self.assertTrue(blobs.acked(pad, lighting.CMD_WRITE_START, header, 0.5))
                self.assertEqual(pad.active, 6)
                packet = bytes([0]) + bytes(config.blob[:blobs.PKG_SIZE])
                self.assertTrue(blobs.acked(pad, lighting.CMD_WRITE_PACK, packet, 0.5))
                self.assertTrue(transfers.save_config(pad, 0x1234))
                self.assertEqual(set(pad.saved), {6})
                self.assertEqual(lighting.read_config(pad, 0).brightness, original)
                self.assertEqual(lighting.read_config(pad, 2).brightness, original)
                self.assertEqual(lighting.read_config(pad, 6).brightness, 11)

    def test_missing_slot_cannot_alias_zero_or_continue_a_previous_write(self):
        pad = FakePad()
        light = lighting.read_config(pad, 2)
        lighting.write_config(pad, light)
        with self.assertRaises(blobs.ProtocolError):
            lighting.read_config(pad, 6, retries=1)
        with self.assertRaises(blobs.ProtocolError):
            lighting.write_config(pad, light, cfg_id=6)
        self.assertFalse(blobs.acked(pad, lighting.CMD_WRITE_PACK, bytes(1 + blobs.PKG_SIZE), 0.5))
        self.assertEqual(pad.active, 2)

    def test_lighting_selection_discards_unsaved_mapping_and_light_edits(self):
        for device_type in (128, 130):
            with self.subTest(device_type=device_type):
                pad = FakePad(device_type=device_type)
                config = transfers.select_and_read(pad, 2)
                light = lighting.read_config(pad, 2)
                original = config.title, light.brightness
                config.title = "Work"
                light.brightness = 11
                transfers.select_and_read(pad, 0)
                transfers.write_config(pad, 2, config)
                self.assertEqual(pad.active, 2)
                lighting.write_config(pad, light)

                self.assertEqual(transfers.select_and_read(pad, 2).title, "Work")
                self.assertEqual(lighting.read_config(pad, 2).brightness, 11)
                self.assertEqual(lighting.read_config(pad, 0).brightness, original[1])
                self.assertEqual(pad.active, 0)
                after = (transfers.select_and_read(pad, 2).title,
                         lighting.read_config(pad, 2).brightness)
                self.assertEqual(after, original)


class SlotGuardTests(unittest.TestCase):
    def setUp(self):
        delay = patch("flydigi.effects.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)

    def pad(self, model, interrupt, *, receiver=False, drop=False, switch=True):
        pad = FakePad(device_type=model, slots=8)
        pad.active = 2
        trace = []
        send = pad.send

        def report(frame, *args, **kwargs):
            cmd = frame[3]
            trace.append(cmd)
            reply = send(b"\x03" + bytes(frame[1:]), *args, **kwargs)
            if cmd == interrupt and trace.count(cmd) == 1:
                if switch:
                    pad.active = 6  # Same number in the other bank.
                if drop:
                    return []
            return reply

        if receiver:
            pad.unnumbered_legacy = True
            pad._send_report = report
            pad.send = partial(device.Controller.send, pad)
        else:
            pad.send = report
        return pad, LegacyProfiles(pad, pad.uid), trace

    def test_selecting_retry_must_not_undo_a_quick_switch(self):
        for receiver in (False, True):
            for cmd in (163, 167, 172):
                with self.subTest(receiver=receiver, command=cmd):
                    pad, port, trace = self.pad(130, cmd, receiver=receiver, drop=True)
                    with self.assertRaises(profiles.ProfileWriteRefused):
                        profiles.read_editor(port)
                    self.assertEqual(pad.active, 6)
                    self.assertEqual(trace.count(cmd), 1)

    def test_receiver_can_still_retry_on_the_same_bank(self):
        pad, port, trace = self.pad(130, 163, receiver=True, drop=True, switch=False)
        self.assertEqual(profiles.read_editor(port).profile.raw, 2)
        self.assertEqual(trace.count(163), 2)

    def test_receiver_must_recheck_before_repeating_a_write_header(self):
        pad, port, trace = self.pad(130, 168, receiver=True, drop=True)
        original = profiles.read_lighting(port, 2)
        changed = lighting.LedConfig(original.data, 2)
        changed.brightness = 11
        with self.assertRaises(profiles.ProfileWriteRefused):
            profiles.apply_lighting(port, original, bytes(changed.blob), save=True)
        self.assertEqual(trace.count(168), 1)
        self.assertNotIn(169, trace)
        self.assertNotIn(166, trace)
        self.assertEqual(pad.active, 6)

    def test_macro_followup_must_not_reselect_a_previous_bank(self):
        pad, port, trace = self.pad(130, 163)
        with self.assertRaises(profiles.ProfileWriteRefused):
            profiles.read_editor(port)
        self.assertNotIn(172, trace)
        self.assertEqual(pad.active, 6)

    def test_partial_reset_cannot_restart_a_run_or_commit(self):
        for model in (128, 130):
            with self.subTest(model=model):
                pad, port, trace = self.pad(model, 165)
                with self.assertRaises(blobs.ProtocolError):
                    profiles.reset_profile(port, 2, factory_config, require_active=True)
                self.assertEqual(trace.count(164), 1)
                self.assertNotIn(166, trace)
                self.assertEqual(pad.active, 6)


class ProfileReplyTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakePad(device_type=130)
        self.transfers = (
            (layout.CMD_READ, partial(transfers.select_and_read, macros=False), self.pad.blobs[2]),
            (lighting.CMD_READ, lighting.read_config, self.pad.led_slots[2]),
            (layout.CMD_READ_MACROS, transfers.select_and_read_macros, self.pad.macro_blobs[2]),
        )

    def test_complete_stale_reply_is_skipped(self):
        for cmd, read, blob in self.transfers:
            with self.subTest(command=cmd):
                stale = self.pad._stream(cmd, bytes(len(blob)), 1, blobs.PKG_SIZE)
                fresh = self.pad._stream(cmd, blob, 2, blobs.PKG_SIZE)
                with patch.object(self.pad, "send", return_value=stale):
                    with self.assertRaises(blobs.ProtocolError):
                        read(self.pad, 2, retries=1)

                def send(_request, *, wait, until):
                    seen = []
                    for packet in stale + fresh:
                        seen.append(packet)
                        if until(seen):
                            break
                    return seen

                with patch.object(self.pad, "send", send):
                    self.assertEqual(read(self.pad, 2, retries=1).blob, blob)

    def test_either_bank_can_reply_but_a_transfer_cannot_span_banks(self):
        for cmd, read, blob in self.transfers:
            with self.subTest(command=cmd):
                for requested, reported in ((2, 6), (6, 2)):
                    packets = self.pad._stream(cmd, blob, reported, blobs.PKG_SIZE)
                    with patch.object(self.pad, "send", return_value=packets):
                        self.assertEqual(read(self.pad, requested, retries=1).blob, blob)
                        packets[-1] = packets[-1][:6] + bytes([requested]) + packets[-1][7:]
                        with self.assertRaises(blobs.ProtocolError):
                            read(self.pad, requested, retries=1)


if __name__ == "__main__":
    unittest.main()
