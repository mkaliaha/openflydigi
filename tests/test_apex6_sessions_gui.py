#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Real editor projections with controlled, hardware-free completions."""
from collections import deque
import os
from pathlib import Path
import sys
import tempfile
from threading import Event, get_ident
from time import monotonic
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QObject, QStandardPaths, QUrl, Signal
    from PySide6.QtGui import QImage
except ImportError:
    print("PySide6 not installed -- skipping model tests")
    sys.exit(0)

from test_apex6_gui import MockBusTests, mock, until
from flydigi import registry
from flydigi.domain.devices import Driver
from flydigi.domain.sessions import EditSession
from flydigi.drivers import apex_profiles, vader5
from tests.fake_pad import FakePad, editor_snapshot
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from flydigi.storage import legacy_profiles
from gui.models.profile import ProfileModel
from gui.models.screen import ScreenModel
from gui.models.vader5 import Vader5Model


class ScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_teardown_owns_previews_on_both_sides_of_queued_delivery(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
                QStandardPaths, "writableLocation", return_value=folder):
            path = Path(folder, "input.png")
            source = QImage(10, 10, QImage.Format_RGB888)
            source.fill(0x204080)
            self.assertTrue(source.save(str(path)))
            for delivered in (False, True):
                with self.subTest(delivered=delivered):
                    model = ScreenModel()
                    self.assertTrue(model.open(QUrl.fromLocalFile(str(path))))
                    self.assertTrue(model.encoder.current.wait(5000))
                    previews = list(path.parent.glob("screen-preview-*.png"))
                    self.assertEqual(len(previews), 1)
                    if delivered:
                        self.app.processEvents()
                        self.assertTrue(model.previewSource)
                    else:
                        self.assertFalse(model.previewSource)
                    # Destruction can overtake a worker's queued result. No
                    # event pump is guaranteed after aboutToQuit, either.
                    model.deleteLater()
                    self.app.sendPostedEvents(model, QEvent.Type.DeferredDelete)
                    self.assertFalse(previews[0].exists())


class LegacyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.editor = ProfileModel()
        self.editor.setSlotCount(4)
        self.editor.clear("A")
        self.editor.setActive(0)
        self.original = bytes(FakePad().blobs[0])
        self.editor.profileLoaded(0, self.original, "")
        self.addCleanup(self.editor.closeFiles)
        self.errors = []
        self.editor.restoreFailed.connect(self.errors.append)

    def wait(self):
        end = monotonic() + 3
        while self.editor.fileBusy and monotonic() < end:
            self.app.processEvents()
        self.assertFalse(self.editor.fileBusy)

    def vader(self):
        pad = FakePad(device_type=130)
        self.original = bytes(pad.blobs[0]) + bytes(pad.macro_blobs[0])
        self.editor.modelCode = "f5"
        self.editor.profileLoaded(0, self.original, "")

    def test_verified_padding_updates_both_drafts_without_erasing_later_edits(self):
        from flydigi.application.legacy_profiles import WriteResult

        requests = []
        self.editor.writeRequested.connect(requests.append)
        for later in (False, True):
            with self.subTest(later=later):
                self.vader()
                self.editor.title = "Submitted"
                self.editor.write(False)
                request = requests.pop()
                if later:
                    self.editor.title = "Later"
                verified = request.blob[:-4] + b"tail"
                self.editor.finishWrite(request, WriteResult(1, verified=verified))
                self.assertEqual(self.editor.dirty, later)
                self.assertTrue(self.editor.saveNeeded)
                self.assertEqual(self.editor.config.macro_page[-4:], b"tail")
                self.assertEqual(self.editor.slots.stored(0), verified)
                if later:
                    self.assertEqual(self.editor.title, "Later")
                    self.editor.title = "Submitted"
                    self.assertFalse(self.editor.dirty)

    def review(self, path):
        self.editor.restore(str(path))
        self.wait()
        self.assertGreater(self.editor.macroReviewId, 0)
        return self.editor.macroReviewId

    def test_raw_import_review_is_one_shot_even_for_identical_files(self):
        self.vader()
        self.editor.title = "Local"
        written = []
        self.editor.writeRequested.connect(written.append)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "profile.bin")
            path.write_bytes(self.original[:840])
            cancelled = self.review(path)
            self.editor.cancelMacroImport(cancelled)
            current = self.review(path)
            self.assertNotEqual(cancelled, current)
            self.editor.resolveMacroImport(cancelled, "clear")
            self.editor.cancelMacroImport(cancelled)
            self.editor.resolveMacroImport(current, "")
            self.editor.write(True)
            self.assertEqual(self.editor.macroReviewId, current)
            self.assertEqual(self.editor.title, "Local")
            self.editor.resolveMacroImport(current, "keep")
            self.editor.resolveMacroImport(current, "clear")
            self.wait()
        self.assertFalse(self.editor.macroReviewId or self.editor.dirty)
        self.assertEqual(self.editor.config.macro_page, self.original[840:])
        self.assertEqual(written, [])

    def test_replaced_raw_backup_must_be_reviewed_again(self):
        self.vader()
        self.editor.title = "Local"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "profile.bin")
            path.write_bytes(self.original[:840])
            review = self.review(path)
            path.write_bytes(self.original[:839] + bytes([self.original[839] ^ 1]))
            self.editor.resolveMacroImport(review, "clear")
            self.wait()
            self.assertEqual(self.editor.title, "Local")
            self.assertIn("changed", self.errors[-1])
            self.assertFalse(self.editor.macroReviewId)

    def test_raw_import_expires_on_edit_revert_reload_or_disconnect(self):
        self.vader()
        with patch.object(legacy_profiles, "load", return_value=self.original[:840]):
            title = self.editor.title
            review = self.review("path")
            self.editor.title = "Later"
            self.editor.title = title
            self.assertFalse(self.editor.macroReviewId)
            self.editor.resolveMacroImport(review, "clear")
            review = self.review("path")
            self.editor.forget()
            self.editor.currentProfileLoaded(self.editor._current_read, editor_snapshot(self.original, uid="A"))
            self.assertFalse(self.editor.macroReviewId)
            self.editor.resolveMacroImport(review, "clear")
            review = self.review("path")
            self.editor.cancelSelection()
            self.assertFalse(self.editor.macroReviewId)
            self.editor.resolveMacroImport(review, "clear")
        self.assertFalse(self.editor.fileBusy or self.editor.dirty)

    def test_confirmation_does_not_authorize_overwriting_a_later_edit(self):
        self.vader()
        release = Event()
        raw = self.original[:840]
        with patch.object(legacy_profiles, "load", return_value=raw):
            review = self.review("path")
        with patch.object(legacy_profiles, "load", lambda _: release.wait(2) and raw):
            self.editor.resolveMacroImport(review, "keep")
            self.assertTrue(self.editor.fileBusy)
            self.editor.title = "Later"
            release.set()
            self.wait()
        self.assertEqual(self.editor.title, "Later")
        self.assertIn("Newer edits", self.errors[-1])

    def test_failed_ordinary_reload_keeps_legacy_draft(self):
        self.editor.title = "Important"
        self.editor.forget()
        self.editor.currentProfileLoaded(self.editor._current_read, None)
        self.assertEqual(self.editor.title, "Important")
        self.assertTrue(self.editor.reloadRequired and self.editor.dirty)
        self.assertFalse(self.editor.canApply)
        self.editor.forget()
        self.editor.currentProfileLoaded(self.editor._current_read, editor_snapshot(self.original, uid="A"))
        self.assertFalse(self.editor.reloadRequired or self.editor.dirty)

    def test_later_edit_invalidates_reviewed_legacy_reload(self):
        self.editor.title = "Reviewed"
        self.editor.forget()
        self.editor.title = "Later"
        self.editor.currentProfileLoaded(self.editor._current_read, editor_snapshot(self.original, uid="A"))
        self.assertEqual(self.editor.title, "Later")
        self.assertTrue(self.editor.dirty and self.editor.reloadRequired)

    def test_backup_runs_off_thread_and_publishes_reviewed_bytes_only(self):
        owner = get_ident()
        workers, deliveries = [], []
        self.editor.filesChanged.connect(lambda: deliveries.append(get_ident()))
        export = legacy_profiles.export

        def save(path, data):
            workers.append(get_ident())
            export(path, data)

        with tempfile.TemporaryDirectory() as folder, patch.object(legacy_profiles, "export", save):
            path = Path(folder) / "backup.bin"
            self.editor.title = "Local"
            self.editor.backup(str(path), self.editor.backupRevision())
            self.wait()
            self.assertEqual(self.original, path.read_bytes())
        self.assertEqual(len(workers), 1)
        self.assertNotEqual(workers[0], owner)
        self.assertEqual([owner, owner], deliveries)

    def test_late_restore_never_drops_a_newer_edit(self):
        release = Event()
        with patch.object(legacy_profiles, "load", lambda _: release.wait(2) and self.original):
            self.editor.restore("path")
            self.assertTrue(self.editor.fileBusy)
            self.editor.title = "Later"
            release.set()
            self.wait()
        self.assertEqual("Later", self.editor.title)
        self.assertTrue(self.editor.dirty)
        self.assertIn("Newer edits", self.errors[0])

    def test_identical_request_after_round_trip_ignores_stale_failure(self):
        with patch.object(legacy_profiles, "load", side_effect=[OSError("obsolete"), self.original]):
            self.editor.restore("path")
            self.editor.clear("B")
            self.editor.clear("A")
            self.editor.setActive(0)
            self.editor.currentProfileLoaded(self.editor._current_read, editor_snapshot(self.original, uid="A"))
            self.editor.restore("path")
            self.wait()
        self.assertEqual([], self.errors)

    def test_engine_teardown_drains_before_application_shutdown(self):
        import shiboken6
        with patch.object(legacy_profiles, "load", return_value=self.original):
            self.editor.restore("path")
            shiboken6.delete(self.editor)
            self.assertTrue(self.editor._files._queue.closed)
            self.editor.closeFiles()
        self.assertEqual([], self.errors)

    def test_shutdown_drains_and_suppresses_results(self):
        running, done = Event(), Event()

        def run(path):
            running.set()
            done.set()
            raise ValueError("late")

        with patch.object(legacy_profiles, "load", run):
            self.editor.restore("path")
            self.assertTrue(running.wait(2))
            self.editor.closeFiles()
            self.assertTrue(done.is_set())
            self.app.processEvents()
            self.editor.restore("path")
        self.assertFalse(self.editor.fileBusy)
        self.assertEqual([], self.errors)


