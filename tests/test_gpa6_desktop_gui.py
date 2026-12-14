#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One desktop review and recovery contract for both GPA6 editor adapters."""
from collections import deque
import json
import unittest
from unittest.mock import patch

from test_apex6_gui import App, MockBusTests, apex_library, mock, until, vader_packages
from test_gpa6_family import VARIANTS


class DesktopEdits(MockBusTests):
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
        storage = vader_packages if vader else apex_library
        load_recovery = vader_packages.load_config if vader else apex_library.load_backup

        controller = nav.currentGpa6
        self.assertIs(controller, (v if vader else p).gpa6Controller)
        other = (p if vader else v).gpa6Controller

        # Both bindings serve one page. Only the optional trigger scenes,
        # actuator and package formats have concrete editor components.
        for section in nav.sections:
            if section["page"] != "Gpa6Page":
                continue
            key = section["key"]
            self.assertIs(section["properties"]["controller"], controller)
            self.assertTrue(controller.featureName(key))
            if key != "vibration":
                self.assertEqual(controller.featureName(key), other.featureName(key))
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
        buttons = v.buttons if vader else p.gpa6Buttons
        revision = controller.revision
        buttons.resetButton()
        self.assertEqual(controller.revision, revision)
        buttons.addAction()
        stale = review(False, True)
        if vader:
            v.setLight("mode", 2)
        else:
            lights.effect = 2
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
        until(lambda: not (v.busy if vader else lights.writing))
        self.assertNotEqual(pad.ram(4), before[4])
        self.assertEqual(pad.ram(5), before[5])
        self.assertTrue(v.profileDirty if vader else p.dirty)
        self.assertNotIn(0xa7, changes())
        first, = directory.glob("*.json")
        backup = load_recovery(first)
        self.assertEqual(backup.freeze().blocks(), before)
        self.assertEqual(backup.source["uid"], pad.uid)

        before = {ram: pad.ram(ram) for ram in (1, 4, 5, 6)}
        consent = review(False, True)
        nav.proceed(consent)
        until(lambda: not (v.busy if vader else p.writing))
        self.assertEqual(changes().count(0xa7), 1)
        self.assertNotEqual(pad.ram(5), before[5])
        self.assertFalse(v.dirty if vader else p.dirty or lights.dirty)
        second, = set(directory.glob("*.json")) - {first}
        backup = load_recovery(second)
        self.assertEqual(backup.freeze().blocks(), before)

        pad.history.clear()
        with patch.object(storage, "publish_recovery", side_effect=OSError("read-only storage")):
            nav.proceed(review(False, True))
            until(lambda: not (v.busy if vader else p.writing))
        self.assertFalse(changes())
        self.assertIn("read-only storage", v.message if vader else app.device.error)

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
