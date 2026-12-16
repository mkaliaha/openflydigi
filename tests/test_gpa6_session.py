#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Replay the same editor, navigation and worker transactions on GPA6 pads."""
from collections import deque
import json
import unittest
from unittest.mock import patch

from test_apex6_gui import App, MockBusTests, mock, until
from test_gpa6_family import VARIANTS

from flydigi.application.gpa6_profiles import EditorWrite
from flydigi.domain.devices import Driver
from flydigi.domain.gpa6_profile import Snapshot
from flydigi.domain.sessions import Recovery
from flydigi.runtime import gpa6_jobs as gpa6
from gui.jobs.requests import Gpa6Job


class SessionCases:
    """Only the physical endpoint and expected driver vary between runs."""

    def setUp(self):
        super().setUp()
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [self.spec]}))
        self.pad = mock.instance("mock:pad0")
        self.app = App()
        self.addCleanup(self.app.shutdown)
        self.nav = self.app.navigation
        self.nav.activate()
        self.app.start()
        self.worker = self.app.thread.worker
        until(lambda: self.nav.currentGpa6 and self.nav.currentGpa6.ready and not self.worker._pending)
        self.app.selection.info_timer.stop()
        self.app.selection.devices_timer.stop()
        self.owner = self.nav.currentGpa6
        self.buttons = self.owner.featureProperties("buttons")["editor"]
        self.lights = self.owner.featureProperties("lighting")["lights"]
        self.assert_running()

        # A complete readback can run past the mock's bounded packet history.
        self.pad.history = deque()
        self.submitted, self.replies = [], []
        self.owner.requested.connect(self.submitted.append)
        self.worker.gpa6_finished.connect(lambda *reply: self.replies.append(reply))
        spy = patch.object(gpa6, "dispatch", wraps=gpa6.dispatch)
        self.dispatch = spy.start()
        self.addCleanup(spy.stop)

    def assert_running(self):
        baseline = self.owner.session.baseline
        self.assertIsInstance(baseline, Snapshot)
        self.assertEqual((baseline.uid, baseline.slot), (self.pad.uid, self.pad.slot))
        self.assertEqual(self.owner.slot, self.pad.slot + 1)
        self.assertEqual(baseline.blocks(), {ram: self.pad.ram(ram) for ram in baseline.blocks()})
        self.assertTrue(self.owner.ready and not self.owner.busy, self.owner.message)

    def finish(self, *operations):
        until(lambda: not self.worker._pending and not self.owner.busy)
        self.assertEqual([type(job.request.operation) for job in self.submitted], list(operations))
        self.assertEqual(len(self.replies), len(self.submitted))
        for job, (completed, *_) in zip(self.submitted, self.replies):
            self.assertIsInstance(job, Gpa6Job)
            self.assertIsInstance(job.request, gpa6.Gpa6Request)
            self.assertEqual((job.request.driver, job.request.uid), (self.driver, self.pad.uid))
            self.assertIs(completed, job)
            self.assertEqual(sum(call.args[0] is job.request for call in self.dispatch.call_args_list), 1)
        last = self.replies[-1]
        self.submitted.clear()
        self.replies.clear()
        self.dispatch.reset_mock()
        return last

    def write(self, *, lighting, save):
        before = self.owner.session.baseline
        review = self.nav.requestGpa6Write(self.owner, lighting, save)
        self.assertTrue(review)
        self.assertFalse(self.submitted)
        self.nav.proceed(review)
        job, = self.submitted
        edit = job.request.operation
        self.assertIsInstance(edit, EditorWrite)
        self.assertIs(edit.baseline, before)
        self.assertEqual((edit.lighting, edit.save), (lighting, save))
        self.assertTrue(self.owner.busy)
        self.assertTrue(self.owner.editable)
        self.assertFalse(self.owner.canSwitch or self.owner.canWriteProfile or self.owner.canWriteLighting)
        self.assertFalse(self.nav.requestGpa6Write(self.owner, not lighting, True))
        return edit

    def assert_write(self, edit, ram):
        _, result, message, uncertain = self.finish(EditorWrite)
        self.assertFalse(uncertain, message)
        self.assertIsInstance(result, Snapshot, message)
        self.assertTrue(result.same_baseline(self.owner.session.baseline))
        self.assert_running()
        changed = {key for key, block in edit.candidate.values if block != edit.baseline.block(key)}
        self.assertEqual(changed, {ram})
        self.assertEqual([data[1] for cmd, data in self.pad.history if cmd == 0xa4 and data[0] == 0], [ram])
        self.assertEqual([data for cmd, data in self.pad.history if cmd == 0xa7],
                         [bytes((1, self.pad.slot))] if edit.save else [])
        self.assertFalse(any(cmd in (0x53, 0xa0, 0xa2) for cmd, _ in self.pad.history))
        if edit.save:
            for block in (4, 5):
                self.assertEqual(self.pad.stored_configs[self.pad.slot][block], result.block(block))
        self.pad.history.clear()

    def test_reload_projects_one_global_review_on_the_settings_page(self):
        requests = []
        self.app.settings.readRequested.connect(requests.append)
        editor = self.owner.featureProperties("device")["editor"]
        before = editor.values["quick_switch"]
        self.pad.global_data[6] = int(not before)
        self.owner.reload(self.owner.revision)
        self.finish(gpa6.Read)
        self.assert_running()
        self.assertEqual(editor.values["quick_switch"], not before)
        self.assertFalse(requests)
        self.assertFalse(any(command in (0xa0, 0xa2, 0xa4, 0xa7) for command, _ in self.pad.history))

    def test_poll_never_publishes_settings_outside_the_review(self):
        requests = []
        self.app.settings.readRequested.connect(requests.append)
        editor = self.owner.featureProperties("device")["editor"]
        self.app.pollProfile()
        self.finish(gpa6.Poll)
        before = editor.values["sleep_time"]
        self.pad.global_data[5] = 28
        self.app.pollProfile()
        if self.pad.device_type == 149:  # no qualified global fingerprint
            self.finish(gpa6.Poll)
            self.assertEqual(editor.values["sleep_time"], before)
            self.owner.reload(self.owner.revision)
            self.finish(gpa6.Read)
        else:
            self.finish(gpa6.Poll, gpa6.Read)
        self.assertFalse(requests)
        self.assertEqual(editor.values["sleep_time"], 28)
        self.assert_running()

    def test_reload_and_setting_cannot_overtake_each_other(self):
        editor = self.owner.featureProperties("device")["editor"]
        before = editor.values["sleep_time"]
        self.owner.reload(self.owner.revision)
        self.assertFalse(editor.editable)
        editor.write("sleep_time", 21)
        self.finish(gpa6.Read)
        self.assertEqual(editor.values["sleep_time"], before)
        self.assertFalse(any(cmd == 0xa0 for cmd, _ in self.pad.history))

        editor.write("sleep_time", 21)
        self.assertTrue(editor.pending)
        self.assertFalse(self.owner.canReload or self.owner.canSwitch or self.owner.canWriteProfile)
        self.owner.reload(self.owner.revision)
        until(lambda: not self.worker._pending and not editor.pending)
        self.assertEqual(editor.values["sleep_time"], 21)
        self.assertEqual(sum(cmd == 0xa0 for cmd, _ in self.pad.history), 1)
        self.assert_running()

    def test_external_change_to_same_setting_requires_a_new_review(self):
        editor = self.owner.featureProperties("device")["editor"]
        reviewed = self.owner.session.baseline
        # A reconnect that finds identical RAM retains the original
        # review. The settings editor must keep that same owner too.
        self.owner.refresh()
        self.finish(gpa6.Read)
        self.assertIs(self.owner.session.baseline, reviewed)
        self.assertNotIn(editor.values["sleep_time"], (21, 28))
        # A concurrent A0 changes the very field the next edit would
        # overwrite. Checking only the requested value after A0 misses it.
        self.pad.global_data[5] = 28
        editor.write("sleep_time", 21)
        until(lambda: not editor.pending and not self.worker._pending)
        self.assertEqual(self.pad.ram(1)[5], 28)
        self.assertIs(self.owner.session.baseline, reviewed)
        self.assertEqual(self.owner.session.recovery, Recovery.CONFLICT)
        self.assertFalse(self.nav.requestGpa6Write(self.owner, False, True))
        self.assertFalse(self.nav.requestGpa6Profile(self.owner, 2))
        self.assertFalse(editor.editable)
        editor.write("sleep_time", 20)
        self.assertFalse(editor.pending or self.worker._pending)
        self.assertFalse(any(cmd in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for cmd, _ in self.pad.history))

        self.submitted.clear()
        self.replies.clear()
        self.owner.reload(self.owner.revision)
        self.finish(gpa6.Read)
        self.assert_running()
        self.assertEqual(editor.values["sleep_time"], 28)
        editor.write("sleep_time", 21)
        until(lambda: not editor.pending and not self.worker._pending)
        self.assert_running()
        self.assertEqual(editor.values["sleep_time"], 21)
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa2, 0xa4, 0xa7)], [0xa0])

    def test_full_reload_reopens_settings_after_uncertain_write_and_partial_refresh(self):
        editor = self.owner.featureProperties("device")["editor"]
        wanted = not editor.values["quick_switch"]
        self.pad.faults[0xa0] = deque(["drop", "packet_error"])
        editor.write("quick_switch", wanted)
        until(lambda: not editor.pending and not self.worker._pending)
        self.assertEqual(self.owner.session.recovery, Recovery.RELOAD)
        self.assertFalse(editor.editable)
        if self.driver is Driver.APEX6:
            # A cached-handle settings refresh can already see the new
            # bytes. Only a complete profile reload can clear the fence.
            self.app.settings.refresh()
            until(lambda: not self.worker._pending)
            self.assertFalse(self.app.settings.loaded or editor.editable)
        self.submitted.clear()
        self.replies.clear()
        self.owner.reload(self.owner.revision)
        self.finish(gpa6.Read)
        self.assert_running()
        self.assertTrue(editor.editable)
        self.assertEqual(editor.values["quick_switch"], wanted)
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa7)], [0xa0, 0xa0])

    def test_verified_setting_rebases_globals_only_then_allows_a_reviewed_save(self):
        self.buttons.addAction()
        self.lights.effect = 2
        draft = self.owner.profile.gpa6Config.freeze()
        original = self.owner.session.baseline
        editor = self.owner.featureProperties("device")["editor"]
        editor.write("quick_switch", not editor.values["quick_switch"])
        until(lambda: not editor.pending and not self.worker._pending)
        self.assert_running()
        self.assertNotEqual(original.block(1), self.pad.ram(1))
        self.assertTrue(self.owner.profileDirty and self.owner.lightingDirty)
        for ram in (4, 5, 6):
            self.assertEqual(self.owner.profile.gpa6Config.freeze().block(ram), draft.block(ram))
            self.assertEqual(self.pad.ram(ram), original.block(ram))
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa2, 0xa4, 0xa7)], [0xa0])
        self.submitted.clear()
        self.replies.clear()
        self.pad.history.clear()
        self.write(lighting=True, save=True)
        self.finish(EditorWrite)
        self.assert_running()
        self.assertTrue(self.owner.profileDirty)
        self.assertFalse(self.owner.lightingDirty)
        self.assertEqual(self.pad.ram(5), original.block(5))
        self.assertEqual(sum(cmd == 0xa7 for cmd, _ in self.pad.history), 1)

    def test_apply_and_save_use_only_the_reviewed_domain(self):
        self.buttons.addAction()
        self.lights.effect = 2
        self.assertTrue(self.owner.profileDirty and self.owner.lightingDirty)
        light = self.pad.ram(4)
        self.assert_write(self.write(lighting=False, save=False), 5)
        self.assertEqual(self.pad.ram(4), light)
        self.assertFalse(self.owner.profileDirty)
        self.assertTrue(self.owner.lightingDirty)
        self.assertEqual(self.lights.effect, 2)

        # Saving lighting commits the *applied* mapping. A newer mapping
        # must neither ride along nor disappear when the reply is installed.
        applied = self.pad.ram(5)
        self.buttons.removeAction()
        draft = self.owner.profile.gpa6Config.freeze().block(5)
        self.assertNotEqual(draft, applied)
        self.assert_write(self.write(lighting=True, save=True), 4)
        self.assertEqual(self.pad.ram(5), applied)
        self.assertTrue(self.owner.profileDirty)
        self.assertFalse(self.owner.lightingDirty)
        self.assertEqual(self.owner.profile.gpa6Config.freeze().block(5), draft)
        self.assert_write(self.write(lighting=False, save=True), 5)
        self.assertFalse(self.owner.dirty)

    def test_save_needed_follows_the_applied_bytes_on_reload(self):
        self.assertFalse(self.owner.saveNeeded)
        self.buttons.addAction()
        self.assert_write(self.write(lighting=False, save=False), 5)
        self.assertTrue(self.owner.saveNeeded)
        self.owner.reload(self.owner.revision)
        self.finish(gpa6.Read)
        self.assertTrue(self.owner.saveNeeded)
        self.pad.change_profile(1)
        self.owner.reload(self.owner.revision)
        self.finish(gpa6.Read)
        self.assertEqual(self.owner.slot, 2)
        self.assertFalse(self.owner.saveNeeded)

    def test_identical_reply_cannot_retire_a_write_or_erase_subsequent_edits(self):
        self.lights.effect = 2
        edit = self.write(lighting=True, save=True)
        job, = self.submitted
        # Same immutable request, different queue lifetime. Run on the GUI
        # thread before processing Qt's queued result, without timing sleeps.
        stale = Gpa6Job(job.request, path=job.path)
        self.worker.gpa6_finished.emit(stale, edit.candidate, "", False)
        self.worker.gpa6_finished.emit(stale, None, "lost previous reply", True)
        self.replies.clear()
        self.assertIs(self.owner.session.request, job)
        self.assertIs(self.owner.session.baseline, edit.baseline)
        self.assertEqual(self.owner.session.recovery, Recovery.NORMAL)
        self.lights.effect = 3
        self.buttons.addAction()
        self.assertEqual(self.lights.effect, 3)
        self.assertTrue(self.owner.profileDirty)
        self.assert_write(edit, 4)
        self.assertEqual(self.pad.ram(4), edit.candidate.block(4))
        self.assertEqual(self.lights.effect, 3)
        self.assertTrue(self.owner.lightingDirty and self.owner.profileDirty)
        self.lights.effect = 2
        self.assertFalse(self.owner.lightingDirty)
        self.assertTrue(self.owner.profileDirty)

    def test_removing_an_action_during_save_keeps_the_new_draft(self):
        self.buttons.addAction()
        edit = self.write(lighting=False, save=True)
        self.buttons.removeAction()
        later = self.owner.profile.gpa6Config.freeze().block(5)
        self.assertNotEqual(later, edit.candidate.block(5))
        self.assert_write(edit, 5)
        self.assertNotEqual(later, self.pad.ram(5))
        self.assertEqual(later, self.owner.profile.gpa6Config.freeze().block(5))
        self.assertTrue(self.owner.profileDirty and self.owner.canWriteProfile)

    def retire_during_lighting_update(self, operation):
        # A synchronous inventory change can retire the connection after
        # installing the bytes but before notifying slot and settings views.
        generation = self.owner.session.generation
        published = []
        self.owner.snapshotChanged.connect(lambda snapshot, _: published.append(snapshot.uid))

        def disconnect_pad():
            self.lights.loadedChanged.disconnect(disconnect_pad)
            self.app.devices.devicesReceived([])

        self.lights.loadedChanged.connect(disconnect_pad)
        _, observed, message, _ = self.finish(operation)
        self.assertIsInstance(observed, Snapshot, message)
        self.assertGreater(self.owner.session.generation, generation)
        self.assertFalse(self.owner.ready)
        self.assertFalse(published)

    def test_retired_reload_does_not_publish_its_snapshot(self):
        self.owner.reload(self.owner.revision)
        self.retire_during_lighting_update(gpa6.Read)

    def test_retired_external_merge_does_not_publish_its_snapshot(self):
        original = self.lights.effect
        self.lights.effect = 2
        self.pad.configs[self.pad.slot][4] = self.owner.profile.gpa6Config.freeze().block(4)
        self.lights.effect = original
        self.assertFalse(self.owner.lightingDirty)
        self.buttons.addAction()
        self.owner.revalidate()
        self.retire_during_lighting_update(gpa6.Read)
        self.assertTrue(self.owner.profileDirty)

    def test_retired_write_does_not_publish_its_snapshot(self):
        self.lights.effect = 2
        self.write(lighting=True, save=False)
        self.retire_during_lighting_update(EditorWrite)

    def test_return_after_refused_save_reauthorizes_the_verified_draft(self):
        self.buttons.addAction()
        # A shortcut after the last poll can make a reviewed Save stale.
        # Refusal before dispatch leaves no outstanding commit to resolve.
        self.pad.change_profile(1)
        refused = self.write(lighting=False, save=True)
        job, result, _, _ = self.finish(EditorWrite)
        self.assertFalse(job.dispatched.is_set())
        self.assertIsNone(result)
        self.assertTrue(self.owner.verifyRequired)
        self.assertFalse(self.owner.canWriteProfile)
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa4, 0xa7) for cmd, _ in self.pad.history))

        self.pad.change_profile(0)
        self.owner.checkAgain()
        self.finish(gpa6.Read)
        self.assert_running()
        self.assertTrue(self.owner.profileDirty)
        approved = self.write(lighting=False, save=True)
        self.assertEqual(approved.candidate, refused.candidate)
        self.assert_write(approved, 5)

    def test_shortcut_then_approved_switch(self):
        self.pad.change_profile(2)
        self.app.pollProfile()
        self.finish(gpa6.Poll, gpa6.Read)
        self.assert_running()
        self.assertEqual(self.owner.slot, 3)
        self.buttons.addAction()
        self.lights.effect = 2
        before = self.owner.session.baseline
        review = self.nav.requestGpa6Profile(self.owner, 1)
        self.assertTrue(review and self.nav.requiresConfirmation)
        self.assertFalse(self.submitted)
        self.assertEqual(self.pad.slot, 2)
        self.nav.proceed(review)
        job, result, message, uncertain = self.finish(gpa6.Switch)
        self.assertFalse(uncertain, message)
        self.assertIs(job.request.operation.baseline, before)
        self.assertEqual(job.request.operation.destination, 1)
        self.assertEqual(result.slot, 1)
        self.assert_running()
        self.assertFalse(self.owner.dirty)
        self.assertEqual([(cmd, data) for cmd, data in self.pad.history
                          if cmd in (0x53, 0xa0, 0xa2, 0xa4, 0xa7)], [(0xa2, bytes([1]))])

    def test_switch_does_not_discard_edits_after_confirmation(self):
        # Inject a draft change below the disabled lighting controls.
        self.buttons.addAction()
        self.nav.proceed(self.nav.requestGpa6Profile(self.owner, 2))
        self.assertTrue(self.owner.busy and self.owner.editable)
        self.lights.effect = 3
        draft = self.owner.profile.gpa6Config.freeze()
        self.finish(gpa6.Switch)
        self.assertEqual(self.pad.slot, 2)
        self.assertEqual(self.owner.session.slot, 0)
        self.assertTrue(self.owner.verifyRequired)
        self.assertFalse(self.owner.canWriteProfile or self.owner.canWriteLighting)
        self.assertTrue(self.owner.profileDirty and self.owner.lightingDirty)
        self.assertEqual(self.lights.effect, 3)
        self.assertEqual(self.owner.profile.gpa6Config.freeze(), draft)
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa2, 0xa4, 0xa7)], [0xa2])

    def test_reload_does_not_discard_edits_after_confirmation(self):
        self.lights.effect = 2
        self.nav.proceed(self.nav.requestGpa6Profile(self.owner, -1))
        self.assertTrue(self.owner.busy and self.owner.editable)
        self.buttons.addAction()
        draft = self.owner.profile.gpa6Config.freeze()
        self.finish(gpa6.Read)
        self.assertTrue(self.owner.profileDirty and self.owner.lightingDirty)
        self.assertEqual(self.owner.profile.gpa6Config.freeze(), draft)
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa4, 0xa7) for cmd, _ in self.pad.history))

    def test_device_edits_work_while_another_profile_is_running(self):
        self.buttons.addAction()
        original = self.owner.session.baseline
        self.pad.change_profile(1)
        self.app.pollProfile()
        self.finish(gpa6.Poll)
        self.assertEqual(self.owner.session.recovery, Recovery.AWAY)
        editor = self.owner.featureProperties("device")["editor"]
        self.assertTrue(editor.editable)
        self.pad.history.clear()
        editor.write("sleep_time", 21)
        editor.write("quick_switch", not editor.values["quick_switch"])
        until(lambda: not editor.pending and not self.worker._pending)
        self.assertEqual(self.pad.ram(1)[5], 21)
        self.assertEqual(editor.sleepMinutes, 21)
        self.assertEqual(self.pad.slot, 1)
        self.assertEqual(self.owner.session.slot, original.slot)
        self.assertTrue(self.owner.profileDirty)
        self.assertEqual(self.owner.session.recovery, Recovery.AWAY)
        self.assertFalse(self.owner.canWriteProfile)
        self.assertEqual([c for c, _ in self.pad.history], [0xa3, 0xa0, 0xa3] * 2)
        self.assertEqual({p for c, p in self.pad.history if c == 0xa3}, {b"\x01\x01"})

    def test_failed_return_verification_keeps_drafts_until_full_recheck(self):
        self.buttons.addAction()
        self.pad.change_profile(1)
        self.app.pollProfile()
        self.finish(gpa6.Poll)
        self.assertEqual(self.owner.session.recovery, Recovery.AWAY)
        self.assertTrue(self.owner.editable)
        self.assertFalse(self.owner.canWriteProfile or self.owner.canWriteLighting)
        self.lights.effect = 2
        draft = self.owner.profile.gpa6Config.freeze()
        self.pad.change_profile(0)
        self.pad.faults[0xa3] = deque(["packet_error"])
        self.app.pollProfile()
        _, result, _, _ = self.finish(gpa6.Poll, gpa6.Read)
        self.assertIsNone(result)
        self.assertEqual(self.owner.session.recovery, Recovery.CONFLICT)
        self.assertFalse(self.nav.requestGpa6Write(self.owner, True, True))
        self.assertFalse(self.nav.requestGpa6Profile(self.owner, 2))
        self.owner.checkAgain()
        self.finish(gpa6.Read)
        self.assert_running()
        self.assertEqual(self.owner.profile.gpa6Config.freeze(), draft)
        self.assertTrue(self.owner.profileDirty and self.owner.lightingDirty)
        self.assertEqual(self.lights.effect, 2)
        self.assertFalse(any(cmd in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for cmd, _ in self.pad.history))

    def test_lost_switch_requires_reviewed_reload_without_replay(self):
        self.buttons.addAction()
        self.lights.effect = 2
        self.pad.faults[0xa2] = deque(["drop"])
        self.nav.proceed(self.nav.requestGpa6Profile(self.owner, 2))
        _, result, _, uncertain = self.finish(gpa6.Switch)
        self.assertIsNone(result)
        self.assertTrue(uncertain)
        self.assertEqual(self.owner.session.recovery, Recovery.RELOAD)
        self.assertTrue(self.owner.profileDirty and self.owner.lightingDirty)
        self.assertFalse(self.owner.ready)
        review = self.nav.requestGpa6Profile(self.owner, -1)
        self.assertTrue(review and self.nav.requiresConfirmation)
        self.assertFalse(self.submitted)
        self.nav.proceed(review)
        self.finish(gpa6.Read)
        self.assert_running()
        self.assertEqual(self.pad.slot, 2)
        self.assertFalse(self.owner.dirty)
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa2, 0xa4, 0xa7)], [0xa2])


class Apex6Session(SessionCases, MockBusTests):
    spec, driver = VARIANTS[0], Driver.APEX6


class Apex6ProSession(SessionCases, MockBusTests):
    spec, driver = VARIANTS[1], Driver.APEX6


class Vader5ProSession(SessionCases, MockBusTests):
    spec, driver = VARIANTS[2], Driver.VADER5


if __name__ == "__main__":
    unittest.main()
