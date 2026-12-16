#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run the same external shortcut trace on every GPA6 desktop editor."""
from collections import deque
import json
import unittest

from test_apex6_gui import App, MockBusTests, ProfileModel, apex_profiles, blocks, mock, until, xmul
from test_gpa6_family import VARIANTS
from flydigi.runtime.gpa6_jobs import Read
from gui.models.lighting import LightingModel


class Gpa6SessionTests(MockBusTests):
    def test_apex_6(self):
        self.check_shortcuts(VARIANTS[0])

    def test_apex_6_pro(self):
        self.check_shortcuts(VARIANTS[1])

    def test_vader_5_pro(self):
        self.check_shortcuts(VARIANTS[2])

    def test_apex_6_phantom(self):
        self.check_shortcuts(VARIANTS[3])

    def open_editor(self, spec):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [spec]}))
        pad = mock.instance("mock:pad0")
        vader = spec["code"] == "f5"
        self.app = App()
        self.addCleanup(self.app.shutdown)
        self.app.navigation.activate()
        self.app.start()
        editor = self.app.vader5 if vader else self.app.profile
        until(lambda: editor.editable if vader else editor.canApply and self.app.lighting.canWrite)
        self.app.selection.info_timer.stop()
        self.app.selection.devices_timer.stop()
        pad.history = deque()
        return pad, editor

    def test_offline_recheck_rescans_before_verifying_a_retained_draft(self):
        pad, editor = self.open_editor(VARIANTS[1])
        owner = editor.gpa6Controller
        owner.profile.buttons.addAction()
        draft = editor.gpa6Config.freeze()
        # The bus still presents the same pad on the next inventory scan.
        self.app.devices.devicesReceived([])
        self.assertTrue(owner.verifyRequired and owner.canReload)
        self.assertFalse(owner.ready)
        scans, reads = [], []
        self.app.devices.refreshRequested.connect(lambda: scans.append(True))
        owner.requested.connect(reads.append)
        owner.checkAgain()
        self.assertEqual(scans, [True])
        self.assertFalse(reads)
        until(lambda: owner.ready and not self.app.thread.worker._pending)
        self.assertTrue(any(isinstance(job.operation, Read) for job in reads))
        self.assertTrue(owner.dirty)
        self.assertEqual(editor.gpa6Config.freeze(), draft)
        self.assertFalse({0xa2, 0xa4, 0xa7}.intersection(cmd for cmd, _ in pad.history))

    def test_same_slot_apex_reload_keeps_editor_choices(self):
        pad, editor = self.open_editor(VARIANTS[1])
        buttons, sticks, triggers = editor.gpa6Buttons, editor.gpa6Sticks, editor.gpa6Triggers
        buttons.source, buttons.layer = 7, 1
        sticks.side = triggers.side = 1
        self.app.reload()
        until(lambda: not self.app.thread.worker._pending)
        self.assertIn(0xa3, [cmd for cmd, _ in pad.history])
        self.assertTrue(editor.canApply)
        self.assertEqual((buttons.source, buttons.layer, sticks.side, triggers.side), (7, 1, 1, 1))

    def test_reentrant_selection_during_merge_retires_the_read_and_its_slot_cache(self):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [VARIANTS[1]]}))
        ctrl = mock.instance("mock:pad0")
        pad = apex_profiles.Apex6(ctrl, ctrl.uid)
        original = pad.read().freeze()
        ctrl.configs[0][5] = xmul.timing(ctrl.ram(5), double_ms=276)
        changed = pad.read().freeze()

        for return_to_same in (False, True):
            with self.subTest(return_to_same=return_to_same):
                editor = ProfileModel()
                editor.modelCode = "k6"
                editor.setSlotCount(4)
                lights = LightingModel(editor)
                lights.controller = editor.gpa6Controller
                editor.gpa6.bind_lights(lights)

                def load_original():
                    editor.clear(original.uid)
                    editor.setActive(0)
                    editor.profileLoaded(0, original, "Profile 1")

                reentered = []

                def select_another():
                    reentered.append(True)
                    editor.clear("aa" * 16)
                    if return_to_same:
                        load_original()

                load_original()
                lights.effect = 2
                self.assertTrue(editor.gpa6Controller.lightingDirty)
                self.assertFalse(editor.gpa6Controller.profileDirty)
                requests = []
                editor.gpa6Controller.requested.connect(requests.append)
                # A changed mapping can merge beside an independent draft.
                # A synchronous selection while cancelling gestures retires
                # that authority, even after returning to the same UUID/slot.
                editor.gpa6Controller.status(pad.status())
                request, = requests
                self.assertIsInstance(request.operation, Read)
                self.assertTrue(request.preserve_edits)
                editor.profileReplacing.connect(select_another)
                accepted = editor.gpa6Controller.finished(request, changed)
                self.assertEqual(reentered, [True])
                expected = original if return_to_same else None
                self.assertIsNone(editor.slots.stored(0))
                self.assertEqual(editor.reviewedSnapshot, expected)
                self.assertFalse(accepted)

    def test_reconnect_status_cannot_release_lighting_after_failed_verification(self):
        pad, editor = self.open_editor(VARIANTS[1])
        original = pad.ram(5)
        pad.configs[0][5] = xmul.timing(original, double_ms=276)
        pad.faults[0xa3] = deque(["packet_error"])
        self.app.pollProfile()
        until(lambda: not self.app.thread.worker._pending)
        self.assertTrue(editor.verifyRequired)

        # Edit before the GUI processes the reconnect status. A1 reports
        # the same slot but the draft now rules out replacing the profile.
        self.app.editing.read_the_rest(keep_edits=True)
        editor.gpa6Buttons.addAction()
        until(lambda: not self.app.thread.worker._pending)
        self.assertTrue(editor.dirty and editor.verifyRequired)
        self.assertFalse(editor.canApply)
        self.assertFalse(self.app.lighting.canWrite)

        pad.configs[0][5] = original
        self.app.pollProfile()
        until(lambda: not self.app.thread.worker._pending)
        self.assertTrue(editor.dirty and editor.canApply and self.app.lighting.canWrite)

    def test_late_edit_cannot_reauthorize_a_returned_profile_on_status_alone(self):
        pad, editor = self.open_editor(VARIANTS[1])
        editor.gpa6Buttons.addAction()
        pad.change_profile(1)
        self.app.pollProfile()
        until(lambda: not self.app.thread.worker._pending)
        self.assertFalse(editor.canApply or self.app.lighting.canWrite)

        pad.change_profile(0)
        pad.configs[0][4] = blocks.encode_lighting({
            "base": {"mode": 4, "config": {"brightness": 27, "speed": 50}}})
        self.app.editing.read_the_rest(keep_edits=False)
        self.app.lighting.effect = 2
        until(lambda: not self.app.thread.worker._pending)
        self.assertTrue(editor.dirty and self.app.lighting.dirty)
        self.assertFalse(editor.canApply)
        self.assertFalse(self.app.lighting.canWrite)
        self.app.pollProfile()
        until(lambda: not self.app.thread.worker._pending)
        self.assertTrue(editor.verifyRequired)
        self.assertFalse(editor.canApply or self.app.lighting.canWrite)

    def check_shortcuts(self, spec):
        pad, editor = self.open_editor(spec)
        vader = spec["code"] == "f5"

        def poll(*, full=False, locked=False):
            pad.history.clear()
            self.app.pollProfile()
            until(lambda: not self.app.thread.worker._pending)
            commands = [cmd for cmd, _ in pad.history]
            self.assertFalse({0x53, 0xa0, 0xa2, 0xa4, 0xa7}.intersection(commands))
            if not locked:
                self.assertIn(0xa1, commands)
            self.assertEqual(0xa3 in commands, full)

        def assert_editor(writable):
            self.assertTrue(editor.gpa6Controller.dirty)
            self.assertEqual(editor.gpa6Config.freeze(), draft)
            if vader:
                self.assertEqual(editor.editable, writable)
            else:
                self.assertEqual(editor.canApply, writable)
                self.assertEqual(self.app.lighting.canWrite, writable)

        # A lost read is not an uncertain mutation. Revoke both write targets
        # while waiting for one complete, non-selecting retry.
        pad.change_profile(2)
        pad.faults[0xa3] = deque(["packet_error"])
        poll(full=True)
        self.assertTrue(editor.gpa6Controller.verifyRequired)
        self.assertFalse(editor.editable if vader else editor.canApply or self.app.lighting.canWrite)
        poll(full=True)
        self.assertEqual(editor.gpa6Config.cfg_id, 2)
        self.assertFalse(editor.gpa6Controller.verifyRequired)
        poll()
        editor.gpa6Controller.profile.buttons.addAction()
        draft = editor.gpa6Config.freeze()
        if spec.get("firmware") in ("9.0.8.6", "7.2.2.8"):
            # Only these two builds have a qualified same-slot XMUL hint.
            mapping = pad.ram(5)
            pad.configs[2][5] = xmul.timing(mapping, double_ms=276)
            pad.faults[0xa3] = deque(["packet_error"])
            poll(full=True)
            assert_editor(False)
            self.assertTrue(editor.gpa6Controller.verifyRequired)
            pad.configs[2][5] = mapping
            poll(full=True)
            assert_editor(True)
            poll()
        for slot in (1, 1, 3):
            pad.change_profile(slot)
            poll()
            assert_editor(False)
        pad.change_profile(2)
        poll(full=True)
        assert_editor(True)
        poll()

        # The slot and XMUL checksums alone would falsely authorize this
        # return. Once a real conflict is known, stop automatic retries.
        pad.change_profile(0)
        poll()
        original = pad.configs[2][4]
        pad.configs[2][4] = blocks.encode_lighting({
            "base": {"mode": 4, "config": {"brightness": 27, "speed": 50}}})
        self.assertNotEqual(pad.configs[2][4], original)
        pad.change_profile(2)
        poll(full=True)
        assert_editor(False)
        pad.configs[2][4] = original
        poll(locked=True)
        assert_editor(False)
        self.assertTrue(editor.gpa6Controller.verifyRequired)
        editor.gpa6Controller.checkAgain()
        until(lambda: not self.app.thread.worker._pending)
        self.assertIn(0xa3, [cmd for cmd, _ in pad.history])
        self.assertFalse(editor.gpa6Controller.verifyRequired)
        assert_editor(True)
        poll()

        # A failed return verification is a manual recheck from here on.
        # A busy or faulty receiver must not prompt repeated A3 traffic.
        pad.change_profile(1)
        poll()
        pad.change_profile(2)
        pad.faults[0xa3] = deque(["packet_error"])
        poll(full=True)
        assert_editor(False)
        self.assertTrue(editor.gpa6Controller.verifyRequired)
        poll(locked=True)
        assert_editor(False)


if __name__ == "__main__":
    unittest.main()
