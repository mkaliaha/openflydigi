#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vader 7.2.2.8 playback limits in the shared desktop button editor."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_apex6_gui import MockBusTests, QUrl, until
from flydigi import gpa6_config, gpa6_profile, mock, vader5_backup as backup, vader5_library


class VaderButtonTests(MockBusTests):
    def setUp(self):
        super().setUp()
        data = patch.dict(os.environ, XDG_DATA_HOME=str(self.bus.parent))
        data.start()
        self.addCleanup(data.stop)
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k6"}, {"code": "f5", "dialect": "gpa6"}]}))
        self.pad = mock.instance("mock:pad1")
        self.pad.configs[0][5] = gpa6_profile.timing(self.pad.ram(5), long_ms=725)
        self.launch()
        self.assertEqual(self.app.profile.nativeButtons.fixedLongPress, 0)
        self.editor = self.app.vader5
        self.app.devices.select(1)
        self.editor.reload(self.editor.revision)
        until(lambda: not self.editor.busy)
        self.assertTrue(self.editor.editable, self.editor.message)
        self.buttons = self.editor.buttons
        self.buttons.source = self.buttons.sourceNames.index("C")

    def test_stuck_outputs_refused_in_either_edit_order(self):
        b = self.buttons
        b.layer = 1
        b.createLayer()
        b.layer = 0
        for output, activators in (("Turbo button", ("On press", "On release", "Single press")),
                                   ("Hold Shift layer", ("On release", "Single press"))):
            for when in activators:
                with self.subTest(output=output, when=when):
                    b.addAction()
                    b.activator = b.activatorNames.index(when)
                    before = self.editor.nativeConfig.blocks()
                    b.target = b.targetNames.index(output)
                    self.assertIn("after release", b.error)
                    self.assertEqual(self.editor.nativeConfig.blocks(), before)
                    self.assertEqual(b.target, 0)
                    b.activator = 0
                    b.target = b.targetNames.index(output)
                    before = self.editor.nativeConfig.blocks()
                    b.activator = b.activatorNames.index(when)
                    self.assertIn("after release", b.error)
                    self.assertEqual(self.editor.nativeConfig.blocks(), before)
                    self.assertEqual(b.activator, 0)
                    b.resetButton()

    def test_shift_destination_requires_an_existing_shift_layer_and_base_source(self):
        b = self.buttons
        b.addAction()
        for label in ("Hold Shift layer", "Toggle Shift layer"):
            b.target = b.targetNames.index(label)
            self.assertIn("Create a Shift layer", b.error)
            self.assertEqual(b.target, 0)
        b.layer = 2
        b.createLayer()
        b.addAction()
        b.target = b.targetNames.index("Hold Shift layer")
        self.assertIn("Base", b.error)
        self.assertEqual(b.target, 0)
        b.layer = 0
        b.target = b.targetNames.index("Toggle Shift layer")
        self.assertEqual(b.field(0)["choices"], ["Shift 1", "Shift 2"])
        b.setField(0, 1)
        self.assertEqual(self.editor.nativeConfig.mapping.activators("c")[0]["target"]["layer_id"], 2)

    def test_pulse_warning_tracks_macro_draft_and_commit(self):
        m, b = self.editor.macros, self.buttons
        m.create(7)
        b.addAction()
        b.target = b.targetNames.index("Macro")
        b.activator = b.activatorNames.index("On press")
        self.assertFalse(m.playbackWarning or b.playbackWarning)
        m.mode = 1  # loop while held and stop immediately
        m.delay = 19
        self.assertIn("before the first", m.playbackWarning)
        self.assertFalse(b.playbackWarning)
        m.commit()
        self.assertIn("19 ms", b.playbackWarning)
        b.activator = b.activatorNames.index("While held")
        self.assertFalse(m.playbackWarning or b.playbackWarning)

    def test_stick_release_at_nonzero_position_stays_a_repairable_draft(self):
        m = self.editor.macros
        m.create(7)
        for step in (0, 1):
            m.step = step
            m.target = m.targetNames.index("Left stick")
            m.setField(0, 127)
        self.assertFalse(m.canCommit)
        self.assertIn("Release centres", m.validation)
        self.assertIn("Release centres", m.playbackWarning)
        m.setField(0, 0)
        self.assertTrue(m.canCommit)
        m.event = 0  # centred Press also releases
        self.assertTrue(m.canCommit)
        self.assertFalse(m.playbackWarning)

    def test_exact_legacy_fields_labels_and_repair(self):
        mapping = self.editor.nativeConfig.mapping.copy()
        keyboard = dict(type="btn_keyboard", key_id=255, modifier=0)
        turbo = dict(type="turbo_gamepad", button_id="x", turbo_interval_10ms=6554)
        mapping.set_activators("c", [dict(type="simple", target=t) for t in (keyboard, turbo, "m5", "m6")])
        self.pad.configs[0][5] = bytes(mapping.blob)
        self.editor.reload(self.editor.revision)
        until(lambda: not self.editor.busy)
        b = self.buttons
        b.source = b.sourceNames.index("C")
        self.assertEqual([f["value"] for f in b.fields], [255, 0])
        self.assertIn("modifier", b.field(0)["warning"])
        self.assertEqual(b.field(0)["maximum"], 254)
        self.assertEqual(b.field(1)["minimum"], 1)
        b.action = 1
        self.assertEqual(b.field(1)["value"], 65540)
        self.assertIn("65530", b.field(1)["warning"])
        b.setField(1, 65535)
        self.assertTrue(b.error)
        for index, name in ((2, "M5"), (3, "M6")):
            b.action = index
            self.assertIn(name, b.actionNames[index])
            self.assertEqual(b.field(0)["storedLabel"], name)
            self.assertNotIn(name, b.field(0)["choices"])
            self.assertIn(name, b.field(0)["warning"])
        self.assertFalse(self.editor.dirty)
        self.assertEqual(mapping.blob, self.editor.nativeConfig.mapping.blob)
        for index, field, value in ((0, 1, 2), (1, 1, 65530), (2, 0, 0), (3, 0, 1)):
            b.action = index
            b.setField(field, value)
            self.assertFalse(b.field(field)["warning"])
        self.assertFalse(self.editor.mappingIssue)
        self.assertEqual([a["target"] for a in self.editor.nativeConfig.mapping.activators("c")], [
            dict(keyboard, modifier=2), dict(turbo, turbo_interval_10ms=6553),
            dict(type="btn_gamepad", id="a"), dict(type="btn_gamepad", id="b")])

    def test_key_defaults_and_consumer_id_choices_in_all_target_editors(self):
        self.buttons.addAction()
        self.editor.triggers.addZone()
        self.editor.sticks.addZone()
        self.editor.macros.create(0)
        for editor in (self.buttons, self.editor.triggers, self.editor.sticks, self.editor.macros):
            with self.subTest(editor=editor):
                editor.target = editor.targetNames.index("Keyboard key")
                self.assertEqual([f["value"] for f in editor.fields], [4, 0])
                editor.setField(1, 2)
                editor.setField(0, 0)
                self.assertEqual([f["value"] for f in editor.fields], [0, 2])
                editor.target = editor.targetNames.index("Consumer key")
                self.assertEqual(editor.fields[0]["choices"], [str(i) for i in (*range(13), *range(100, 113))])
                editor.setField(0, 13)
                self.assertEqual(editor.fields[0]["value"], 100)

    def test_zero_time_recording_is_warned_and_editable(self):
        macros = self.editor.macros
        steps = [dict(key=key, event=event, delay=0) for event in (1, 0) for key in ("a", "x")]
        self.assertTrue(macros.recorded(0, 0, steps))
        self.assertTrue(macros.canCommit)
        self.assertIn("same time", macros.playbackWarning)
        self.assertEqual(macros.duration, 0)
        macros.step = 2
        macros.delay = 1
        self.assertFalse(macros.playbackWarning)
        macros.commit()
        self.assertEqual(self.editor.nativeConfig.mapping.macro(0)["steps"][2]["delay"], 1)

    def test_long_press_is_fixed_and_double_press_preserves_the_stored_value(self):
        self.assertEqual(self.buttons.fixedLongPress, 300)
        self.assertEqual(self.buttons.longPress, 725)
        self.buttons.longPress = 120
        self.assertFalse(self.editor.dirty)
        self.buttons.doublePress = 170
        self.editor.writeProfile(self.editor.revision, False)
        until(lambda: not self.editor.busy)
        header = gpa6_config.mapping_header(self.pad.ram(5))
        self.assertEqual((header["long_press_ms"], header["double_press_ms"]), (725, 170))

    def test_repeated_timed_actions_refused_without_losing_the_existing_chord(self):
        buttons = self.buttons
        for kind in ("Toggle", "Long press", "Single press", "Double press"):
            buttons.addAction()
            buttons.activator = buttons.activatorNames.index(kind)
            buttons.addAction()
            buttons.setField(0, 1)
            before = self.editor.nativeConfig.blocks()
            buttons.activator = buttons.activatorNames.index(kind)
            self.assertIn("only one", buttons.error)
            self.assertEqual(buttons.activator, 0)
            self.assertEqual(self.editor.nativeConfig.blocks(), before)
            buttons.resetButton()
            self.assertEqual(buttons.error, "")

    def test_full_and_library_restore_warn_and_allow_incremental_repair(self):
        saved = self.editor.nativeConfig.copy()
        saved.upgrade_mapping()
        saved.mapping.set_activators("c", [{"type": "toggle", "target": key} for key in "abx"])
        path = self.bus.with_name("backup.json")
        backup.export_config(path, saved)
        self.editor.chooseFile(self.editor.revision, QUrl.fromLocalFile(str(path)), True)
        until(lambda: not self.editor.busy)
        self.assertIn("leave an output held", self.editor.restoreInfo)
        self.editor.cancelRestore()
        entry = vader5_library.Library().add(saved)
        self.editor.library.refresh()
        until(lambda: not self.editor.library.busy)
        self.editor.library.restore("uid:" + self.pad.uid, 0, entry)
        until(lambda: not self.editor.busy)
        self.assertIn("leave an output held", self.editor.restoreInfo)
        self.editor.restore(self.editor.revision)
        until(lambda: not self.editor.busy)
        self.buttons.source = self.buttons.sourceNames.index("C")
        self.assertEqual(len(self.buttons.actionNames), 3)
        before = self.editor.nativeConfig.blocks()
        self.buttons.target = self.buttons.targetNames.index("Keyboard key")
        self.assertIn("only one", self.buttons.error)
        self.assertEqual(self.editor.nativeConfig.blocks(), before)
        self.buttons.removeAction()
        self.assertEqual(len(self.buttons.actionNames), 2)
        self.assertIn("leave an output held", self.buttons.playbackWarning)
        self.buttons.removeAction()
        self.assertEqual(len(self.buttons.actionNames), 1)
        self.assertEqual(self.buttons.playbackWarning, "")


if __name__ == "__main__":
    unittest.main()
