#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop transactions on a protocol-110 controller retaining a 1.9 profile."""
import unittest
from unittest.mock import Mock

from test_apex6_gui import QT
from test_apex6_firmware import pad_for, run_cli, vector
from flydigi import gpa6
from flydigi.drivers import apex_profiles
from flydigi.codecs.gpa6 import blocks, profile as xmul
from flydigi.codecs.gpa6.profiles import ProfileConfig
from gui.apex6 import Backend
from gui.jobs.reports import Apex6LightingWritten, Apex6ProfileWritten
from gui.models.lighting import LightingModel
from gui.models.profile import ProfileModel


class LightingParityTests(unittest.TestCase):
    def test_apply_and_save_match_the_cli_on_independent_controllers(self):
        for version in (19, 110):
            for save, edit in ((False, True), (True, False), (True, True)):
                with self.subTest(version=version, save=save, edit=edit):
                    cli, gui = pad_for(version), pad_for(version)
                    model = LightingModel()
                    model.setActive(0)
                    model.apex6ConfigLoaded(gui.ram(4), gui.uid, 0)
                    args = ["--experimental", "light"]
                    if edit:
                        args += ["--mode", "gradient", "--color", "0022ff", "fe4800",
                                 "--brightness", "18", "--speed", "61", "--vibration", "on"]
                        model.effect = 3
                        model.colours.setColour(0, "#0022ff")
                        model.colours.add()
                        model.colours.setColour(1, "#fe4800")
                        model.brightness = 18
                        model.speed = 61
                        model.gripSync = True
                    if save:
                        args.append("--save")
                    run_cli(cli, *args)
                    requests = []
                    model.apex6WriteRequested.connect(lambda *args: requests.append(args))
                    model.write(save)
                    request, = requests
                    self.assertEqual(cli.ram(4), request[0])
                    worker = Mock()
                    reviewed = apex_profiles.read_config(gui).freeze()
                    Backend(worker, gui).write_lighting(*request, reviewed)
                    self.assertEqual(cli.configs, gui.configs)
                    self.assertEqual(cli.stored_configs, gui.stored_configs)
                    def writes(pad):
                        return [(cmd, packet) for cmd, packet in pad.history if cmd in (0x53, 0xa4, 0xa7)]
                    self.assertEqual(writes(cli), writes(gui))
                    self.assertEqual(sum(cmd == 0xa7 for cmd, _ in writes(gui)), int(save))


