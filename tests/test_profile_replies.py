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

from flydigi import blobs, device, factory_config, identity, lighting
from flydigi.application import legacy_profiles as profiles
from flydigi.codecs.legacy import layout
from flydigi.domain.models import APEX5_SKUS, VADER5_SKUS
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


class TransferDestinationTests(unittest.TestCase):
    def test_stray_data_uses_zero_then_the_last_header_across_domains(self):
        for model, commands in ((128, (163, 167)), (130, (163, 167, 172))):
            for header in (None, *commands):
                for read in commands:
                    with self.subTest(model=model, header=header, read=read):
                        pad = FakePad(device_type=model)
                        changed = blobs.read_blob(pad, read, 2, "working")
                        start = 0
                        if header is not None:
                            start = 2
                            original = blobs.read_blob(pad, header, 0, "source")
                            self.assertTrue(blobs.acked(pad, header + 1, bytes([0, start, 1, 20]), 0.5))
                            self.assertTrue(blobs.acked(pad, header + 2, b"\0" + original[40:60], 0.5))
                            self.assertTrue(transfers.save_config(pad, 0x1234))
                            self.assertTrue(transfers.apply_config(pad, 2))
                        # Index one is beyond the completed one-packet transfer.
                        offset = (start + 1) * 20
                        changed[offset + 5] ^= 1
                        packet = b"\1" + changed[offset:offset + 20]
                        self.assertTrue(blobs.acked(pad, read + 2, packet, 0.5))
                        self.assertEqual(blobs.read_blob(pad, read, 2, "working"), changed)

    def test_unmeasured_builds_do_not_infer_headerless_write_support(self):
        for model, firmware in ((128, "7.0.4.4"), (136, "7.0.4.4"), (130, "7.1.4.4"), (144, "7.1.4.4")):
            with self.subTest(model=model):
                pad = FakePad(device_type=model, firmware=firmware)
                self.assertFalse(blobs.acked(pad, 165, bytes(21), 0.5))
                code = identity.code_for(model)
                self.assertIsNone(transfers.packet_guard(pad, 0, pad.uid, code, firmware))

    def test_packets_follow_a_switch_after_the_header_and_only_change_working_memory(self):
        for model, commands in ((128, (163, 167)), (130, (163, 167, 172))):
            for read in commands:
                with self.subTest(model=model, read=read):
                    pad = FakePad(device_type=model)
                    original = blobs.read_blob(pad, read, 0, "original")
                    other = blobs.read_blob(pad, read, 2, "other")
                    self.assertTrue(blobs.acked(pad, read + 1, bytes([2, 1, 1, 20]), 0.5))
                    self.assertTrue(transfers.apply_config(pad, 0))
                    changed = bytearray(original)
                    changed[25] ^= 1
                    self.assertTrue(blobs.acked(pad, read + 2, b"\0" + changed[20:40], 0.5))
                    self.assertEqual(blobs.read_blob(pad, read, 0, "working"), changed)
                    self.assertEqual(blobs.read_blob(pad, read, 2, "other"), other)
                    self.assertEqual(blobs.read_blob(pad, read, 0, "original"), original)

    def test_status_tracks_persisted_tag_while_readback_includes_staged_tag(self):
        for model in (128, 130):
            with self.subTest(model=model):
                pad = FakePad(device_type=model)
                config = transfers.select_and_read(pad, 2)
                before = config.data_version
                config.blob[layout.OFF_DATA_VERSION] ^= 1
                transfers.write_config(pad, 2, config)
                self.assertEqual(transfers.select_and_read(pad, 2).data_version, config.data_version)
                self.assertEqual(transfers.read_status(pad)["versions"][2], before)
                self.assertTrue(transfers.save_config(pad, 0x1234))
                self.assertEqual(transfers.read_status(pad)["versions"][2], 0x1234)