class Devices(QObject):
    relayTargetChanged = Signal()
    current_driver = Driver.VADER5

    def __init__(self, pad):
        super().__init__()
        self.pad = "uid:" + pad.uid
        self.target = registry.selection_target(
            registry.probe_pad(pad, registry.blank(pad.path, registry.KIND_PAD), deep=True))

    def selected_target(self, driver=None):
        return self.target


class Gpa6Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.pad = FakeVader5()
        self.devices = Devices(self.pad)
        self.editor = Vader5Model(self.devices)
        self.devices.relayTargetChanged.emit()
        self.editor.gpa6Controller.reload(self.editor.gpa6Controller.revision)
        self.original = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        self.editor.gpa6Controller.finished(self.editor.gpa6.session.request, self.original.freeze(), "")

    def test_apex_revert_during_write_matches_qt_free_transition(self):
        profile = ProfileModel()
        self.addCleanup(profile.closeFiles)
        profile.modelCode = "k6"
        profile.setSlotCount(4)
        profile.setActive(0)
        before = apex_profiles.read_config(FakeApex6())
        profile.profileLoaded(0, before.freeze(), "Profile 1")
        profile.gpa6Buttons.addAction()
        profile.write(False)
        request = profile.gpa6Controller.session.request
        profile.setGpa6Mapping(before.mapping.copy())
        profile.gpa6Controller.finished(request, request.candidate)
        session = EditSession()
        session.opened(before.freeze(), 0, 0)
        session.edited(request.candidate)
        session.submit(request)
        session.edited(before.freeze())
        job = session.finish(request)
        session.verified_gpa6(request.candidate, submitted=job.candidate, written=(5, 6))
        self.assertEqual(profile._snapshot(), session.draft)
        self.assertIsNone(profile.slots.stored(0))
        self.assertIs(profile.reviewedSnapshot, session.baseline)
        self.assertTrue(profile.dirty and session.dirty)

    def test_vader_late_read_keeps_newer_unfinished_macro(self):
        self.editor.gpa6.macros.create(7)
        self.editor.gpa6.macros.name = "First"
        self.editor.gpa6Controller.reload(self.editor.gpa6Controller.revision)
        request = self.editor.gpa6.session.request
        self.editor.gpa6.macros.name = "Later"
        self.editor.gpa6Controller.finished(request, self.original.freeze(), "")
        self.assertEqual(self.editor.gpa6.macros.name, "Later")
        self.assertTrue(self.editor.gpa6Controller.reloadRequired and self.editor.gpa6Controller.dirty)

    def test_vader_conflicting_probe_cannot_be_its_own_new_baseline(self):
        self.editor.gpa6.buttons.addAction()
        self.editor.gpa6Controller.revalidate()
        draft = self.editor.gpa6Config.blocks()
        external = self.original.copy()
        external.mapping.set_activators("m1", [dict(type="simple", target="a")])
        self.editor.gpa6Controller.finished(self.editor.gpa6.session.probe.token, external.freeze(), "")
        self.editor.gpa6Controller.refresh()
        self.editor.gpa6Controller.finished(self.editor.gpa6.session.request, external.freeze(), "")
        self.assertTrue(self.editor.gpa6Controller.verifyRequired and self.editor.gpa6Controller.dirty)
        self.assertFalse(self.editor.editable)
        self.assertEqual(self.editor.gpa6Config.blocks(), draft)

    def test_vader_full_read_adopts_clean_domain_independently(self):
        self.editor.gpa6.lights.effect = 1
        self.editor.gpa6Controller.revalidate()
        external = self.original.copy()
        external.mapping.set_activators("m1", [dict(type="simple", target="a")])
        self.editor.gpa6Controller.finished(self.editor.gpa6.session.probe.token, external.freeze(), "")
        self.assertTrue(self.editor.editable and self.editor.gpa6Controller.lightingDirty)
        self.assertFalse(self.editor.gpa6Controller.profileDirty)
        self.assertEqual(self.editor.gpa6Config.mapping.blob, external.mapping.blob)


