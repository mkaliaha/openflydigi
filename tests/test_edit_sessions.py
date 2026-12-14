#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Hardware-free, Qt-free editor event traces."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi.domain.dock import DockLights, DockSelection, DockSession
from flydigi.domain.gpa6_profile import Snapshot
from flydigi.domain.sessions import EditSession, Observation, Recovery, Review


class Profile:
    cfg_id = 0
    source = {"uid": "A"}

    def blocks(self):
        return {4: b"led", 5: b"map", 6: b"motors"}


def gpa6_snapshot(mapping=b"map", motors=b"motors", light=b"led"):
    return replace(Snapshot.capture(Profile()), values=((4, light), (5, mapping), (6, motors)))


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.editor = EditSession()
        self.editor.select("A")
        self.editor.opened(gpa6_snapshot(), 0, 0)

    def test_round_trip_supersedes_equal_request(self):
        editor = self.editor
        old = editor.submit([1])
        editor.select("B")
        editor.select("A")
        editor.opened(gpa6_snapshot(), 0, 0)
        new = editor.submit([1])
        self.assertNotEqual(old.serial, new.serial)
        self.assertIsNone(editor.finish(old.token))
        self.assertIs(new, editor.finish(new.token))
        self.assertIsNone(editor.finish(new.token))

    def test_reconnect_keeps_draft_but_revokes_authority(self):
        editor = self.editor
        editor.edited(gpa6_snapshot(b"mine"))
        editor.submit(object())
        editor.select("A", retain=True)
        self.assertEqual(editor.draft, gpa6_snapshot(b"mine"))
        self.assertTrue(editor.dirty)
        self.assertIsNone(editor.pending)
        self.assertEqual(editor.recovery, Recovery.VERIFY)
        self.assertEqual(editor.active, -1)

    def test_failed_reload_cannot_downgrade_uncertain_mutation(self):
        self.editor.failed(dispatched=True)
        self.editor.failed(conflict=True)
        self.editor.failed()
        self.assertEqual(self.editor.recovery, Recovery.RELOAD)
        self.editor.opened(gpa6_snapshot(), 0, 0)
        self.assertEqual(self.editor.recovery, Recovery.NORMAL)

    def test_late_write_after_revert_keeps_newer_draft(self):
        editor = self.editor
        submitted = gpa6_snapshot(b"submitted", b"vibration")
        editor.edited(submitted)
        job = editor.submit(object())
        editor.edited(gpa6_snapshot(b"map", b"vibration"))
        editor.finish(job.token)
        editor.verified_gpa6(gpa6_snapshot(b"normalized", b"actual"), submitted=job.candidate, written=(5, 6))
        self.assertEqual(editor.draft, gpa6_snapshot(b"map", b"actual"))
        self.assertEqual(editor.baseline, gpa6_snapshot(b"normalized", b"actual"))
        self.assertEqual(editor.dirty_domains, {5})

    def test_incidental_change_adopts_clean_and_locks_conflicting_domain(self):
        editor = self.editor
        editor.edited(gpa6_snapshot(b"mine"))
        observed = gpa6_snapshot(b"external", b"new", b"applied")
        merge = editor.verified_gpa6(observed, submitted=editor.draft, written=(4,))
        self.assertEqual(merge.conflicting, {5})
        self.assertEqual(editor.draft, gpa6_snapshot(b"mine", b"new", b"applied"))
        self.assertEqual(editor.baseline, observed)
        self.assertEqual(editor.recovery, Recovery.CONFLICT)

    def test_uncommitted_macro_is_a_real_edit(self):
        self.editor.edited(gpa6_snapshot(), child_dirty=True)
        self.assertTrue(self.editor.dirty)
        self.editor.verified_gpa6(gpa6_snapshot(b"external"))
        self.assertEqual(self.editor.recovery, Recovery.CONFLICT)
        self.assertEqual(self.editor.draft, gpa6_snapshot())

    def test_incidental_normalization_keeps_local_domain_without_conflict(self):
        self.editor.edited(gpa6_snapshot(b"draft"))
        self.editor.verified_gpa6(gpa6_snapshot(b"normalized"), before=gpa6_snapshot())
        self.assertEqual(self.editor.recovery, Recovery.NORMAL)
        self.assertEqual(self.editor.dirty_domains, {5})

    def test_other_slot_write_is_never_accepted(self):
        with self.assertRaises(ValueError):
            self.editor.verified_gpa6(replace(gpa6_snapshot(), slot=1))
        self.assertEqual(self.editor.baseline, gpa6_snapshot())

    def test_repeated_conflicting_probe_cannot_unlock_a_draft(self):
        editor = self.editor
        editor.edited(gpa6_snapshot(b"draft"))
        probe = editor.submit(object(), background=True)
        self.assertIsNone(editor.request)
        self.assertIs(editor.finish(probe.token), probe)
        self.assertEqual(editor.review_external(gpa6_snapshot(b"changed"), verification=False), Review.CONFLICT)
        self.assertEqual(editor.review_external(gpa6_snapshot(b"changed"), verification=True), Review.CONFLICT)
        self.assertEqual(editor.baseline, gpa6_snapshot())
        self.assertEqual(editor.recovery, Recovery.CONFLICT)
        self.assertEqual(editor.review_external(gpa6_snapshot(), verification=True), Review.KEEP)
        self.assertEqual(editor.recovery, Recovery.NORMAL)

    def test_clean_domain_can_be_adopted_on_full_read(self):
        editor = self.editor
        editor.edited(gpa6_snapshot(b"draft"))
        self.assertEqual(editor.review_external(gpa6_snapshot(light=b"changed"), verification=False), Review.MERGE)

    def test_gpa6_poll_compares_only_qualified_fingerprints(self):
        editor = self.editor
        editor.active = editor.slot
        status = (0, 0, 0, 0, 0, 0)
        self.assertEqual(editor.observe_gpa6(status, mapping_crc=False), Observation.IGNORE)
        self.assertEqual(editor.observe_gpa6(status), Observation.READ)
        self.assertEqual(editor.observe_gpa6((1, *status[1:]), mapping_crc=False), Observation.READ)
        self.assertEqual(editor.baseline, gpa6_snapshot())

        live = replace(gpa6_snapshot(), values=((1, b"\x01\0global"), *gpa6_snapshot().values))
        editor.opened(live, 0, 0)
        self.assertEqual(editor.observe_gpa6(status, mapping_crc=False, global_crc=False), Observation.IGNORE)
        self.assertEqual(editor.observe_gpa6(status, mapping_crc=False), Observation.READ)

    def test_draft_switch_back_verifies_all_blocks_even_when_a1_matches(self):
        for owner in ("profile", "child", "independent"):
            with self.subTest(owner=owner):
                editor = EditSession()
                editor.opened(gpa6_snapshot(), 0, 0)
                editor.active = editor.slot
                editor.edited(gpa6_snapshot(b"edit") if owner == "profile" else gpa6_snapshot(),
                              child_dirty=owner == "child")
                extra = frozenset({4}) if owner == "independent" else frozenset()
                prior = editor.draft
                checksums = (int.from_bytes(gpa6_snapshot().block(5)[2:4], "little"), 0, 0, 0, 0)
                away = (1, *checksums)
                back = (0, *checksums)
                self.assertEqual(editor.observe_gpa6(away, independent=extra), Observation.AWAY)
                self.assertEqual(editor.observe_gpa6(away, independent=extra), Observation.IGNORE)
                self.assertEqual(editor.observe_gpa6(back, independent=extra), Observation.READ)
                self.assertEqual(editor.recovery, Recovery.AWAY)
                self.assertEqual(editor.review_external(gpa6_snapshot(motors=b"changed"), verification=True,
                                                        independent=extra), Review.CONFLICT)
                self.assertEqual(editor.draft, prior)
                self.assertEqual(editor.observe_gpa6(back, independent=extra), Observation.IGNORE)
                self.assertEqual(editor.observe_gpa6(away, independent=extra), Observation.IGNORE)
                self.assertEqual(editor.recovery, Recovery.CONFLICT)

    def test_a_status_or_full_verification_cannot_authorize_an_uncertain_write(self):
        editor = self.editor
        editor.failed(dispatched=True)
        self.assertEqual(editor.observe_gpa6((1, 0, 0, 0, 0, 0)), Observation.IGNORE)
        for observed in (gpa6_snapshot(), gpa6_snapshot(b"external"), replace(gpa6_snapshot(), slot=1)):
            self.assertEqual(editor.review_external(observed, verification=True), Review.CONFLICT)
            self.assertEqual(editor.recovery, Recovery.RELOAD)
            self.assertEqual(editor.baseline, gpa6_snapshot())

    def test_a_failed_background_read_allows_one_automatic_verification(self):
        editor = self.editor
        editor.active = editor.slot
        editor.edited(gpa6_snapshot(b"mine"))
        status = (editor.slot, 0, 0, 0, 0, 0)
        editor.failed(verification=True)
        self.assertEqual(editor.recovery, Recovery.VERIFY)
        self.assertEqual(editor.observe_gpa6(status, mapping_crc=False), Observation.READ)
        editor.failed(verification=True)
        self.assertEqual(editor.recovery, Recovery.CONFLICT)
        self.assertEqual(editor.observe_gpa6(status), Observation.IGNORE)
        self.assertEqual(editor.draft, gpa6_snapshot(b"mine"))

    def test_stage_ledger_uses_raw_bank_and_content(self):
        editor = self.editor
        editor.opened(b"one", 0, 4)
        editor.edited(b"two")
        editor.verified_bytes(b"two", saved=False, contents=b"same")
        self.assertFalse(editor.saved or editor.dirty)
        editor.opened(b"two", 0, 0, contents=b"same")
        self.assertTrue(editor.saved)
        editor.opened(b"another tag", 0, 4, contents=b"same")
        self.assertFalse(editor.saved)
        editor.opened(b"external", 0, 4, contents=b"different")
        self.assertTrue(editor.saved)


