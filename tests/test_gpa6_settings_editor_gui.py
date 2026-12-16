#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Replay the same GPA6 settings editor actions against both desktop adapters."""
from collections import deque
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_apex6_gui import App, MockBusTests, mock, until
from flydigi.application.settings import SettingChange
from flydigi.domain.settings import GLOBAL_VALUES


class Gpa6SettingsTests(MockBusTests):
    def start(self, code):
        if code == "k6":
            self.configure(["k6"], [True])
            self.launch()
        else:
            self.bus.write_text(json.dumps({"hide_real": True, "devices": [
                {"kind": "pad", "code": "f5", "dialect": "gpa6"}]}))
            self.app = App()
            self.addCleanup(self.app.shutdown)
            self.app.start()
            owner = self.app.vader5
            until(lambda: owner.available)
            owner.gpa6Controller.reload(owner.gpa6Controller.revision)
            until(lambda: owner.gpa6Controller.loaded and not owner.busy)
        self.pad = mock.instance("mock:pad0")
        self.controller = self.app.navigation.currentGpa6
        self.sent = []
        self.jobs = []

        def observe(job):
            if job.action == "setting":
                self.jobs.append(job)
                self.sent.append(job.setting)

        self.controller.requested.connect(observe)
        self.editor = self.controller.featureProperties("device")["editor"]
        self.assertTrue(self.editor.editable)

    def exercise(self, code):
        self.start(code)
        editor = self.editor
        self.assertEqual(editor.resolutionNames, [f"{n}-bit" for n in range(8, 13)])
        self.assertEqual(editor.rateNames, ["125 Hz", "250 Hz", "500 Hz", "1000 Hz"])
        self.assertEqual(editor.sleepMax, 255)
        self.assertEqual(editor.values.keys(), GLOBAL_VALUES.keys())

        for name, value in editor.values.items():
            editor.write(name, value)
        for name, invalid in (("quick_switch", 1), ("sleep_time", False), ("sleep_time", 256),
                              ("usb_report_rate_hz", 200), ("stick_resolution", 16),
                              ("stick_debounce", True)):
            editor.write(name, invalid)
        editor.choose("usb_report_rate_hz", -1)
        editor.choose("stick_resolution", 5)
        editor.choose("quick_switch", 0)
        self.assertEqual(self.sent, [])

        for name, options in GLOBAL_VALUES.items():
            with self.subTest(field=name):
                before = editor.values
                index = 0 if options[0] != before[name] else len(options) - 1
                wanted = options[index]
                self.pad.history.clear()
                if name in ("usb_report_rate_hz", "stick_resolution"):
                    editor.choose(name, index)
                else:
                    editor.write(name, wanted)
                self.assertEqual(editor.pending, [name])
                self.assertEqual(editor.values, before)
                self.assertEqual(self.sent.pop(), SettingChange(self.pad.uid, name, wanted))
                until(lambda: not editor.pending)
                self.assertEqual(editor.values, {**before, name: wanted})
                self.assertTrue(editor.editable)
                self.assertEqual([p for cmd, p in self.pad.history if cmd == 0xa3], [b"\x01\x01"] * 2)
                self.assertEqual([cmd for cmd, _ in self.pad.history], [0xa3, 0xa0, 0xa3])
        self.assertEqual(self.sent, [])

        before = editor.values
        self.pad.faults[0xa0] = deque(["packet_error"])
        editor.write("quick_switch", not before["quick_switch"])
        until(lambda: not editor.pending)
        self.assertEqual(editor.values, before)
        self.assertEqual(len(self.sent), 1)

    def test_apex(self):
        self.exercise("k6")

    def test_vader(self):
        self.exercise("f5")

    def test_apex_settings_refresh_replaces_the_whole_review(self):
        self.refresh_review("k6")

    def test_vader_settings_refresh_replaces_the_whole_review(self):
        self.refresh_review("f5")

    def refresh_review(self, code):
        self.start(code)
        controller, editor = self.controller, self.editor
        old = editor.values["sleep_time"]
        self.pad.global_data[5] = 27
        self.app.refreshSettings()
        until(lambda: not self.app.thread.worker._pending)
        self.assertEqual(editor.values["sleep_time"], 27)
        self.assertEqual(controller.session.baseline.global_data, self.pad.ram(1))
        self.assertTrue(editor.editable)

        # The controller returns to unreviewed bytes after the refresh.
        # Never authorize an overwrite with the earlier baseline.
        self.pad.global_data[5] = old
        self.pad.history = deque()
        editor.write("sleep_time", 25)
        until(lambda: not editor.pending)
        self.assertTrue(controller.reloadRequired)
        self.assertEqual(self.pad.global_data[5], old)
        self.assertNotIn(0xa0, [cmd for cmd, _ in self.pad.history])

    def test_local_refusal_releases_only_the_unsent_request(self):
        self.start("k6")
        editor = self.editor
        before = editor.values
        with patch.object(self.controller, "submit_setting", return_value=False):
            editor.write("sleep_time", 21)
        self.assertFalse(editor.pending or self.sent)
        self.assertEqual(editor.values, before)
        editor.write("sleep_time", 25)
        until(lambda: not editor.pending)
        self.assertEqual(editor.values["sleep_time"], 25)
        self.assertEqual(len(self.sent), 1)

    def test_apex_serializes_distinct_fields_on_verified_review(self):
        self.serialized("k6")

    def test_vader_serializes_distinct_fields_on_verified_review(self):
        self.serialized("f5")

    def serialized(self, code):
        self.start(code)
        editor = self.editor
        before = editor.values
        lights = self.controller.featureProperties("lighting")["lights"]
        buttons = self.controller.featureProperties("buttons")["editor"]
        baseline = self.controller.session.baseline
        # A transient disable would cancel a number still being edited.
        editable = []
        editor.changed.connect(lambda: editable.append(editor.editable))
        editor.write("sleep_time", 21)
        self.assertIs(self.jobs[0].baseline, baseline)
        self.assertFalse(self.controller.canWriteLighting or self.controller.canWriteProfile)
        # Later edits are local. A settings completion must preserve them.
        lights.effect = 2 if lights.effect != 2 else 1
        buttons.addAction()
        editor.write("quick_switch", not before["quick_switch"])
        self.assertEqual(len(self.sent), 1)
        until(lambda: not editor.pending)
        self.assertEqual([change.name for change in self.sent], ["sleep_time", "quick_switch"])
        verified = {**before, "sleep_time": 21, "quick_switch": not before["quick_switch"]}
        self.assertEqual(editor.values, verified)
        self.assertIsNot(self.jobs[1].baseline, baseline)
        self.assertTrue(self.jobs[0].done.is_set())
        self.assertTrue(self.controller.profileDirty and self.controller.lightingDirty)
        self.assertEqual(self.controller.session.baseline.global_data, self.pad.ram(1))
        self.assertEqual(self.pad.ram(4), baseline.block(4))
        self.assertEqual(self.pad.ram(5), baseline.block(5))
        self.assertIsNone(self.app.profile.slots.stored(baseline.slot))
        self.assertTrue(editable and all(editable))

        self.pad.faults[0xa0] = deque(["packet_error"])
        editor.write("sleep_time", 23)
        editor.write("quick_switch", before["quick_switch"])
        until(lambda: not editor.pending)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(editor.values, verified)

    def test_apex_lost_rollback_with_another_field_pending(self):
        self.uncertain("k6")

    def test_vader_lost_rollback_with_another_field_pending(self):
        self.uncertain("f5")

    def uncertain(self, code):
        self.start(code)
        editor = self.editor
        before = editor.values
        self.pad.history = deque()
        self.pad.faults[0xa0] = deque(["drop", "packet_error"])
        editor.write("sleep_time", 21)
        editor.write("quick_switch", not before["quick_switch"])
        until(lambda: not self.controller.writing and not editor.pending)
        self.assertTrue(self.controller.reloadRequired)
        self.assertFalse(self.controller.settings.loaded)
        self.assertFalse(editor.editable or self.controller.canWriteLighting or self.controller.canWriteProfile)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa7)], [0xa0, 0xa0])
        self.controller.reload(self.controller.revision)
        until(lambda: editor.editable and self.controller.ready)
        self.assertEqual(editor.values, {**before, "sleep_time": 21})
        self.assertEqual(len(self.sent), 1)
        editor.write("quick_switch", not before["quick_switch"])
        until(lambda: not editor.pending)
        self.assertEqual(editor.values["quick_switch"], not before["quick_switch"])

    def test_apex_reverts_after_confirmation_and_retires_pending_with_target(self):
        self.revert_and_retire("k6")

    def test_vader_reverts_after_confirmation_and_retires_pending_with_target(self):
        self.revert_and_retire("f5")

    def revert_and_retire(self, code):
        self.start(code)
        editor = self.editor
        before = editor.values["quick_switch"]
        editor.write("quick_switch", not before)
        self.assertEqual(editor.pending, ["quick_switch"])
        self.assertEqual(len(self.sent), 1)
        until(lambda: not editor.pending)
        self.assertEqual(editor.values["quick_switch"], not before)
        editor.write("quick_switch", before)
        until(lambda: not editor.pending)
        self.assertEqual([change.value for change in self.sent], [not before, before])
        self.assertEqual(editor.values["quick_switch"], before)

        editor.write("quick_switch", not before)
        editor.write("sleep_time", 42)
        self.controller.settings.retire()
        self.assertFalse(editor.editable)
        self.assertFalse(editor.pending)
        self.assertFalse(editor.values)
        editor.write("sleep_time", 42)
        until(lambda: not self.controller.writing)
        self.assertTrue(self.jobs[-1].cancelled.is_set())
        self.assertEqual(len(self.sent), 3)


if __name__ == "__main__":
    unittest.main()