class ReloadTests(MockBusTests):
    def setUp(self):
        super().setUp()
        self.configure(("k6",), (True,))
        self.launch()
        self.profile, self.lights = self.app.profile, self.app.lighting

    def test_gpa6_recovery_cannot_drop_later_lighting_edits(self):
        # Inject late model input. The page disables lighting during a read.
        self.lights.effect = 2
        self.profile.requireReload(0)
        self.profile.gpa6Controller.reload(self.profile.generation)
        self.lights.effect = 3
        until(lambda: not self.profile.gpa6Controller.refreshing)
        self.assertTrue(self.profile.reloadRequired and self.lights.dirty)
        self.assertFalse(self.profile.canApply or self.lights.canWrite)
        self.assertEqual(self.lights.effect, 3)
        self.app.reload()
        until(lambda: self.profile.canApply and self.lights.canWrite)
        self.assertFalse(self.profile.reloadRequired or self.lights.dirty)

    def test_reverting_lights_during_reload_is_still_a_newer_edit(self):
        # As above, exercise revision ownership below the page's input gate.
        original = self.lights.effect
        self.lights.effect = 2
        self.profile.requireReload(0)
        self.profile.gpa6Controller.reload(self.profile.generation)
        self.lights.effect = original
        self.assertFalse(self.lights.dirty)
        until(lambda: not self.profile.gpa6Controller.refreshing)
        self.assertTrue(self.profile.reloadRequired)
        self.assertEqual(self.lights.effect, original)
        self.assertFalse(self.profile.canApply or self.lights.canWrite)

    def test_reload_does_not_clear_dirty_lights_on_intermediate_slot_status(self):
        self.lights.effect = 3
        self.profile.gpa6Controller.reload(self.profile.generation)
        self.app.editing.active_changed(1)
        self.assertTrue(self.lights.loaded and self.lights.dirty)
        self.assertFalse(self.lights.canWrite)
        request = self.profile.gpa6Controller.session.request
        self.profile.gpa6Controller.finished(request, None, "Read failed")
        self.assertTrue(self.profile.reloadRequired and self.lights.dirty)
        self.assertEqual(self.lights.effect, 3)


