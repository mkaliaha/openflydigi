#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared local profile operations and guarded Vader desktop restores."""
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
from flydigi.domain.devices import Driver
from flydigi.drivers import apex_profiles, vader5
from flydigi.storage import apex6, vader5 as backup, vader5_library
from flydigi.runtime.library import LibraryRequest
from gui.models.library import LibraryModel
from PySide6.QtCore import QObject
from gui.worker import DeviceWorker


class LocalLibraryTests(MockBusTests):
    """Both offline endpoints use one task without borrowing the selected pad."""

    def setUp(self):
        super().setUp()
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k6"}, {"code": "f5", "dialect": "gpa6"}]}))
        apex, vader = mock.instance("mock:pad0"), mock.instance("mock:pad1")
        self.sources = (
            (apex6.Library(), apex_profiles.read_config(apex)),
            (vader5_library.Library(), vader5.read_config(vader, expected_uid=vader.uid)),
        )
        self.worker = DeviceWorker()
        self.worker.set_pad_ready(False)
        self.replies = []
        self.worker.library_finished.connect(lambda *reply: self.replies.append(reply))
        self.submissions = []
        self.worker.submitted.connect(self.submissions.append)

    def perform(self, index, action, **args):
        request = LibraryRequest((Driver.APEX6, Driver.VADER5)[index], action, **args)
        self.worker.profile_library(request)
        self.assertIsNone(self.submissions[-1].target)
        self.assertEqual(len(self.replies), 1)
        original, rows, message = self.replies.pop()
        self.assertIs(original, request)
        return rows, message

    def test_one_local_task_sorts_both_formats_and_preserves_invalid_entries(self):
        for index, (store, config) in enumerate(self.sources):
            with self.subTest(store=store.directory):
                for key, name in (("1", "Zulu"), ("2", "alpha")):
                    store.path(store.add(config, name=name)).rename(store.path(key * 32))
                store.path("3" * 32).write_bytes(b"bad")
                rows, message = self.perform(index, "list")
                self.assertEqual(message, "")
                self.assertEqual([r["label"] for r in rows], ["alpha", "Invalid package · " + "3" * 32, "Zulu"])
                self.assertIn("error", rows[1])
                self.assertIn("package", rows[0])
                rows, message = self.perform(index, "remove", entry=rows[1]["id"])
                self.assertIn("removed", message.lower())
                self.assertEqual([r["name"] for r in rows], ["alpha", "Zulu"])
                self.assertFalse(store.path("3" * 32).exists())
        self.assertEqual(len({type(job.task) for job in self.submissions}), 1)

    def test_unsupported_format_never_defaults_to_a_gpa6_store(self):
        with self.assertRaises(ValueError):
            LibraryRequest(Driver.LEGACY, "list")
        with self.assertRaises(ValueError):
            LibraryRequest(Driver.VADER5, "restore")

    def test_only_the_original_submission_can_settle_the_library(self):
        owner = QObject()
        owner.driver = Driver.APEX6
        library = LibraryModel(owner)
        sent = []
        library.requested.connect(sent.append)
        library.refresh()
        original, = sent
        for driver in (Driver.VADER5, Driver.APEX6):
            library.receive(LibraryRequest(driver, "list"), [], "unrelated")
            self.assertTrue(library.busy)
            self.assertEqual(library.message, "")
        library.receive(original, [], "ready")
        self.assertFalse(library.busy)
        self.assertEqual(library.message, "ready")
        library.receive(original, [], "late")
        self.assertEqual(library.message, "ready")

    def test_refresh_error_returns_to_the_requesting_library(self):
        for index, (store, _) in enumerate(self.sources):
            with patch.object(type(store), "list", side_effect=OSError("read failed")):
                rows, message = self.perform(index, "list")
                self.assertEqual(rows, [])
                self.assertIn("read failed", message)

    def test_wrong_format_and_unknown_actions_are_rejected_and_refresh_the_list(self):
        for index, (store, config) in enumerate(self.sources):
            with self.subTest(store=store.directory):
                entry = store.add(config, name="Keep")
                source = self.bus.with_name(f"portable-{index}.json")
                self.perform(index, "export", entry=entry, path=str(source))
                exported = source.read_bytes()
                _, message = self.perform(index, "export", entry=entry, path=str(source))
                self.assertIn("already exists", message)
                self.assertEqual(source.read_bytes(), exported)
                previous, _ = self.perform(1 - index, "list")
                rows, message = self.perform(1 - index, "import", path=str(source))
                self.assertIn("profile", message.lower())
                self.assertEqual(rows, previous)
                rows, message = self.perform(index, "unknown", entry=entry)
                self.assertIn("Unknown", message)
                self.assertEqual([r["id"] for r in rows], [entry])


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

    def test_catalog_retires_open_file_pickers_and_restore_consent_on_selection(self):
        library = self.app.library
        until(lambda: library.canBackup)
        epoch = library.epoch
        library.backup(epoch, "Original")
        until(lambda: not library.busy)
        entry, = library.entries
        number = library.reviewRestore(epoch, entry["id"])
        consent = self.app.navigation.reviewRestore(number)
        self.assertTrue(consent)

        source = self.bus.with_name("full.json")
        backup.export_config(source, self.before)
        saved = self.bus.with_name("portable.json")
        sent = []
        self.app.apexLibrary.requested.connect(sent.append)
        self.library.requested.connect(sent.append)
        for index in (1, 0):
            self.app.devices.select(index)
            self.assertNotEqual(epoch, library.epoch)
            self.assertFalse(library.validReview(number))
            self.assertFalse(self.app.navigation.validReview)
            library.importFile(epoch, QUrl.fromLocalFile(str(source)))
            library.exportFile(epoch, entry["id"], QUrl.fromLocalFile(str(saved)))
            library.remove(epoch, entry["id"])
            library.backup(epoch, "Stale")
            self.assertFalse(library.reviewRestore(epoch, entry["id"]))
            self.app.navigation.proceed(consent)
            self.assertFalse(sent)
        until(lambda: library.canBackup)
        self.assertFalse(saved.exists())
        self.assertEqual(library.entries, [entry])
        self.assertFalse(self.library.entries)

    def test_offline_file_action_cannot_follow_a_round_trip_between_formats(self):
        library = self.app.library
        self.app.devices.devicesReceived([])
        self.assertTrue(library.canChoose)
        epoch = library.epoch
        library.selectFamily(1)
        library.selectFamily(0)
        submitted = []
        self.app.apexLibrary.requested.connect(submitted.append)
        library.remove(epoch, "f" * 32)
        self.assertFalse(submitted)
        self.assertFalse(library.canBackup or library.canRestore)

    def test_local_files_without_a_selected_vader(self):
        self.assertFalse(self.editor.available)
        source = self.bus.with_name("full.json")
        target = self.bus.with_name("portable.json")
        backup.export_config(source, self.before)
        self.library.importFile(QUrl.fromLocalFile(str(source)))
        self.wait()
        entry, = self.library.entries
        self.assertEqual(entry["source"], self.before.source)
        self.assertEqual(self.app.apexLibrary.entries, [])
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
        self.editor.gpa6Controller.reload(self.editor.revision)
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
            review = self.library.reviewRestore(self.selector, 1, entry)
            self.assertTrue(self.library.validReview(review))
        else:
            path = self.bus.with_name("full.json")
            backup.export_config(path, source)
            self.editor.gpa6Controller.chooseFile(self.editor.revision, QUrl.fromLocalFile(str(path)), True)
        self.wait()
        self.assertEqual(bool(self.editor.gpa6Controller.restoreInfo), not portable)
        self.pad.history = deque()
        path.write_bytes(b" " + path.read_bytes())
        if portable:
            self.library.restore(review)
        else:
            self.editor.gpa6Controller.restore(self.editor.revision)
        self.wait()
        self.assertEqual(self.pad.ram(4), self.before.blocks()[4])
        self.assertFalse(any(c in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for c, _ in self.pad.history))
        self.assertIn("changed", self.editor.message)
        self.assertFalse(self.editor.gpa6Controller.restoreInfo)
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
        self.editor.gpa6Controller.reload(self.editor.revision)
        self.wait()
        self.assertTrue(self.editor.editable, self.editor.message)
        self.library.backup(self.selector, 1, "Game")
        self.wait()
        entry, = self.library.entries
        self.assertEqual(entry["name"], "Game")
        self.pad.change_profile(2)
        self.pad.global_data[5] = 15
        self.pad.maps[2][-4:] = b"dest"
        self.editor.gpa6Controller.reload(self.editor.revision)
        self.wait()
        self.assertEqual(self.editor.slot, 3)
        destination = self.editor.gpa6Config.blocks()
        self.pad.history = deque()
        self.assertFalse(self.library.reviewRestore(self.selector, 1, entry["id"]))
        self.assertFalse(self.library.reviewRestore("uid:" + "f" * 32, 2, entry["id"]))
        self.assertFalse(self.editor.busy)
        self.editor.gpa6.lights.effect = 1
        self.assertTrue(self.editor.dirty)
        self.assertFalse(self.library.reviewRestore(self.selector, 2, entry["id"]))
        self.assertFalse(self.editor.busy)
        self.editor.gpa6Controller.reload(self.editor.revision)
        self.wait()
        catalog = self.app.library
        review = catalog.reviewRestore(catalog.epoch, entry["id"])
        consent = self.app.navigation.reviewRestore(review)
        self.assertTrue(consent)
        self.assertTrue(catalog.validReview(review))
        self.assertEqual(self.editor.gpa6Config.blocks(), destination)
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa4, 0xa7, 0x53) for cmd, _ in self.pad.history))
        self.app.navigation.proceed(consent)
        self.wait()
        self.assertEqual(self.pad.ram(1), destination[1])
        self.assertEqual(self.pad.ram(6), destination[6])
        self.assertEqual(self.pad.ram(4), source.blocks()[4])
        self.assertEqual(self.pad.ram(5), source.blocks()[5])
        self.assertFalse(catalog.validReview(review))
        recovery, = (self.bus.parent / "openflydigi/vader5/recovery").glob("*.json")
        self.assertEqual(backup.load_config(recovery).blocks(), destination)
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa7, 0x53) for cmd, _ in self.pad.history))


if __name__ == "__main__":
    unittest.main()
