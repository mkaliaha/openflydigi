#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Command 166 saves both domains on either legacy controller."""
from io import StringIO
from itertools import permutations
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import device, factory_config, lighting
from flydigi.application import legacy_profiles as profiles
from flydigi.cli import mapping
from flydigi.cli.common import Context
from flydigi.codecs import legacy
from flydigi.domain.devices import Operation, OperationCancelled
from flydigi.domain.models import APEX5_SKUS, VADER5_SKUS
from flydigi.drivers import legacy_profiles as packets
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

    def test_cli_rename_keeps_complete_utf16_characters(self):
        for model in (128, 130):
            self.prepare(model)
            for title, expected in (("123456789🚗", "123456789"), ("12345678🚗", "12345678🚗")):
                with self.subTest(model=model, title=title), patch.object(mapping.registry, "open_pad",
                                                                        return_value=self.pad):
                    streams = Context(stdout=StringIO(), stderr=StringIO())
                    self.assertEqual(mapping.main(["rename", "0", title, "--save"], streams), 0)
                    self.assertEqual(legacy.MappingConfig(self.pad.saved[0]).title, expected)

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


class BackupTests(unittest.TestCase):
    def setUp(self):
        delay = patch("flydigi.effects.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "profile.bin"
        self.pad = FakePad(device_type=130, slots=8)
        self.populate(self.pad, "m1")
        source = FakePad(device_type=130)
        self.populate(source, "m2")
        self.packed = bytes(source.blobs[0] + source.macro_blobs[0])
        self.path.write_bytes(self.packed)

    @staticmethod
    def populate(pad, key):
        config = legacy.MappingConfig(pad.blobs[0], 0, legacy.MacroStore(pad.macro_blobs[0]))
        config.set_macro(key, mapping.parse_steps(["press:a", "wait:80", "release:a"]))
        pad.blobs[0][:] = config.blob
        pad.macro_blobs[0][:] = config.macro_page

    def cli(self, action, *options, answer="", interrupt=None):
        context = Context(stdin=StringIO(answer), stdout=StringIO(), stderr=StringIO())
        if interrupt:
            prompt = context.prompt

            def confirm(message):
                interrupt()
                return prompt(message)

            context.prompt = confirm
        with patch.object(mapping.registry, "open_pad", return_value=self.pad), \
                patch.object(self.pad, "send", wraps=self.pad.send) as send:
            status = mapping.main([action, "0", str(self.path), *options], context)
        self.trace = [call.args[0][3] for call in send.call_args_list]
        self.output = context.stdout.getvalue()
        self.error = context.stderr.getvalue()
        return status

    def test_packed_backup_matches_desktop_and_raw_warns_without_erasing_recordings(self):
        live = bytes(self.pad.macro_blobs[0])
        self.assertEqual(self.cli("backup", "--packed"), 0)
        self.assertEqual(self.path.read_bytes(), bytes(self.pad.blobs[0]) + live)
        self.assertEqual(self.cli("backup"), 0)
        self.assertIn("--packed", self.error)
        self.assertEqual(self.path.read_bytes(), self.pad.blobs[0])
        self.path.write_bytes(self.packed[:840])
        self.assertEqual(self.cli("restore", "--save"), 0)
        self.assertIn("keep", self.error.lower())
        self.assertIn("binding", self.error.lower())
        self.assertEqual(self.pad.saved_macros[0], live)
        self.assertNotIn(174, self.trace)

    def test_apex5_profiles_transfer_between_known_and_unlisted_editions(self):
        for source, target in permutations((*APEX5_SKUS, 201, 202), 2):
            with self.subTest(source=source, target=target):
                self.pad = FakePad(device_type=source, usb_product=0x2501)
                profile = legacy.MappingConfig(self.pad.blobs[0], 0)
                profile.title = "Shared"
                self.pad.blobs[0][:] = profile.blob
                self.assertEqual(self.cli("backup", "--packed"), 0, self.error)
                self.pad = FakePad(device_type=target, usb_product=0x2501, uid="cc" * 13)
                self.assertEqual(self.cli("restore", "--save"), 0, self.error)
                self.assertEqual(legacy.MappingConfig(self.pad.saved[0], 0).title, "Shared")
                self.assertEqual(self.pad.device_type, target)

    def test_legacy_vader_editions_share_packed_profiles_and_recordings(self):
        for source, target in permutations((*VADER5_SKUS, 201), 2):
            with self.subTest(source=source, target=target):
                self.pad = FakePad(device_type=source, usb_product=0x2401)
                self.populate(self.pad, "m2")
                self.assertEqual(self.cli("backup", "--packed"), 0, self.error)
                original = self.path.read_bytes()
                self.pad = FakePad(device_type=target, usb_product=0x2401, uid="cc" * 13)
                self.assertEqual(self.cli("restore", "--replace-macros", "--save"), 0, self.error)
                self.assertEqual(self.pad.saved_macros[0], original[840:])
                self.assertEqual(self.pad.device_type, target)

    def test_existing_raw_restore_accepts_input_streams(self):
        source, writer = os.pipe()
        with os.fdopen(source, "rb"):
            self.path = Path(f"/proc/self/fd/{source}")
            with os.fdopen(writer, "wb") as stream:
                stream.write(self.packed[:840])
            self.assertEqual(self.cli("restore"), 0)
            self.assertNotIn(174, self.trace)

    def test_packed_restore_reviews_destination_and_requires_explicit_approval(self):
        self.assertNotEqual(self.cli("restore", "--save", answer="no\n"), 0)
        self.assertFalse(set(self.trace) & {164, 165, 166, 173, 174})
        for token in (self.pad.uid, "m1", "m2", "replace"):
            self.assertIn(token, self.output.lower())
        self.assertEqual(self.cli("restore", answer="replace\n"), 0)
        self.assertIn(174, self.trace)
        self.assertNotIn(166, self.trace)
        self.assertEqual(self.pad.macro_blobs[0], self.packed[840:])

    def test_scripted_restore_keeps_target_metadata_and_supports_the_sdk_size(self):
        for size in (2460, 2500):
            with self.subTest(size=size):
                self.pad = FakePad(device_type=130)
                self.pad.macro_blobs[0][:2] = b"\x00\x01"
                self.pad.macro_blobs[0][-4:] = b"live"
                self.path.write_bytes(self.packed[:840] + b"\xff\xff" + self.packed[842:size])
                self.assertEqual(self.cli("restore", "--replace-macros", "--save"), 0)
                self.assertEqual(self.trace.count(166), 1)
                self.assertEqual(self.pad.saved_macros[0], self.packed[840:-4] + b"live")

    def test_review_expires_on_source_identity_bank_recording_or_lighting_drift(self):
        for drift in ("file", "uid", "bank", "recording", "lighting"):
            with self.subTest(drift=drift):
                self.pad = FakePad(device_type=130, slots=8)
                self.path.write_bytes(self.packed)

                def change():
                    if drift == "file":
                        self.path.write_bytes(self.packed[:840])
                    elif drift == "uid":
                        self.pad.uid = "ff" * 13
                    elif drift == "bank":
                        self.pad.active = 4
                    elif drift == "recording":
                        self.pad.macro_blobs[0][56] ^= 1
                    else:
                        self.pad.led_blob[lighting.OFF_BRIGHTNESS] ^= 1

                self.assertEqual(self.cli("restore", "--save", answer="replace\n", interrupt=change), 1)
                self.assertIn("replace", self.output.lower())
                self.assertFalse(set(self.trace) & {164, 165, 166, 173, 174})

    def test_incompatible_source_is_never_dispatched(self):
        for source in (self.packed[:840], self.packed[:-1], self.packed + b"x",
                       self.packed[:842] + b"xx" + self.packed[844:]):
            with self.subTest(size=len(source)):
                self.path.write_bytes(source)
                self.assertEqual(self.cli("restore", "--replace-macros"), 1)
                self.assertLessEqual(set(self.trace), {1, 4})
        self.pad.macro_blobs[0] = self.pad.macro_blobs[0][:1620]
        self.path.write_bytes(self.packed)
        self.assertEqual(self.cli("restore", "--replace-macros"), 1)
        self.assertIn("larger macro store", self.error)
        self.assertFalse(set(self.trace) & {164, 165, 166, 173, 174})

    def test_packed_transfers_refuse_an_unrequested_bank_after_the_selecting_read(self):
        for action, option in (("backup", "--packed"), ("restore", "--replace-macros")):
            with self.subTest(action=action):
                self.pad = FakePad(device_type=130, slots=8)
                self.path.write_bytes(self.packed)
                send = self.pad.send

                def switch_after_read(frame, **kwargs):
                    result = send(frame, **kwargs)
                    if frame[3] == 172:
                        self.pad.active = 4
                    return result

                self.pad.send = switch_after_read
                self.assertEqual(self.cli(action, option), 1)
                self.assertEqual(self.path.read_bytes(), self.packed)
                self.assertFalse(set(self.trace) & {164, 165, 166, 173, 174})

    def test_inline_layout_never_claims_to_capture_unattached_vader_recordings(self):
        self.pad = FakePad()
        self.assertEqual(self.cli("backup", "--packed"), 0)
        self.assertEqual(self.path.read_bytes(), bytes(self.pad.blobs[0]))
        self.assertFalse(self.error)
        self.pad = FakePad(device_type=130, proto=0x0301)
        self.path.write_bytes(b"previous")
        self.assertEqual(self.cli("backup", "--packed"), 1)
        self.assertEqual(self.path.read_bytes(), b"previous")
        self.assertIn("v3.1", self.error)
        self.assertEqual(self.cli("backup"), 0)
        self.assertIn("v3.1", self.error)
        self.assertEqual(self.cli("restore"), 0)
        self.assertIn("v3.1", self.error)
        self.assertFalse(set(self.trace) & {172, 173, 174})

    def test_mixed_vader_macro_commands_explain_which_recordings_they_access(self):
        # 56a49f966 allowed restoring an Apex backup onto a recorded Vader
        # slot by length. Replay its profile-only write with the captured
        # Apex factory profile. The 7.1.5.4 handler can still play M1 here.
        original = packets.select_and_read(self.pad, 0)
        inline = legacy.MappingConfig(factory_config.for_slot(0, "k5"), 0)
        packets.write_config(self.pad, 0, inline, old=original)
        self.assertTrue(packets.apply_config(self.pad, 0))
        self.assertTrue(packets.save_config(self.pad, packets.next_data_version(inline.data_version)))
        for line in ("show 0", "macros 0", "macro-set 0 m1 press:x wait:80 release:x --save",
                     "macro-clear 0 m1 --save", "set 0 m1 x --save", "clear 0 m1 --save"):
            streams = Context(stdout=StringIO(), stderr=StringIO())
            with self.subTest(line=line), patch.object(mapping.registry, "open_pad", return_value=self.pad):
                self.assertEqual(mapping.main(line.split(), streams), 0)
                self.assertIn("inline", streams.stderr.getvalue())
                self.assertIn("still play", streams.stderr.getvalue())
                if line == "macros 0":
                    self.assertIn("no inline macros", streams.stdout.getvalue())
                self.assertEqual(self.pad.saved_macros[0], original.macro_page)


if __name__ == "__main__":
    unittest.main()
