#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Command 166 saves both domains on either legacy controller."""
from io import StringIO
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import device, lighting
from flydigi.application import legacy_profiles as profiles
from flydigi.cli import mapping
from flydigi.cli.common import Context
from flydigi.codecs import legacy
from flydigi.domain.devices import Operation, OperationCancelled
from flydigi.drivers.legacy_family import Apex5, LegacyVader5
from flydigi.drivers.legacy_sessions import LegacyProfiles
from flydigi.mock.pad import FakePad


class SaveTests(unittest.TestCase):
    def setUp(self):
        delay = patch("flydigi.effects.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)

    def prepare(self, model, bank=0):
        self.pad = FakePad(device_type=model, slots=8)
        self.pad.active = bank
        self.port = LegacyProfiles(self.pad, self.pad.uid)
        editor = profiles.read_editor(self.port)
        self.before = editor.baseline
        mapping = editor.profile.draft()
        mapping.title = "Renamed"
        self.mapping = legacy.pack_config(mapping)
        led = lighting.LedConfig(editor.lighting.data, bank)
        led.brightness = 11
        self.lights = bytes(led.blob)
        self.commands = []
        self.after = lambda cmd: None
        send = self.pad.send

        def observe(packet, **kwargs):
            cmd = packet[3]
            self.commands.append(cmd)
            reply = send(packet, **kwargs)
            self.after(cmd)
            return reply

        self.pad.send = observe

    def change_other(self, writing_lights):
        if writing_lights:
            # An onboard recorder can change the store without touching the tag.
            if self.pad.device_type == 130:
                self.pad.macro_blobs[0][56] ^= 1
            else:
                self.pad.blobs[0][230] ^= 1
        else:
            self.pad.led_blob[lighting.OFF_BRIGHTNESS] = 7

    def save(self, writing_lights):
        change = {"lighting": self.lights} if writing_lights else {"profile": self.mapping}
        return profiles.save_editor(self.port, self.before, **change)

    def test_actual_controller_selects_replay_and_macro_policy(self):
        for model, adapter in ((128, Apex5), (130, LegacyVader5)):
            with self.subTest(model=model):
                self.prepare(model)
                with self.port.claim(Operation.EDIT) as pad:
                    self.assertIsInstance(pad, adapter)
                draft = self.before.draft()
                draft.set_macro("m1", [{"delay": 0, "key": "a", "event": 1},
                                       {"delay": 80, "key": "a", "event": 0}])
                result = profiles.save_editor(self.port, self.before, profile=legacy.pack_config(draft))
                self.assertEqual(self.commands.count(166), 1)
                self.assertEqual(self.commands.count(162), int(model == 128))
                self.assertEqual(self.commands.count(81), 2 if model == 128 else 0)
                self.assertEqual(result.macro_reapplied, model == 128)
                self.assertEqual(result.committed.draft().macro("m1"), draft.macro("m1"))

    def test_switch_after_header_refuses_first_data_packet_and_commit(self):
        for model, headers in ((128, (164, 168)), (130, (164, 168, 173))):
            for header in headers:
                with self.subTest(model=model, header=header):
                    self.prepare(model)
                    if header == 173:
                        draft = self.before.draft()
                        draft.set_macro("m1", [{"delay": 0, "key": "a", "event": 1},
                                               {"delay": 80, "key": "a", "event": 0}])
                        self.mapping = legacy.pack_config(draft)

                    def interrupt(cmd):
                        if cmd == header:
                            self.pad.active = 4

                    self.after = interrupt
                    with self.assertRaises(profiles.ProfileWriteRefused):
                        self.save(header == 168)
                    self.assertEqual(self.commands[self.commands.index(header) + 1:], [4, 161])
                    self.assertEqual(self.pad.active, 4)

    def test_controller_replacement_on_same_bank_stops_before_data(self):
        for model in (128, 130):
            for header in (164, 168):
                with self.subTest(model=model, header=header):
                    self.prepare(model)

                    def change_uid(cmd):
                        if cmd == header:
                            self.pad.uid = "12" * 13

                    self.after = change_uid
                    with self.assertRaises(profiles.ProfileWriteRefused):
                        self.save(header == 168)
                    self.assertEqual(self.commands[self.commands.index(header):], [header, 4])

    def test_unqualified_builds_keep_uninterrupted_packet_runs(self):
        for model, firmware in ((128, "7.0.4.4"), (130, "7.1.4.4")):
            with self.subTest(model=model):
                self.prepare(model)
                self.pad.versions["main"] = firmware
                self.assertTrue(self.save(False).saved)
                self.assertEqual(self.commands[self.commands.index(164) + 1], 165)

    def test_switch_during_contiguous_run_refuses_next_packet(self):
        for model in (128, 130):
            with self.subTest(model=model):
                self.prepare(model)

                def interrupt(cmd):
                    if cmd == 165:
                        self.pad.active = 4

                self.after = interrupt
                with self.assertRaises(profiles.ProfileWriteRefused):
                    self.save(False)
                self.assertEqual(self.commands[self.commands.index(164):], [164, 4, 161, 165, 4, 161])
                self.assertEqual(self.pad.active, 4)

    def test_cli_save_reviews_lighting_before_edit(self):
        for model, code in ((128, "k5"), (130, "f5")):
            with self.subTest(model=model):
                self.prepare(model)
                found = {"code": code, "uid": self.pad.uid, "device_type": model}
                streams = Context(stdout=StringIO(), stderr=StringIO())

                def changed(cmd):
                    if cmd == 167 and self.commands.count(cmd) == 1:
                        self.change_other(False)

                self.after = changed
                with patch.object(mapping.registry, "open_verified_legacy", return_value=(self.pad, found)):
                    status = mapping.main(["rename", "0", "Racer", "--save"], streams)
                self.assertEqual(status, 1)
                self.assertIn("Lighting changed", streams.stderr.getvalue())
                self.assertEqual(self.commands.count(167), 2)
                self.assertFalse(set(self.commands).intersection({164, 165, 166}))

    def test_retirement_prevents_selecting_reads_macro_followups_and_replay(self):
        for model in (128, 130):
            for retired_at in (161, 163):
                with self.subTest(model=model, retired_at=retired_at):
                    self.prepare(model)
                    self.change_other(True)

                    def check():
                        if retired_at in self.commands:
                            raise OperationCancelled("retired")

                    self.port = LegacyProfiles(self.pad, self.pad.uid, check_cancelled=check)
                    with self.assertRaises(OperationCancelled):
                        self.save(True)
                    self.assertEqual(self.commands.count(163), int(retired_at == 163))
                    self.assertLessEqual(set(self.commands), {1, 4, 161, 163})

    def test_retirement_after_dispatch_does_not_skip_verification_or_cleanup(self):
        for model in (128, 130):
            with self.subTest(model=model):
                self.prepare(model)

                def check():
                    if 165 in self.commands:
                        raise OperationCancelled("retired")

                self.port = LegacyProfiles(self.pad, self.pad.uid, check_cancelled=check)
                self.assertTrue(self.save(False).saved)
                self.assertEqual(self.commands.count(166), 1)
                self.assertEqual(self.commands.count(81), 2 if model == 128 else 0)

    def test_existing_drift_stops_before_any_stage_or_save(self):
        for model in (128, 130):
            for lights in (False, True):
                with self.subTest(model=model, lights=lights):
                    self.prepare(model)
                    self.change_other(lights)
                    with self.assertRaisesRegex(profiles.ProfileWriteRefused, "Reload"):
                        self.save(lights)
                    self.assertFalse(set(self.commands).intersection({162, 164, 165, 166, 168, 169, 173, 174}))

    def test_drift_during_stage_or_save_never_reports_success(self):
        for model in (128, 130):
            for lights in (False, True):
                for command in ((169 if lights else 165), 166):
                    with self.subTest(model=model, lights=lights, command=command):
                        self.prepare(model)

                        def interrupt(cmd):
                            if cmd == command and self.commands.count(cmd) == 1:
                                self.change_other(lights)

                        self.after = interrupt
                        with self.assertRaisesRegex(profiles.ProfileWriteRefused, "Reload"):
                            self.save(lights)
                        self.assertEqual(self.commands.count(166), int(command == 166))

    def test_success_includes_both_domains_and_exact_switch_bank(self):
        for model in (128, 130):
            for lights in (False, True):
                with self.subTest(model=model, lights=lights):
                    self.prepare(model, 6)
                    result = self.save(lights)
                    self.assertTrue(result.saved)
                    self.assertEqual((self.pad.active, self.commands.count(166)), (6, 1))
                    self.assertEqual(result.committed, profiles.read_editor(self.port).baseline)
                    self.assertEqual(result.committed.lighting, self.lights if lights else self.before.lighting)
                    self.assertEqual(result.data_version == self.before.draft().data_version, lights)
                    self.assertEqual(result.committed.draft().title,
                                     self.before.draft().title if lights else "Renamed")
                    self.assertEqual(81 in self.commands, model == 128)
                    self.assertEqual(172 in self.commands, model == 130)

    def test_no_op_save_still_rechecks_the_other_domain(self):
        for model in (128, 130):
            with self.subTest(model=model):
                self.prepare(model)
                self.change_other(False)
                with self.assertRaises(profiles.ProfileWriteRefused):
                    profiles.save_editor(self.port, self.before, profile=self.before.packed)
                self.assertNotIn(166, self.commands)

    def test_same_number_in_another_bank_or_uid_cannot_be_selected(self):
        for field, value in (("uid", "ff" * 13), ("active", 4)):
            with self.subTest(field=field):
                self.prepare(130)
                setattr(self.pad, field, value)
                with self.assertRaises(device.DeviceNotFound if field == "uid" else profiles.ProfileWriteRefused):
                    self.save(False)
                self.assertLessEqual(set(self.commands), {1, 4, 161})


if __name__ == "__main__":
    unittest.main()