class SlotGuardTests(unittest.TestCase):
    def setUp(self):
        delay = patch("flydigi.effects.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)

    def pad(self, model, interrupt, *, receiver=False, drop=False, switch=True, usb_product=None):
        pad = FakePad(device_type=model, slots=8, usb_product=usb_product)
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

    def test_legacy_editions_stop_before_lighting_data_if_the_bank_changes_after_the_header(self):
        for model in (*APEX5_SKUS, *VADER5_SKUS, 201, 202):
            with self.subTest(model=model):
                pad, port, trace = self.pad(model, 168, usb_product={201: 0x2501, 202: 0x2401}.get(model))
                original = profiles.read_lighting(port, 2)
                changed = lighting.LedConfig(original.data, 2)
                changed.brightness = 11
                with self.assertRaises(profiles.ProfileWriteRefused):
                    profiles.apply_lighting(port, original, bytes(changed.blob), save=True)
                self.assertEqual(trace[trace.index(168):], [168, 4, 161])
                self.assertEqual(pad.active, 6)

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

    def test_receiver_revalidates_exact_bank_before_data_retry(self):
        for switch in (False, True):
            with self.subTest(switch=switch):
                pad, port, trace = self.pad(130, 169, receiver=True, drop=True, switch=switch)
                original = profiles.read_lighting(port, 2)
                changed = lighting.LedConfig(original.data, 2)
                changed.brightness = 11

                def save():
                    profiles.apply_lighting(port, original, bytes(changed.blob), save=True)

                if switch:
                    with self.assertRaises(profiles.ProfileWriteRefused):
                        save()
                    self.assertEqual(trace.count(169), 1)
                    self.assertNotIn(166, trace)
                else:
                    save()
                    self.assertEqual(trace.count(169), 2)
                    self.assertEqual(trace.count(166), 1)
                first = trace.index(169)
                self.assertEqual(trace[first - 2:first + 3], [4, 161, 169, 4, 161])

    def test_receiver_revalidates_uid_before_data_retry(self):
        for model in (*APEX5_SKUS, *VADER5_SKUS):
            with self.subTest(model=model):
                pad, port, trace = self.pad(model, 169, receiver=True, drop=True, switch=False)
                report = pad._send_report

                def swap(frame, *args):
                    reply = report(frame, *args)
                    if frame[3] == 169:
                        pad.uid = "12" * 13
                    return reply

                pad._send_report = swap
                original = profiles.read_lighting(port, 2)
                changed = lighting.LedConfig(original.data, 2)
                changed.brightness = 11
                with self.assertRaises(profiles.ProfileWriteRefused):
                    profiles.apply_lighting(port, original, bytes(changed.blob), save=True)
                self.assertEqual(trace[trace.index(169):], [169, 4])

    def test_receiver_probe_timeout_during_run_does_not_send_a_separator(self):
        for lost_header in (False, True):
            for command in (4, 161):
                with self.subTest(command=command, lost_header=lost_header):
                    pad, port, trace = self.pad(130, 168, receiver=True, drop=lost_header, switch=False)
                    report = pad._send_report

                    def drop_probe(frame, *args):
                        reply = report(frame, *args)
                        return [] if frame[3] == command and 168 in trace else reply

                    pad._send_report = drop_probe
                    original = profiles.read_lighting(port, 2)
                    changed = lighting.LedConfig(original.data, 2)
                    changed.brightness = 11
                    with self.assertRaises(profiles.ProfileWriteRefused):
                        profiles.apply_lighting(port, original, bytes(changed.blob), save=True)
                    prefix = [] if command == 4 else [4]
                    self.assertEqual(trace[trace.index(168) + 1:], prefix + [command])

    def test_last_status_timeout_before_save_revokes_the_uid_check(self):
        for model in (128, 130):
            with self.subTest(model=model):
                pad, port, trace = self.pad(model, None, receiver=True)
                report = pad._send_report

                def drop_last_status(frame, *args):
                    reply = report(frame, *args)
                    if 169 in trace and trace[-5:] == [167, 4, 161, 4, 161]:
                        # The next peer reports the same slot. A status-only
                        # retry here would allow 166 to save the wrong pad.
                        pad.uid = "12" * 13
                        return []
                    return reply

                pad._send_report = drop_last_status
                original = profiles.read_lighting(port, 2)
                changed = lighting.LedConfig(original.data, 2)
                changed.brightness = 11
                with self.assertRaises(profiles.ProfileWriteRefused):
                    profiles.apply_lighting(port, original, bytes(changed.blob), save=True)
                self.assertEqual(pad.uid, "12" * 13)
                self.assertEqual(trace[-5:], [167, 4, 161, 4, 161])
                self.assertNotIn(166, trace)

    def test_partial_reset_cannot_restart_a_run_or_commit(self):
        for model in (*APEX5_SKUS, *VADER5_SKUS):
            with self.subTest(model=model):
                pad, port, trace = self.pad(model, 165)
                with self.assertRaises(blobs.ProtocolError):
                    profiles.reset_profile(port, 2, factory_config, require_active=True)
                self.assertEqual(trace.count(164), 1)
                self.assertEqual(trace[trace.index(164):trace.index(165) + 1], [164, 4, 161, 165])
                self.assertEqual(trace.count(165), 1)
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
