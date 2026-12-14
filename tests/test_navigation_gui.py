#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Navigation reviews must survive synchronous Qt callbacks before dispatch."""
import unittest

from test_apex6_gui import MockBusTests, mock, until


class NavigationReviewTests(MockBusTests):
    def open_editor(self, code):
        self.configure((code,), (True,))
        self.launch()
        self.app.selection.info_timer.stop()
        self.app.selection.devices_timer.stop()
        self.nav = self.app.navigation
        self.profile = self.app.profile
        self.lights = self.app.lighting
        until(lambda: self.profile.canApply and self.lights.canWrite and not self.app.thread.worker._pending)
        return mock.instance("mock:pad0")

    def on_release(self, action):
        # Signal delivery is synchronous. Run once after consent is consumed,
        # before the controller or any editor can receive the action.
        def released():
            if not self.nav.validReview:
                self.nav.reviewChanged.disconnect(released)
                action()

        self.nav.reviewChanged.connect(released)

    def test_native_switch_cannot_discard_a_later_lighting_edit(self):
        pad = self.open_editor("k6")
        self.profile.nativeButtons.addAction()
        number = self.nav.requestProfile(2)
        self.assertTrue(number)
        self.on_release(lambda: setattr(self.lights, "effect", 2))
        self.nav.proceed(number)
        until(lambda: not self.app.thread.worker._pending)
        self.assertFalse(any(cmd == 0xa2 for cmd, _ in pad.history))
        self.assertEqual(pad.slot, 0)
        self.assertTrue(self.profile.dirty and self.lights.dirty)
        self.assertEqual(self.lights.effect, 2)

    def test_legacy_switch_cannot_select_or_clear_a_later_profile_edit(self):
        pad = self.open_editor("k5")
        self.profile.title = "First"
        number = self.nav.requestProfile(2)
        self.assertTrue(number)
        requests = []
        self.profile.loadRequested.connect(requests.append)
        self.on_release(lambda: setattr(self.profile, "title", "Later"))
        self.nav.proceed(number)
        until(lambda: not self.app.thread.worker._pending)
        self.assertFalse(requests)
        self.assertEqual(pad.active, 0)
        self.assertEqual(self.profile.title, "Later")
        self.assertTrue(self.profile.dirty)

    def test_close_cannot_reuse_a_superseded_then_cancelled_review(self):
        self.open_editor("k5")
        number = self.nav.prepare("close")
        self.assertTrue(number)
        nested = []

        def replace():
            nested.append(self.nav.prepare("close"))
            self.nav.cancel(nested[0])

        self.on_release(replace)
        self.assertFalse(self.nav.confirmClose(number))
        self.assertGreater(nested[0], number)
        self.assertFalse(self.nav.validReview)

    def test_preparing_a_review_cannot_return_another_destinations_consent(self):
        self.open_editor("k6")
        replacement = []

        def replace():
            if self.nav.validReview:
                self.nav.reviewChanged.disconnect(replace)
                replacement.append(self.nav.requestProfile(3))

        self.nav.reviewChanged.connect(replace)
        self.assertFalse(self.nav.requestProfile(2))
        self.assertTrue(replacement[0])
        self.assertEqual(self.nav.validReview, replacement[0])

    def test_displaced_restore_retires_its_library_review_only(self):
        self.open_editor("k6")
        library = self.app.library
        selector = self.app.devices.pad
        library.backup(selector, 0, "Desk")
        until(lambda: not library.busy)
        review = library.reviewRestore(selector, 0, library.entries[0]["id"])
        number = self.nav.reviewRestore(review)
        self.assertTrue(number)
        replacement, sent = [], []
        library.requested.connect(sent.append)
        self.on_release(lambda: replacement.append(self.nav.prepare("close")))
        self.nav.proceed(number)
        self.assertFalse(sent or library.restoring)
        self.assertFalse(library.validReview(review))
        self.assertFalse(self.nav.reviewRestore(review))
        self.assertTrue(replacement[0])
        self.assertEqual(self.nav.validReview, replacement[0])


if __name__ == "__main__":
    unittest.main()
