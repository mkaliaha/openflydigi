#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop transactions on a protocol-110 controller retaining a 1.9 profile."""
import unittest

from test_apex6_gui import QT
from tests.fake_pad import bind_worker
from test_apex6_firmware import pad_for, run_cli, vector
from flydigi import gpa6
from flydigi.drivers import apex_profiles
from flydigi.codecs.gpa6 import blocks, profile as xmul
from flydigi.codecs.gpa6.profiles import ProfileConfig
from gui.models.lighting import LightingModel
from gui.models.profile import ProfileModel
from gui.worker import DeviceWorker


class Desktop(unittest.TestCase):
    """Run real approved requests synchronously on the in-memory controller."""

    def open_pad(self, pad):
        self.pad = pad
        self.model = ProfileModel()
        self.model.modelCode = "k6"
        self.model.setSlotCount(4)
        self.lights = LightingModel()
        self.lights.controller = self.model.gpa6Controller
        self.model.gpa6.bind_lights(self.lights)
        self.model.setActive(0)
        self.model.profileLoaded(0, apex_profiles.read_config(pad).freeze(), "Profile 1")
        self.sent = []
        self.model.gpa6Controller.requested.connect(self.sent.append)
        self.worker = DeviceWorker()
        bind_worker(self.worker, pad)
        self.replies = []
        self.worker.gpa6_finished.connect(lambda *args: self.replies.append(args))

    def _commit(self, request, *, failure=None, conflict=False):
        self.assertIs(request, self.model.gpa6Controller.session.request)
        self.worker.gpa6_job(request)
        reply, = self.replies
        self.replies.clear()
        completed, observed, message, _ = reply
        self.assertIs(completed, request)
        accepted = self.model.gpa6Controller.finished(*reply)
        if failure is not None:
            self.assertIsNone(observed)
            self.assertRegex(message, failure)
            self.assertFalse(accepted)
            return
        self.assertEqual(accepted, not conflict, message)
        self.assertEqual(observed.block(5), self.pad.ram(5))
        return observed


class LightingParityTests(Desktop):
    def test_apply_and_save_match_the_cli_on_independent_controllers(self):
        for version in (19, 110):
            for save, edit in ((False, True), (True, False), (True, True)):
                with self.subTest(version=version, save=save, edit=edit):
                    cli, gui = pad_for(version), pad_for(version)
                    self.open_pad(gui)
                    model = self.lights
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
                    model.write(save)
                    request, = self.sent
                    self.assertTrue(request.operation.lighting)
                    self.assertEqual(cli.ram(4), request.candidate.block(4))
                    self._commit(request)
                    self.assertFalse(model.dirty)
                    self.assertEqual(cli.configs, gui.configs)
                    self.assertEqual(cli.stored_configs, gui.stored_configs)
                    def writes(pad):
                        return [(cmd, packet) for cmd, packet in pad.history if cmd in (0x53, 0xa4, 0xa7)]
                    self.assertEqual(writes(cli), writes(gui))
                    self.assertEqual(sum(cmd == 0xa7 for cmd, _ in writes(gui)), int(save))