class FirmwareProfileTests(unittest.TestCase):
    def setUp(self):
        self.pad = pad_for(110)
        self.model = ProfileModel()
        self.model.modelCode = "k6"
        self.model.setSlotCount(4)
        self.model.setActive(0)
        config = apex_profiles.read_config(self.pad)
        self.model.profileLoaded(0, config.freeze(), "Profile 1")
        self.sent = []
        self.model.apex6WriteRequested.connect(self.sent.append)

    def test_press_controls_follow_the_loaded_firmware(self):
        buttons = self.model.nativeButtons
        for sku, firmware, fixed in ((150, 0x9086, 300), (149, 0x9086, 0), (150, 0x9068, 0)):
            self.pad.device_type, self.pad.main_firmware = sku, firmware
            config = apex_profiles.read_config(self.pad)
            self.model.profileLoaded(0, config.freeze(), "Profile 1")
            self.assertEqual(buttons.fixedLongPress, fixed)
            buttons.longPress = 725
            self.assertEqual(self.model.dirty, not fixed)

    def test_new_zone_then_curve_on_retained_layout_uses_writable_coordinates(self):
        self.pad.main_firmware = 0x9086
        config = apex_profiles.read_config(self.pad)
        self.model.profileLoaded(0, config.freeze(), "Profile 1")
        self.assertTrue(self.model.nativePlaybackLimits)
        triggers = self.model.nativeTriggers
        triggers.addZone()
        triggers.setCoordinate(0, 0, 10)
        triggers.setCoordinate(0, 1, 64)  # Pro releases at physical zero.
        self.assertFalse(triggers.error)
        self.assertEqual(triggers.nodes[0]["y"], 64)
        triggers.setCoordinate(1, 1, 68)
        self.assertIn("never activates", triggers.error)
        self.assertEqual(triggers.nodes[1]["y"], 255)
        self.model.write(False)
        request = self.sent.pop()
        self.assertEqual(request.baseline.block(5), vector("legacy"))
        current = ProfileConfig.thaw(request.candidate).mapping
        self.assertEqual(current.response_curve("trigger", "left")["start"], (10, 64))
        self.assertEqual(current.trigger_zones("left")[-1]["start"], 64)

    def test_pro_trigger_sampling_can_hit_a_one_unit_ramp_but_not_a_jump(self):
        self.pad.main_firmware = 0x9086
        config = apex_profiles.read_config(self.pad)
        config.mapping.set_response_curve("trigger", "left", points=[(64, 0), (65, 255)])
        self.model.profileLoaded(0, config.freeze(), "Profile 1")
        triggers = self.model.nativeTriggers
        triggers.addZone()
        triggers.stop = 180
        self.assertFalse(triggers.error)
        self.assertEqual(triggers.stop, 180)
        triggers.setCoordinate(2, 0, 64)
        self.assertIn("skips its range", triggers.error)
        self.assertEqual(triggers.nodes[2]["x"], 65)

    def _commit(self, request):
        worker = Mock()
        Backend(worker, self.pad).write_profile(request)
        report, = worker.publish.call_args.args
        self.assertIsInstance(report, Apex6ProfileWritten)
        completed, observed = report.request, report.snapshot
        self.assertIs(completed, request)
        self.assertEqual(observed.block(5), self.pad.ram(5))
        self.assertTrue(self.model.apex6Written(completed, observed))
        return observed

    def test_failed_migration_leaves_working_profile_and_retry_baseline_exact(self):
        self.model.write(True)
        first = self.sent.pop()
        self.assertEqual(first.candidate.block(5), vector("legacy"))
        self.assertEqual(first.baseline.block(5), vector("legacy"))
        self.model.apex6WriteFailed(first)
        self.assertEqual(self.model.nativeConfig.mapping.blob, vector("legacy"))
        self.assertFalse(self.model.dirty)
        self.model.write(True)
        retry = self.sent.pop()
        self.assertEqual(retry.candidate, first.candidate)
        self.assertEqual(retry.baseline, first.baseline)
        self.assertFalse(self.model.apex6Written(first, first.candidate))
        self.assertTrue(self.model.writing)
        observed = self._commit(retry)
        self.assertEqual(self.model.nativeConfig.mapping.blob, vector("base"))
        self.model.nativeMouse.active = True
        self.model.write(False)
        self.assertEqual(self.sent[-1].baseline, observed)

    def test_ack_keeps_edits_made_while_saving(self):
        self.model.write(True)
        request = self.sent.pop()
        self.model.nativeTilt.active = True
        observed = self._commit(request)
        self.assertTrue(self.model.nativeTilt.active)
        self.assertTrue(self.model.dirty)
        self.model.write(False)
        self.assertEqual(self.sent[-1].baseline, observed)
        self.assertIn("tilt_stick", ProfileConfig.thaw(self.sent[-1].candidate).mapping.mapping_features())

    def save_lighting(self):
        worker = Mock()
        config = self.model.nativeConfig
        light = blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 65, "speed": 50}}})
        Backend(worker, self.pad).write_lighting(light, config.lighting, True, self.pad.uid, 0,
                                                self.model.reviewedSnapshot)
        report, = (call.args[0] for call in worker.publish.call_args_list
                   if isinstance(call.args[0], Apex6LightingWritten))
        self.model.apex6LightingWritten(report.result, report.uid)
        self.assertEqual(self.pad.ram(4), light)

    def test_lighting_save_advances_baseline_without_overwriting_local_edits(self):
        self.model.nativeTriggers.zoneOutput = 2
        self.save_lighting()
        self.assertTrue(self.model.dirty)
        self.assertEqual(self.model.nativeTriggers.zoneOutput, 2)
        self.model.write(False)
        self.assertEqual(self.sent[-1].baseline.block(5), vector("base"))

    def observe_remap(self):
        requests = []
        self.model.loadCurrentRequested.connect(requests.append)
        self.model.observeNative(gpa6.Protocol(self.pad).config_state(), lighting_dirty=False)
        request, = requests
        self.model.currentProfileLoaded(request, apex_profiles.read_config(self.pad).freeze())

    def test_lighting_save_requires_a_fresh_baseline_and_keeps_the_motor_draft(self):
        self.pad.main_firmware = 0x9086
        self.pad.configs[0][5] = xmul.remap(vector("legacy"), "m1", "m1")
        config = apex_profiles.read_config(self.pad)
        self.model.profileLoaded(0, config.freeze(), "Profile 1")
        self.model.nativeHaptics.left.enabled = True
        self.model.write(True)
        self.assertEqual(self.sent[-1].candidate.block(5), config.mapping.blob)
        self.model.apex6WriteFailed(self.sent.pop())
        remap = xmul.remap(self.pad.ram(5), "m1", "a")
        self.pad.configs[0][5] = remap
        with self.assertRaisesRegex(gpa6.ProtocolError, "changed"):
            self.save_lighting()
        self.assertFalse(any(cmd in (0x53, 0xa4, 0xa7) for cmd, _ in self.pad.history))
        self.observe_remap()
        self.save_lighting()
        self.assertEqual(self.model.nativeConfig.mapping.blob, remap)
        self.assertTrue(self.model.dirty and self.model.nativeHaptics.left.enabled)
        self.model.write(False)
        Backend(Mock(), self.pad).write_profile(self.sent.pop())
        self.assertEqual(self.pad.ram(5), remap)
        self.assertEqual(self.pad.ram(6)[1], 2)

    def test_lighting_save_conflicting_mapping_keeps_draft_for_review(self):
        self.pad.main_firmware = 0x9068
        self.model.profileLoaded(0, apex_profiles.read_config(self.pad).freeze(), "Profile 1")
        self.model.nativeTriggers.zoneOutput = 2
        changed = xmul.remap(self.pad.ram(5), "m1", "a")
        self.pad.configs[0][5] = changed
        with self.assertRaisesRegex(gpa6.ProtocolError, "changed"):
            self.save_lighting()
        self.assertFalse(any(cmd in (0x53, 0xa4, 0xa7) for cmd, _ in self.pad.history))
        self.observe_remap()
        self.assertTrue(self.model.reloadRequired and self.model.dirty)
        self.assertEqual(self.model.nativeTriggers.zoneOutput, 2)
        self.model.write(False)
        self.assertFalse(self.sent)
        self.assertEqual(self.pad.ram(5), changed)


if __name__ == "__main__":
    unittest.main()