class DockSessionTests(unittest.TestCase):
    def setUp(self):
        self.initial = DockLights(1, 50, 2, 0, ((0, 0, 255),))
        self.session = DockSession(DockSelection("A"), self.initial)
        self.session.lighting_read(self.initial)

    def test_old_status_and_duplicate_completion_cannot_replace_newer_intent(self):
        session = self.session
        session.refresh()
        first = session.toggle("led_sync", True)
        self.assertIsNone(session.toggle("led_sync", False))
        second = session.complete_switch(first, True)
        self.assertFalse(session.switch("led_sync"))
        self.assertTrue(second.previous)
        self.assertIsNone(session.complete_switch(first, False))
        session.complete_switch(second, False)
        session.switches_read({"led_sync": False})
        self.assertTrue(session.switch("led_sync"))
        session.refresh()
        session.switches_read({"led_sync": False})
        self.assertFalse(session.switch("led_sync"))

    def test_reselection_claims_a_new_owner_even_for_the_same_uid(self):
        old = self.session
        latest = DockSession(DockSelection(old.selector), self.initial)
        for request in (old.refresh(), old.start_upload(), old.toggle("led_sync", True)):
            self.assertIs(request.selection, old.selection)
            self.assertIsNot(request.selection, latest.selection)
            self.assertEqual(request.selector, latest.selector)

    def test_confirmed_transfer_supersedes_only_the_lighting_part_of_an_older_read(self):
        session = self.session
        previous = session.refresh()
        session.draft = newer = replace(self.initial, brightness=89)
        request = session.start_upload()
        session.finish_upload(request, True, newer)
        session.lighting_read(self.initial, previous)
        self.assertEqual(session.draft, newer)
        session.lighting_read(self.initial, session.refresh())
        self.assertEqual(session.draft, self.initial)

    def test_ack_and_read_preserve_a_revert(self):
        session = self.session
        session.draft = sent = replace(self.initial, brightness=80)
        request = session.start_upload()
        session.draft = self.initial
        session.finish_upload(request, True)
        session.lighting_read(sent)
        self.assertEqual(session.draft, self.initial)
        self.assertEqual(session.observed, sent)
        self.assertTrue(session.dirty)
        self.assertFalse(DockSession(DockSelection("A"), self.initial).finish_upload(request, True))


if __name__ == "__main__":
    unittest.main()
