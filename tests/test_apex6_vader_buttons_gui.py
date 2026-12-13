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
        self.buttons.removeAction()
        self.assertEqual(len(self.buttons.actionNames), 2)
        self.assertIn("leave an output held", self.buttons.playbackWarning)
        self.buttons.removeAction()
        self.assertEqual(len(self.buttons.actionNames), 1)
        self.assertEqual(self.buttons.playbackWarning, "")


if __name__ == "__main__":
    unittest.main()
