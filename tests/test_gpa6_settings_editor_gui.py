#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Replay the same GPA6 settings editor actions against both desktop adapters."""
from collections import deque
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_apex6_gui import App, MockBusTests, mock, until
from flydigi.application.settings import SettingChange
from flydigi.domain.settings import GLOBAL_VALUES


class Gpa6SettingsTests(MockBusTests):
    def start(self, code):
        if code == "k6":
            self.configure(["k6"], [True])
            self.launch()
            owner = self.app.settings
        else:
            self.bus.write_text(json.dumps({"hide_real": True, "devices": [
                {"kind": "pad", "code": "f5", "dialect": "gpa6"}]}))
            self.app = App()
            self.addCleanup(self.app.shutdown)
            self.app.start()
            owner = self.app.vader5
            until(lambda: owner.available)
            owner.reload(owner.revision)
            until(lambda: owner.loaded and not owner.busy)
        self.pad = mock.instance("mock:pad0")
        self.sent = []
        if code == "k6":
            owner.writeRequested.connect(lambda request: self.sent.append(request.change))
        else:
            owner.gpa6Controller.requested.connect(lambda request: self.sent.append(request.setting)
                                           if request.action == "setting" else None)
        self.editor = owner.gpa6Settings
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

    def test_apex_serializes_distinct_fields_on_verified_review(self):
        self.start("k6")
        editor = self.editor
        before = editor.values
        editor.write("sleep_time", 21)
        editor.write("quick_switch", not before["quick_switch"])
        self.assertEqual(len(self.sent), 1)
        until(lambda: not editor.pending)
        self.assertEqual([change.name for change in self.sent], ["sleep_time", "quick_switch"])
        verified = {**before, "sleep_time": 21, "quick_switch": not before["quick_switch"]}
        self.assertEqual(editor.values, verified)

        self.pad.faults[0xa0] = deque(["packet_error"])
        editor.write("sleep_time", 23)
        editor.write("quick_switch", before["quick_switch"])
        until(lambda: not editor.pending)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(editor.values, verified)

    def test_apex_coalesces_later_edits_and_retires_pending_with_target(self):
        self.start("k6")
        editor = self.editor
        before = editor.values["quick_switch"]
        editor.write("quick_switch", not before)
        self.app.settings.quickSwitch = before
        self.assertEqual(editor.pending, ["quick_switch"])
        self.assertEqual(len(self.sent), 1)
        until(lambda: not editor.pending)
        self.assertEqual([change.value for change in self.sent], [not before, before])
        self.assertEqual(editor.values["quick_switch"], before)

        editor.write("quick_switch", not before)
        self.app.settings.bind("k5", "a" * 26)
        self.assertFalse(editor.editable)
        self.assertFalse(editor.pending)
        self.assertFalse(editor.values)
        editor.write("sleep_time", 42)
        self.assertEqual(len(self.sent), 3)


if __name__ == "__main__":
    unittest.main()