class FirmwareProfileTests(Desktop):
    def setUp(self):
        self.open_pad(pad_for(110))

    def test_press_controls_follow_the_loaded_firmware(self):
        buttons = self.model.gpa6Buttons
        for sku, firmware, fixed in ((150, 0x9086, 300), (152, 0x9086, 300), (153, 0x9086, 300),
                                     (149, 0x9086, 300), (150, 0x9068, 0)):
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
        self.assertTrue(self.model.gpa6PlaybackLimits)
        triggers = self.model.gpa6Triggers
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
        triggers = self.model.gpa6Triggers
        triggers.addZone()
        triggers.stop = 180
        self.assertFalse(triggers.error)
        self.assertEqual(triggers.stop, 180)
        triggers.setCoordinate(2, 0, 64)
        self.assertIn("skips its range", triggers.error)
        self.assertEqual(triggers.nodes[2]["x"], 65)

    def test_retained_self_binding_stays_repairable_without_submitting_invalid_xmul(self):
        old = xmul.MappingConfig(vector("legacy"))
        old.set_activators("m1", [{"type": "simple", "target": "m1"}])
        self.pad.configs[0][5] = bytes(old.blob)
        self.pad.main_firmware = 0x9086
        config = apex_profiles.read_config(self.pad)
        self.model.profileLoaded(0, config.freeze(), "Profile 1")
        buttons = self.model.gpa6Buttons
        buttons.source = buttons.sourceNames.index("M2")
        buttons.addAction()
        self.assertIn("m1", self.model.gpa6Controller.mappingIssue)
        for save in (True, False):
            self.model.write(save)
            self.assertFalse(self.sent)
        buttons.source = buttons.sourceNames.index("M1")
        buttons.resetButton()
        self.assertFalse(self.model.gpa6Controller.mappingIssue)
        self.model.write(False)
        request, = self.sent
        self.assertEqual(blocks.mapping_header(request.candidate.block(5))["version"], "1.10")
        self.assertEqual(self.pad.ram(5), old.blob)

    def test_failed_migration_leaves_working_profile_and_retry_baseline_exact(self):
        self.model.write(True)
        first = self.sent.pop()
        self.assertEqual(first.candidate.block(5), vector("legacy"))
        self.assertEqual(first.baseline.block(5), vector("legacy"))
        self.assertFalse(self.model.gpa6Controller.finished(first, None))
        self.assertEqual(self.model.gpa6Config.mapping.blob, vector("legacy"))
        self.assertFalse(self.model.dirty)
        self.model.write(True)
        retry = self.sent.pop()
        self.assertEqual(retry.candidate, first.candidate)
        self.assertEqual(retry.baseline, first.baseline)
        self.assertFalse(self.model.gpa6Controller.finished(first, first.candidate))
        self.assertTrue(self.model.writing)
        observed = self._commit(retry)
        self.assertEqual(self.model.gpa6Config.mapping.blob, vector("base"))
        self.model.gpa6Mouse.active = True
        self.model.write(False)
        self.assertEqual(self.sent[-1].baseline, observed)

    def test_ack_keeps_edits_made_while_saving(self):
        self.model.write(True)
        request = self.sent.pop()
        self.model.gpa6Tilt.active = True
        observed = self._commit(request)
        self.assertTrue(self.model.gpa6Tilt.active)
        self.assertTrue(self.model.dirty)
        self.model.write(False)
        self.assertEqual(self.sent[-1].baseline, observed)
        self.assertIn("tilt_stick", ProfileConfig.thaw(self.sent[-1].candidate).mapping.mapping_features())

    def save_lighting(self, *, failure=None):
        light = blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 65, "speed": 50}}})
        self.lights.effect = 4
        self.lights.brightness = 65
        self.lights.speed = 50
        self.lights.write(True)
        request = self.sent.pop()
        self.assertEqual(request.candidate.block(4), light)
        self._commit(request, failure=failure)
        if failure is None:
            self.assertEqual(self.pad.ram(4), light)
        else:
            self.assertTrue(self.lights.dirty)

    def test_lighting_save_advances_baseline_without_overwriting_local_edits(self):
        self.model.gpa6Triggers.zoneOutput = 2
        self.save_lighting()
        self.assertTrue(self.model.dirty)
        self.assertEqual(self.model.gpa6Triggers.zoneOutput, 2)
        self.model.write(False)
        self.assertEqual(self.sent[-1].baseline.block(5), vector("base"))

    def observe_remap(self, *, conflict=False):
        self.model.gpa6Controller.status(gpa6.Protocol(self.pad).config_state())
        if self.model.gpa6Controller.verifyRequired:
            self.model.gpa6Controller.check_again()
        self._commit(self.sent.pop(), conflict=conflict)

    def test_lighting_save_requires_a_fresh_baseline_and_keeps_the_motor_draft(self):
        self.pad.main_firmware = 0x9086
        self.pad.configs[0][5] = xmul.remap(vector("legacy"), "m1", "m1")
        config = apex_profiles.read_config(self.pad)
        self.model.profileLoaded(0, config.freeze(), "Profile 1")
        self.model.gpa6Haptics.left.enabled = True
        self.model.write(True)
        self.assertEqual(self.sent[-1].candidate.block(5), config.mapping.blob)
        self.assertFalse(self.model.gpa6Controller.finished(self.sent.pop(), None))
        remap = xmul.remap(self.pad.ram(5), "m1", "a")
        self.pad.configs[0][5] = remap
        self.save_lighting(failure="changed")
        self.assertFalse(any(cmd in (0x53, 0xa7) or (cmd == 0xa4 and body[0] == 2)
                             for cmd, body in self.pad.history))
        self.assertIsNone(self.pad.transfer)
        # A refused write freezes the reviewed baseline until rechecked.
        # Once the pad returns to it, a subsequent unrelated remap may be
        # merged without discarding the motor and lighting drafts.
        self.assertTrue(self.model.gpa6Controller.verifyRequired)
        self.pad.configs[0][5] = config.mapping.blob
        self.observe_remap()
        self.assertTrue(self.model.gpa6Controller.ready)
        self.pad.configs[0][5] = remap
        self.observe_remap()
        self.assertTrue(self.lights.dirty)
        self.save_lighting()
        self.assertEqual(self.model.gpa6Config.mapping.blob, remap)
        self.assertTrue(self.model.dirty and self.model.gpa6Haptics.left.enabled)
        self.model.write(False)
        self._commit(self.sent.pop())
        self.assertEqual(self.pad.ram(5), remap)
        self.assertEqual(self.pad.ram(6)[1], 2)

    def test_lighting_save_conflicting_mapping_keeps_draft_for_review(self):
        self.pad.main_firmware = 0x9068
        self.model.profileLoaded(0, apex_profiles.read_config(self.pad).freeze(), "Profile 1")
        self.model.gpa6Triggers.zoneOutput = 2
        changed = xmul.remap(self.pad.ram(5), "m1", "a")
        self.pad.configs[0][5] = changed
        self.save_lighting(failure="changed")
        self.assertFalse(any(cmd in (0x53, 0xa4, 0xa7) for cmd, _ in self.pad.history))
        self.observe_remap(conflict=True)
        self.assertTrue(self.model.reloadRequired and self.model.dirty)
        self.assertEqual(self.model.gpa6Triggers.zoneOutput, 2)
        self.model.write(False)
        self.assertFalse(self.sent)
        self.assertEqual(self.pad.ram(5), changed)


if __name__ == "__main__":
    unittest.main()
