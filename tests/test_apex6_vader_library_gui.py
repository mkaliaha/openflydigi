#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vader library operations through the same desktop worker as device edits."""
from collections import deque
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_apex6_gui import MockBusTests, QUrl, until
from flydigi import mock
from flydigi.application import vader5_edit
from flydigi.drivers import vader5
from flydigi.storage import vader5 as backup, vader5_library


class VaderLibraryTests(MockBusTests):
    def setUp(self):
        super().setUp()
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k6"}, {"code": "f5", "dialect": "gpa6"}]}))
        data = patch.dict(os.environ, XDG_DATA_HOME=str(self.bus.parent))
        data.start()
        self.addCleanup(data.stop)
        self.pad = mock.instance("mock:pad1")
        self.pad.change_profile(1)
        self.before = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        self.launch()
        self.editor = self.app.vader5
        self.library = self.editor.library
        self.selector = "uid:" + self.pad.uid

    def wait(self):
        until(lambda: not self.editor.busy and not self.library.busy)

    def test_local_files_without_a_selected_vader(self):
        self.assertFalse(self.editor.available)
        source = self.bus.with_name("full.json")
        target = self.bus.with_name("portable.json")
        backup.export_config(source, self.before)
        self.library.importFile(QUrl.fromLocalFile(str(source)))
        self.wait()
        entry, = self.library.entries
        self.assertEqual(entry["source"], self.before.source)
        self.assertEqual(self.app.library.entries, [])
        self.library.exportFile(entry["id"], QUrl.fromLocalFile(str(target)))
        self.wait()
        self.assertEqual(vader5_library.load_config(target).blocks()[5], self.before.blocks()[5])
        self.library.exportFile(entry["id"], QUrl.fromLocalFile(str(target)))
        self.wait()
        self.assertIn("already exists", self.library.message)
        self.library.remove(entry["id"])
        self.wait()
        self.assertEqual(self.library.entries, [])
        self.assertTrue(target.is_file())

    def stale_preview(self, *, portable):
        self.app.devices.select(1)
        self.editor.reload(self.editor.revision)
        self.wait()
        source = vader5_edit.edited(self.before, {
            "lighting": {"mode": 4, "config": {"brightness": 20, "speed": 42}},
        })
        if portable:
            library = vader5_library.Library()
            entry = library.add(source, name="Game")
            path = library.path(entry)
            self.library.refresh()
            self.wait()
            self.library.restore(self.selector, 1, entry)
        else:
            path = self.bus.with_name("full.json")
            backup.export_config(path, source)
            self.editor.chooseFile(self.editor.revision, QUrl.fromLocalFile(str(path)), True)
        self.wait()
        self.assertTrue(self.editor.restoreInfo)
        self.assertEqual(self.editor.restoreProfileOnly, portable)
        self.pad.history = deque()
        path.write_bytes(b" " + path.read_bytes())
        self.editor.restore(self.editor.revision)
        self.wait()
        self.assertEqual(self.pad.ram(4), self.before.blocks()[4])
        self.assertFalse(any(c in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for c, _ in self.pad.history))
        self.assertIn("changed", self.editor.message)
        self.assertFalse(self.editor.restoreInfo)
        self.assertTrue(self.editor.editable)

    def test_replaced_full_backup_expires_the_open_preview(self):
        self.stale_preview(portable=False)

    def test_replaced_portable_entry_expires_the_open_preview(self):
        self.stale_preview(portable=True)

    def test_preview_copy_requires_the_selected_slot_and_explicit_confirmation(self):
        source = vader5_edit.edited(self.before, {
            "lighting": {"mode": 4, "config": {"brightness": 20, "speed": 42}},
            "bindings": [{"source": "m5", "activators": [{"type": "simple", "target": "a"}]}],
        })
        self.pad.configs[1].update({k: source.blocks()[k] for k in (4, 5)})
        self.app.devices.select(1)
        self.editor.reload(self.editor.revision)
        self.wait()
        self.assertTrue(self.editor.editable, self.editor.message)
        self.library.backup(self.selector, 1, "Game")
        self.wait()
        entry, = self.library.entries
        self.assertEqual(entry["name"], "Game")
        self.pad.change_profile(2)
        self.pad.global_data[5] = 15
        self.pad.maps[2][-4:] = b"dest"
        self.editor.reload(self.editor.revision)
        self.wait()
        self.assertEqual(self.editor.slot, 3)
        destination = self.editor.nativeConfig.blocks()
        self.pad.history = deque()
        self.library.restore(self.selector, 1, entry["id"])
        self.library.restore("uid:" + "f" * 32, 2, entry["id"])
        self.assertFalse(self.editor.busy)
        self.editor.setLight("mode", 1)
        self.assertTrue(self.editor.dirty)
        self.library.restore(self.selector, 2, entry["id"])
        self.assertFalse(self.editor.busy)
        self.editor.reload(self.editor.revision)
        self.wait()
        self.library.restore(self.selector, 2, entry["id"])
        self.wait()
        self.assertIn("Game", self.editor.restoreInfo)
        self.assertTrue(self.editor.restoreProfileOnly)
        self.assertEqual(self.editor.nativeConfig.blocks(), destination)
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa4, 0xa7, 0x53) for cmd, _ in self.pad.history))
        self.editor.restore(self.editor.revision)
        self.wait()
        self.assertEqual(self.pad.ram(1), destination[1])
        self.assertEqual(self.pad.ram(6), destination[6])
        self.assertEqual(self.pad.ram(4), source.blocks()[4])
        self.assertEqual(self.pad.ram(5), source.blocks()[5])
        self.assertFalse(self.editor.restoreProfileOnly)
        recovery, = (self.bus.parent / "openflydigi/vader5/recovery").glob("*.json")
        self.assertEqual(backup.load_config(recovery).blocks(), destination)
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa7, 0x53) for cmd, _ in self.pad.history))


if __name__ == "__main__":
    unittest.main()
