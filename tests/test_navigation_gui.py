#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Navigation reviews must survive synchronous Qt callbacks before dispatch."""
import json
from threading import Event
import unittest
from unittest.mock import patch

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
        # Inject a synchronous subscriber to check ownership after consent.
        # The shipped page does not itself switch pads from this signal.
        def released():
            if not self.nav.validReview:
                self.nav.reviewChanged.disconnect(released)
                action()

        self.nav.reviewChanged.connect(released)

    def test_dock_cannot_dispatch_a_gpa6_command_through_the_default_picker(self):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            dict(kind="pad", code="k6", device_type=150, firmware="9.0.8.6"),
            dict(kind="dock", type=0)]}))
        self.launch()
        pad = mock.instance("mock:pad0")
        nav, owner = self.app.navigation, self.app.profile.gpa6Controller
        until(lambda: owner.canSwitch and not self.app.thread.worker._pending)
        before = pad.slot
        owner.profile.buttons.addAction()
        number = nav.requestGpa6Profile(owner, 1)
        self.assertTrue(number)
        self.app.devices.select(1)
        self.assertTrue(self.app.devices.currentIsDock)
        self.assertFalse(owner.canSwitch)
        pad.history.clear()
        nav.proceed(number)
        self.assertFalse(nav.requestProfile(1))
        self.assertFalse(nav.requestGpa6Profile(owner, 1))
        self.assertFalse(nav.requestGpa6Write(owner, False, True))
        self.app.profile.select(1)
        until(lambda: not self.app.thread.worker._pending)
        self.assertEqual(pad.slot, before)
        self.assertFalse({0xa2, 0xa4, 0xa7}.intersection(cmd for cmd, _ in pad.history))

    def check_reentrant_slot(self, code):
        pad = self.open_editor(code)
        self.nav.finishInput.connect(lambda: self.app.devices.devicesReceived([]))
        self.assertFalse(self.nav.requestProfile(2))
        self.assertFalse(self.nav.validReview)
        until(lambda: not self.app.thread.worker._pending)
        self.assertEqual(pad.slot if code == "k6" else pad.active, 0)

    def test_finishing_focused_text_cannot_redirect_a_gpa6_slot_request(self):
        self.check_reentrant_slot("k6")

    def test_finishing_focused_text_cannot_redirect_a_legacy_slot_request(self):
        self.check_reentrant_slot("k5")

    def test_gpa6_switch_cannot_discard_a_later_lighting_edit(self):
        pad = self.open_editor("k6")
        self.profile.gpa6Buttons.addAction()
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
        self.profile.gpa6Buttons.addAction()
        replacement = []

        def replace():
            if self.nav.validReview:
                self.nav.reviewChanged.disconnect(replace)
                replacement.append(self.nav.requestProfile(3))

        self.nav.reviewChanged.connect(replace)
        self.assertFalse(self.nav.requestProfile(2))
        self.assertTrue(replacement[0])
        self.assertEqual(self.nav.validReview, replacement[0])

    def test_restore_cannot_be_approved_while_a_live_test_owns_the_handle(self):
        self.open_editor("k6")
        owner = self.profile.gpa6Controller
        library = self.app.library
        library.backup(library.epoch, "Desk")
        until(lambda: not library.busy)
        entry = library.entries[0]["id"]
        review = library.reviewRestore(library.epoch, entry)
        self.assertTrue(review)
        running = Event()

        def vibrate(tick, stop, seconds):
            running.set()
            stop.wait(5)

        with patch("flydigi.drivers.feedback.ProfileVibrationTest"), \
                patch("flydigi.drivers.gpa6_live.refresh_rumble", side_effect=vibrate):
            operation = owner.live.start("vibration", 0)
            try:
                until(running.is_set)
                self.assertFalse(library.validReview(review))
                self.assertFalse(self.nav.reviewRestore(review))
                self.assertFalse(library.reviewRestore(library.epoch, entry))
            finally:
                owner.live.stop(operation)
                until(lambda: not owner.live.running)
        self.assertTrue(library.reviewRestore(library.epoch, entry))

    def test_displaced_restore_retires_its_library_review_only(self):
        self.open_editor("k6")
        library = self.app.library
        library.backup(library.epoch, "Desk")
        until(lambda: not library.busy)
        review = library.reviewRestore(library.epoch, library.entries[0]["id"])
        number = self.nav.reviewRestore(review)
        self.assertTrue(number)
        replacement, sent = [], []
        self.app.profile.gpa6.library.requested.connect(sent.append)
        self.on_release(lambda: replacement.append(self.nav.prepare("close")))
        self.nav.proceed(number)
        self.assertFalse(sent or library.restoring)
        self.assertFalse(library.validReview(review))
        self.assertFalse(self.nav.reviewRestore(review))
        self.assertTrue(replacement[0])
        self.assertEqual(self.nav.validReview, replacement[0])


if __name__ == "__main__":
    unittest.main()