class RestoreTests(MockBusTests):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, XDG_DATA_HOME=str(self.bus.parent))
        env.start()
        self.addCleanup(env.stop)
        self.configure(("k6",), (True,))
        self.launch()
        self.pad = mock.instance("mock:pad0")
        self.profile, self.lights = self.app.profile, self.app.lighting
        self.library, self.nav = self.app.library, self.app.navigation
        self.original = self.pad.ram(5)
        self.library.backup(self.library.epoch, "Desk")
        until(lambda: not self.library.busy)
        self.profile.gpa6Buttons.addAction()
        self.profile.write(False)
        until(lambda: not self.profile.writing)
        self.updated = self.pad.ram(5)
        self.assertNotEqual(self.original, self.updated)
        self.pad.history = deque()
        entry = self.library.entries[0]["id"]
        self.review = self.library.reviewRestore(self.library.epoch, entry)
        self.number = self.nav.reviewRestore(self.review)
        self.assertTrue(self.number)

    def test_dismissed_review_cannot_be_rearmed(self):
        self.nav.cancel(self.number)
        self.assertFalse(self.nav.reviewRestore(self.review))
        self.library.restore(self.review)
        self.assertFalse(self.library.busy)
        self.assertEqual(self.pad.ram(5), self.updated)

    def test_replaced_apex_document_requires_new_review(self):
        from flydigi.storage import apex6

        path = apex6.Library().path(self.library.entries[0]["id"])
        path.write_bytes(path.read_bytes() + b" ")
        self.nav.proceed(self.number)
        until(lambda: not self.library.busy)
        self.assertIn("package or restore scope changed", self.library.message)
        self.assertEqual(self.pad.ram(5), self.updated)
        self.assertEqual(len(self.library.entries), 1)
        self.assertFalse({0xa4, 0xa7, 0x53}.intersection(cmd for cmd, _ in self.pad.history))

    def test_external_change_invalidates_review_even_on_same_slot(self):
        current = apex_profiles.read_config(self.pad)
        current.mapping.set_activators("m1", [dict(type="simple", target="a")])
        external = bytes(current.mapping.blob)
        self.assertNotIn(external, (self.original, self.updated))
        self.pad.configs[0][5] = external
        self.nav.proceed(self.number)
        until(lambda: not self.library.busy)
        self.assertIn("profile changed before restore", self.library.message)
        self.assertEqual(self.pad.ram(5), external)
        self.assertFalse({0xa4, 0xa7, 0x53}.intersection(cmd for cmd, _ in self.pad.history))

    def test_restore_blocks_save_and_preserves_a_newer_lighting_draft(self):
        # Direct model calls exercise ownership while the editor page is absent.
        entered, release = Event(), Event()
        from flydigi.runtime.gpa6_jobs import Restore
        dispatch = apex_profiles.Apex6.restore

        def delayed(*args, **kwargs):
            entered.set()
            release.wait(5)
            return dispatch(*args, **kwargs)

        with patch.object(apex_profiles.Apex6, "restore", delayed):
            self.nav.proceed(self.number)
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(self.library.restoring)
                self.assertFalse(self.profile.canApply or self.lights.canWrite)
                self.profile.write(True)
                self.lights.effect = 3
                self.lights.write(True)
                self.assertIsInstance(self.profile.gpa6Controller.session.request.operation, Restore)
                self.assertFalse(self.lights.writing)
            finally:
                release.set()
            until(lambda: not self.library.busy)
        self.assertEqual(self.pad.ram(5), self.original)
        self.assertFalse(any(cmd == 0xa7 for cmd, _ in self.pad.history))
        self.assertTrue(self.lights.dirty and self.profile.reloadRequired)
        self.assertEqual(self.lights.effect, 3)
        self.assertFalse(self.profile.canApply or self.lights.canWrite)


if __name__ == "__main__":
    unittest.main()
