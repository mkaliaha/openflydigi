#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One desktop review and recovery contract for both GPA6 editor adapters."""
from collections import deque
import json
import unittest
from unittest.mock import patch

from test_apex6_gui import App, MockBusTests, QUrl, mock, until
from test_gpa6_family import VARIANTS
from flydigi.storage.catalog import Catalog
from flydigi.storage.gpa6_packages import Backup


class DesktopEdits(MockBusTests):
    def reset_controller(self, spec):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [spec]}))
        ctrl = mock.instance("mock:pad0")
        ctrl.change_profile(2)
        ctrl.global_data[5] = 31
        app = App()
        self.addCleanup(app.shutdown)
        nav = app.navigation
        nav.activate()
        app.start()
        until(lambda: nav.currentGpa6 and nav.currentGpa6.ready)
        app.selection.info_timer.stop()
        app.selection.devices_timer.stop()
        ctrl.history = deque()
        return app, ctrl, nav.currentGpa6

    def check_backups(self, spec):
        app, pad, owner = self.reset_controller(spec)
        nav, catalog = app.navigation, app.library
        path = self.bus.with_name("full.json")
        url = QUrl.fromLocalFile(str(path))
        before = owner.session.baseline
        owner.chooseFile(owner.revision, url, False)
        until(lambda: not owner.busy)
        self.assertTrue(path.is_file())
        queries = [(0xa3, bytes((1, ram))) for ram in (1, 4, 5, 6)]
        self.assertCountEqual(pad.history, queries)
        pad.history.clear()
        catalog.backup(catalog.epoch, "Portable")
        until(lambda: not catalog.busy)
        entry = next(row["id"] for row in catalog.entries if row.get("name") == "Portable")
        self.assertCountEqual(pad.history, queries)

        pad.global_data[5] = 22
        owner.reload(owner.revision)
        until(lambda: owner.ready)
        owner.profile.buttons.addAction()
        nav.proceed(nav.requestGpa6Write(owner, False, False))
        until(lambda: owner.ready)
        changed = pad.ram(5)
        self.assertNotEqual(changed, before.block(5))
        pad.history.clear()
        number = nav.reviewRestore(catalog.reviewRestore(catalog.epoch, entry))
        self.assertTrue(number)
        self.assertFalse(pad.history)
        nav.proceed(number)
        until(lambda: not catalog.busy)
        self.assertEqual(pad.ram(5), before.block(5))
        self.assertEqual(pad.global_data[5], 22)
        self.assertFalse(any(c in (0xa0, 0xa2, 0xa7) for c, _ in pad.history))
        self.assertTrue(owner.saveNeeded)
        chunks = (len(before.block(5)) + 15) // 16
        self.assertLessEqual(len(pad.history), 16 + chunks)
        self.assertEqual(sum(cmd == 0xa4 for cmd, _ in pad.history), 2 + chunks)
        self.assertFalse(any(cmd == 4 or cmd == 0xa3 and not body[0] for cmd, body in pad.history))
        pad.history.clear()

        owner.chooseFile(owner.revision, url, True)
        until(lambda: not owner.busy)
        self.assertIn(pad.uid, owner.restoreInfo)
        self.assertFalse(owner.editable or owner.canFactoryReset or catalog.canRestore)
        consent = nav.reviewGpa6Restore(owner, owner.revision)
        self.assertTrue(consent)
        owner.cancelRestore()
        nav.proceed(consent)
        self.assertTrue(owner.ready)
        self.assertEqual(pad.global_data[5], 22)
        owner.chooseFile(owner.revision, url, True)
        until(lambda: not owner.busy)
        consent = nav.reviewGpa6Restore(owner, owner.revision)
        self.assertTrue(consent)
        nav.proceed(consent)
        nav.proceed(consent)
        until(lambda: not owner.busy)
        self.assertEqual(pad.global_data[5], 31)
        self.assertTrue(owner.session.baseline.same_baseline(before))
        self.assertEqual(sum(cmd == 0xa0 for cmd, _ in pad.history), 1)
        self.assertEqual(len(pad.history), 15)
        self.assertFalse(any(cmd == 4 or cmd == 0xa3 and not body[0] for cmd, body in pad.history))
        self.assertFalse(owner.restoring)
        self.assertTrue(owner.saveNeeded)
        nav.proceed(nav.requestGpa6Write(owner, False, True))
        until(lambda: owner.ready)
        self.assertFalse(owner.saveNeeded)
        self.assertEqual(sum(cmd == 0xa7 for cmd, _ in pad.history), 1)

    def test_base_backups(self):
        self.check_backups(VARIANTS[0])

    def test_pro_backups(self):
        self.check_backups(VARIANTS[1])

    def test_vader_backups(self):
        self.check_backups(VARIANTS[2])

    def test_backup_fetches_only_changed_ram_and_excludes_unsent_edits(self):
        _, pad, owner = self.reset_controller(VARIANTS[1])
        path = self.bus.with_name("live.json")
        owner.profile.buttons.addAction()
        self.assertTrue(owner.profileDirty)
        pad.global_data[5] = 22
        owner.chooseFile(owner.revision, QUrl.fromLocalFile(str(path)), False)
        until(lambda: not owner.busy)
        saved = Catalog(owner.driver).load_backup(path).contents
        self.assertEqual(saved.blocks(), {ram: pad.ram(ram) for ram in (1, 4, 5, 6)})
        self.assertTrue(owner.profileDirty)
        self.assertEqual([body[1] for cmd, body in pad.history if cmd == 0xa3 and not body[0]], [1] * 6)
        self.assertEqual(len(pad.history), 10)

    def check_reset(self, spec):
        app, ctrl, owner = self.reset_controller(spec)
        nav = app.navigation
        self.assertIn(ctrl.uid, owner.factoryResetWarning)
        self.assertIn("only profile 3", owner.factoryResetWarning)
        self.assertTrue(owner.canFactoryReset)
        cancelled = nav.requestFactoryReset(owner)
        self.assertTrue(cancelled and nav.requiresConfirmation)
        nav.cancel(cancelled)
        nav.proceed(cancelled)
        stale = nav.requestFactoryReset(owner)
        owner.profile.buttons.addAction()
        self.assertTrue(owner.dirty)
        self.assertFalse(nav.validReview)
        nav.proceed(stale)
        self.assertFalse(owner.writing or ctrl.history)
        number = nav.requestFactoryReset(owner)
        self.assertTrue(number)
        nav.proceed(number)
        nav.proceed(number)
        self.assertTrue(owner.resetting)
        self.assertFalse(owner.editable or owner.canFactoryReset or owner.settings.gpa6Settings.editable)
        until(lambda: not owner.writing and not app.thread.worker._pending)
        self.assertIn("Read back profile 1", owner.resetMessage)
        self.assertEqual([p for cmd, p in ctrl.history if cmd == 0xaf], [b"\xff"])
        self.assertFalse(owner.dirty or owner.reloadRequired)
        self.assertTrue(owner.ready)
        self.assertEqual(owner.slot, 1)
        self.assertEqual(owner.session.baseline.blocks(), {ram: ctrl.ram(ram) for ram in (1, 4, 5, 6)})
        self.assertEqual(owner.settings.gpa6Settings.sleepMinutes, ctrl.global_data[5])

    def test_pro_reset(self):
        self.check_reset(VARIANTS[1])

    def test_vader_reset(self):
        self.check_reset(VARIANTS[2])

    def test_pro_9068_reset(self):
        self.check_reset(dict(VARIANTS[1], firmware="9.0.6.8"))

    def test_disconnect_before_result_delivery_retires_the_reset_draft(self):
        app, ctrl, owner = self.reset_controller(VARIANTS[1])
        ctrl.faults[0xaf] = deque(["disconnect"])
        owner.profile.buttons.addAction()
        with patch("flydigi.runtime.gpa6_reset.time") as clock:
            clock.monotonic.side_effect = [0, 0, 10]
            app.navigation.proceed(app.navigation.requestFactoryReset(owner))
            job = owner.session.request
            self.assertTrue(job.done.wait(3) and job.dispatched.is_set())
            # The worker has sent AF FF but Qt has not delivered its reply.
            app.profile.cancelSelection()
            until(lambda: not owner.writing and not app.thread.worker._pending)
        self.assertFalse(owner.loaded or owner.dirty or owner.settings.loaded)
        self.assertIn("unverified", owner.resetMessage)
        self.assertEqual([p for cmd, p in ctrl.history if cmd == 0xaf], [b"\xff"])

    def test_disconnected_reset_discards_stale_state_and_reloads_after_return(self):
        app, ctrl, owner = self.reset_controller(VARIANTS[2])
        ctrl.faults[0xaf] = deque(["disconnect"])
        owner.profile.buttons.addAction()
        with patch("flydigi.runtime.gpa6_reset.time") as clock:
            clock.monotonic.side_effect = [0, 0, 10]
            app.navigation.proceed(app.navigation.requestFactoryReset(owner))
            until(lambda: not owner.writing and not app.thread.worker._pending)
        self.assertFalse(owner.loaded or owner.settings.loaded or owner.dirty)
        self.assertFalse(owner.editable or owner.canFactoryReset)
        ctrl.present = True
        ctrl.change_profile(0)
        app.devices.refresh()
        until(lambda: owner.ready)
        self.assertIn("unverified", owner.resetMessage)
        self.assertEqual(owner.slot, 1)
        self.assertEqual([p for cmd, p in ctrl.history if cmd == 0xaf], [b"\xff"])

    def exercise(self, spec):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [spec]}))
        pad = mock.instance("mock:pad0")
        app = App()
        self.addCleanup(app.shutdown)
        nav = app.navigation
        nav.activate()
        app.start()
        p, lights, v = app.profile, app.lighting, app.vader5
        vader = spec["code"] == "f5"
        until(lambda: v.editable if vader else p.canApply and lights.canWrite)
        app.selection.info_timer.stop()
        app.selection.devices_timer.stop()
        pad.history = deque()
        before = {ram: pad.ram(ram) for ram in (1, 4, 5, 6)}
        directory = self.bus.parent / "data/openflydigi" / ("vader5" if vader else "apex6") / "recovery"

        controller = nav.currentGpa6
        self.assertIs(controller, (v if vader else p).gpa6Controller)
        other = (p if vader else v).gpa6Controller

        # Only the optional Apex scene page has a separate editor.
        for section in nav.sections:
            if section["page"] != "Gpa6Page":
                continue
            key = section["key"]
            self.assertIs(section["properties"]["controller"], controller)
            self.assertTrue(controller.featureName(key))
            self.assertEqual(controller.featureName(key), other.featureName(key))
        feedback = controller.featureProperties("vibration")["editor"]
        self.assertIs(feedback, controller.profile.haptics)
        self.assertEqual(feedback.left.supportsScenes, not vader)
        if vader:
            original = controller.profile.snapshot()
            feedback.left.scene = 1
            self.assertEqual(controller.profile.snapshot(), original)
        self.assertEqual(bool(controller.featureName("triggerScenes")), not vader)
        self.assertIs(controller.featureProperties("buttons")["editor"], controller.profile.buttons)

        def changes():
            return [cmd for cmd, _ in pad.history if cmd not in (1, 4, 7, 0xa1, 0xa3)]

        def review(lighting, save):
            number = nav.requestGpa6Write(controller, lighting, save)
            self.assertTrue(number)
            self.assertEqual(nav.validReview, number)
            return number

        self.assertFalse(nav.requestGpa6Write(other, False, True))
        self.assertFalse(nav.requestGpa6Write(controller, False, False))
        buttons = controller.profile.buttons
        revision = controller.revision
        buttons.resetButton()
        self.assertEqual(controller.revision, revision)
        buttons.addAction()
        stale = review(False, True)
        controller.profile.lights.effect = 2
        self.assertFalse(nav.validReview)
        nav.proceed(stale)
        self.assertFalse(changes())
        for lighting in (False, True):
            stale = review(lighting, True)
            for slot in (1, 0):
                pad.change_profile(slot)
                app.pollProfile()
                until(lambda: not app.thread.worker._pending)
                self.assertFalse(nav.validReview)
            nav.proceed(stale)
            until(lambda: not app.thread.worker._pending)
            self.assertFalse(changes())
        cancelled = review(True, True)
        nav.cancel(cancelled)
        nav.proceed(cancelled)
        self.assertFalse(changes())
        consent = review(True, False)
        self.assertFalse(changes())
        nav.proceed(consent)
        nav.proceed(consent)
        until(lambda: controller.ready)
        self.assertNotEqual(pad.ram(4), before[4])
        self.assertEqual(pad.ram(5), before[5])
        self.assertTrue(controller.profileDirty)
        self.assertNotIn(0xa7, changes())
        self.assertFalse(list(directory.glob("*.json")))

        before = {ram: pad.ram(ram) for ram in (1, 4, 5, 6)}
        consent = review(False, True)
        nav.proceed(consent)
        until(lambda: not controller.writing)
        self.assertEqual(changes().count(0xa7), 1)
        self.assertNotEqual(pad.ram(5), before[5])
        self.assertFalse(controller.dirty)
        self.assertFalse(list(directory.glob("*.json")))

        pad.history.clear()
        with patch.object(Backup, "publish_recovery", side_effect=OSError("read-only storage")) as publish:
            nav.proceed(review(False, True))
            until(lambda: not controller.writing)
        publish.assert_not_called()
        self.assertEqual(changes(), [0xa7])
        self.assertFalse(controller.reloadRequired)

    def test_base(self):
        self.exercise(VARIANTS[0])

    def test_pro(self):
        self.exercise(VARIANTS[1])

    def test_vader(self):
        self.exercise(VARIANTS[2])

    def test_phantom(self):
        self.exercise(VARIANTS[3])


if __name__ == "__main__":
    unittest.main()
