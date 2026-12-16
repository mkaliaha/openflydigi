#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vader active profile checks and a synthetic build outside shipped support."""
from contextlib import ExitStack
from dataclasses import replace
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
from types import MappingProxyType
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from PySide6.QtCore import QCoreApplication, QSettings
except ImportError:
    print("PySide6 not installed -- skipping synthetic Vader build tests")
    sys.exit(0)

from flydigi import gpa6, identity, mock, prefs, registry
from flydigi.application import gpa6_edit
from flydigi.application.restore import preview
from flydigi.cli import vader5 as cli
from flydigi.cli.common import Context
from flydigi.codecs.gpa6 import blocks, rules
from flydigi.domain import builds
from flydigi.domain.devices import Driver, Operation, support
from flydigi.domain.vader5_profile import Profile
from flydigi.drivers import gpa6_capture, vader5
from flydigi.drivers.access import observation, verify_handle
from flydigi.storage import vader5 as recovery
from gui.app import App
from gui.models.devices import DevicesModel
from gui.models.vader5 import Vader5Model
from test_apex6_gui import MockBusTests, until


REVISION = (130, 0x7229)
EVIDENCE = "tests/test_vader5_builds_gui.py (synthetic only)"
HARDWARE = builds.VaderBuild(0x27, (22, 110, 10), EVIDENCE)
PLAYBACK = replace(rules.VADER_7228, long_press_ms=450, evidence=EVIDENCE)


class ActiveLightingTests(MockBusTests):
    def test_poll_follows_the_running_slot_but_save_rechecks_lighting_missing_from_a1(self):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "f5", "dialect": "gpa6", "firmware": "7.2.2.8"}]}))
        pad = mock.instance("mock:pad0")
        with patch.dict(os.environ, XDG_DATA_HOME=str(self.bus.parent)), ExitStack() as stack:
            app = App()
            stack.callback(app.shutdown)
            app.navigation.activate()
            app.start()
            editor = app.vader5
            until(lambda: editor.gpa6Controller.loaded and editor.editable and not app.selection.pending_selections)
            app.selection.info_timer.stop()
            app.selection.devices_timer.stop()
            original = pad.ram(4)
            pad.configs[2][4] = blocks.encode_lighting({"base": {"mode": 0}})
            pad.change_profile(2)
            app.selection.poll_pad()
            until(lambda: not editor.gpa6.session.probe and not editor.busy)
            self.assertEqual(editor.slot, 3)
            self.assertEqual(editor.gpa6Config.lighting, pad.ram(4))
            self.assertNotEqual(editor.gpa6Config.lighting, original)
            self.assertTrue({cmd for cmd, _ in pad.history} <= {1, 4, 7, 0xa1, 0xa3})

            # A1 has no checksum for lighting. A hardware edit can therefore
            # be invisible to the next poll even on the correct profile.
            pad.configs[2][4] = original
            pad.history.clear()
            app.selection.poll_pad()
            until(lambda: not editor.gpa6.session.probe and not editor.busy)
            self.assertEqual([cmd for cmd, _ in pad.history], [0xa1])
            editor.gpa6.lights.effect = 1
            editor.gpa6Controller.write(lighting=True, save=True, revision=editor.gpa6Controller.revision)
            until(lambda: not editor.busy)
            self.assertTrue(editor.gpa6Controller.verifyRequired and editor.gpa6Controller.lightingDirty)
            self.assertFalse(editor.editable)
            self.assertEqual(pad.ram(4), original)

            number = app.navigation.requestGpa6Profile(editor.gpa6Controller, -1)
            self.assertTrue(number)
            app.navigation.proceed(number)
            until(lambda: not editor.busy)
            self.assertTrue(editor.editable and not editor.gpa6Controller.dirty)
            self.assertEqual(editor.slot, 3)
            self.assertEqual(editor.gpa6Config.lighting, original)
            self.assertFalse(any(c in (0x53, 0xa0, 0xa2, 0xa7) or (c == 0xa4 and b[0] == 2)
                                 for c, b in pad.history))
            self.assertIsNone(pad.transfer)


class BuildExtension(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        bus = self.root / "bus.json"
        bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "f5", "dialect": "gpa6", "firmware": "7.2.2.9"}]}))
        stack.enter_context(patch.dict(os.environ, {mock.ENV: str(bus), "XDG_DATA_HOME": str(self.root)}))
        mock.reset()
        stack.callback(mock.reset)
        self.pad = stack.enter_context(registry.open_pad("mock:pad0"))
        self.devices = DevicesModel(settings=prefs.Prefs(str(self.root / "games.json")),
                                    desktop=QSettings(str(self.root / "desktop.ini"), QSettings.IniFormat))
        self.editor = Vader5Model(self.devices)
        stack.callback(self.editor.gpa6Controller.shutdown)

    def enable_playback(self):
        table = MappingProxyType({**rules.VADER_BUILDS, REVISION: PLAYBACK})
        self.stack.enter_context(patch.object(rules, "VADER_BUILDS", table))

    def enable_configuration(self):
        table = MappingProxyType({**builds.VADER_CONFIG, REVISION: HARDWARE})
        self.stack.enter_context(patch.object(builds, "VADER_CONFIG", table))

    def scan(self):
        entry, = registry.list_pads(deep=True)
        self.devices.devicesReceived([entry])
        return observation(entry)

    def command(self, *args, status=0):
        out, err = StringIO(), StringIO()
        actual = cli.main(["--device", self.pad.path, *map(str, args)], Context(out, err))
        self.assertEqual(actual, status, out.getvalue() + err.getvalue())
        return err.getvalue() if actual else out.getvalue()

    def refused(self, reads=(1,)):
        self.pad.history.clear()
        observed = self.scan()
        self.assertFalse(support(observed, Operation.RESTORE).available)
        self.assertIsNone(self.devices.selected_target(Driver.VADER5))
        self.assertFalse(self.editor.available)
        self.command("show", status=1)
        self.command("save", "--slot", 1, "--yes", status=1)
        with self.pad.claim(), self.assertRaises((identity.WrongDevice, gpa6.ReloadRequired)):
            verify_handle(self.pad, expected_uid=self.pad.uid, driver=Driver.VADER5, operation=Operation.SAVE)
        self.assertEqual({cmd for cmd, _ in self.pad.history}, set(reads))

    def test_exact_configuration_evidence_is_independent_of_playback_rules(self):
        self.refused()
        self.enable_playback()
        self.refused()
        self.enable_configuration()
        self.assertTrue(support(self.scan(), Operation.EDIT).available)
        target = self.devices.selected_target(Driver.VADER5)
        self.assertEqual((target.observation.path, target.uid), (self.pad.path, self.pad.uid))
        self.assertTrue(self.editor.available)
        with self.pad.claim():
            target = verify_handle(self.pad, expected_uid=self.pad.uid,
                                   driver=Driver.VADER5, operation=Operation.RESTORE)
        self.assertEqual(target.uid, self.pad.uid)
        self.assertEqual(json.loads(self.command("show"))["uid"], self.pad.uid)
        for attribute, changed in (("main_firmware", 0x7230), ("device_type", 144), ("features", 0x37)):
            with self.subTest(attribute=attribute), patch.object(self.pad, attribute, changed):
                self.refused()

        with patch.object(self.pad, "versions", (22, 19, 10)):
            self.refused((1, 4, 7))

    def test_configuration_entry_alone_cannot_choose_an_unqualified_loader(self):
        self.enable_configuration()
        self.refused()

    def test_new_build_on_same_path_and_uid_retires_review_and_preserves_edits(self):
        self.enable_configuration()
        self.enable_playback()
        self.scan()
        self.editor.gpa6Controller.reload(self.editor.gpa6Controller.revision)
        self.editor.gpa6Controller.finished(self.editor.gpa6.session.request, self.read().freeze(), "")
        self.editor.gpa6.lights.effect = 1
        self.assertTrue(self.editor.gpa6Controller.dirty)
        previous = self.editor.gpa6Controller.revision
        self.pad.main_firmware = 0x7228
        self.scan()
        self.assertGreater(self.editor.gpa6Controller.revision, previous)
        self.assertTrue(self.editor.gpa6Controller.dirty and self.editor.gpa6Controller.verifyRequired)
        self.assertFalse(self.editor.gpa6Controller.canWriteLighting)
        self.editor.gpa6Controller.write(lighting=True, save=True, revision=previous)
        self.assertIsNone(self.editor.gpa6.session.request)

    def read(self):
        return vader5.read_config(self.pad, expected_uid=self.pad.uid)

    def test_diagnostics_cli_editor_and_batch_use_the_same_changed_timing(self):
        self.enable_configuration()
        self.enable_playback()
        self.scan()
        captured = vader5.snapshot(self.pad, expected_uid=self.pad.uid)
        mapping = captured["blocks"]["mapping"]["decoded"]
        self.assertEqual(mapping["effective_long_press_ms"], 450)
        shown = json.loads(self.command("show"))["mapping"]
        self.assertEqual(shown, json.loads(json.dumps(mapping)))
        edits = self.root / "edits.json"
        edits.write_text(json.dumps({"timing": {"long_ms": 335}}))
        self.assertIn("450 ms", self.command("show", "--preview", edits, status=1))
        pending = []
        self.editor.gpa6Controller.requested.connect(pending.append)
        self.editor.gpa6Controller.reload(self.editor.gpa6Controller.revision)
        self.editor.gpa6Controller.finished(pending.pop(), self.read().freeze(), "")
        self.assertTrue(self.editor.gpa6Controller.loaded)
        self.assertEqual(self.editor.gpa6.buttons.fixedLongPress, 450)
        self.assertEqual(self.editor.gpa6.buttons.longPress, 300)  # stored bytes did not change
        self.editor.gpa6.buttons.longPress = 335
        self.assertFalse(self.editor.gpa6Controller.dirty)

    def test_final_readback_must_match_the_reviewed_build_even_with_identical_ram(self):
        self.enable_configuration()
        self.enable_playback()
        original = self.read()
        wanted = original.copy()
        wanted.set_setting("quick_switch", not original.settings()["quick_switch"])
        snapshot = gpa6_capture.read
        publications = []

        def changed_build(*args, **kwargs):
            if publications:
                self.pad.main_firmware = 0x7228  # independently qualified, same UID and formats
            return snapshot(*args, **kwargs)

        with patch.object(gpa6_capture, "read", side_effect=changed_build):
            with self.assertRaisesRegex(gpa6.ReloadRequired, "changed after write"):
                vader5.write_config(self.pad, wanted, expected_uid=self.pad.uid,
                                    expected_slot=original.cfg_id, expected_config=original,
                                    publish_recovery=publications.append)
        self.assertEqual(len(publications), 1)
        self.assertEqual(self.read().blocks(), wanted.blocks())
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd == 0xa0], [0xa0])

    def overlap(self, current):
        # Four 400 ms presses finish before Long press starts at 450 ms.
        # The same bytes exceed the four-macro limit with 300 ms timing.
        macros, actions = [], []
        for number, key in enumerate(("a", "b", "x", "y", "lb")):
            macros.append(dict(macro_id=number, steps=[dict(key=key, event=1, delay=0),
                                                       dict(key=key, event=0, delay=400)]))
            actions.append(dict(type="simple" if number else "timing_long",
                                target=dict(type="macro", macro_id=number)))
        return gpa6_edit.edited(current, {"macros": macros,
                                            "bindings": [dict(source="m1", activators=actions)]})

    def test_restore_reviews_destination_rule_and_authorizes_only_the_rechecked_live_build(self):
        self.enable_configuration()
        self.enable_playback()
        current = self.read()
        wanted = self.overlap(current)
        self.assertFalse(wanted.playback_issues())
        portable = Profile.from_config(wanted)
        self.assertFalse(portable.playback_issues())
        self.assertFalse(portable.playback_warnings())

        path = self.root / "restore.json"
        recovery.export_config(path, wanted)
        review = preview(recovery.load_package(path), current.freeze())
        self.assertFalse(review.issues)
        self.assertEqual([step.ram for step in review.plan.steps], [5])
        with patch.object(self.pad, "main_firmware", 0x7228):
            prior = self.read()
            original = self.overlap(prior)
            self.assertEqual(original.blocks(), wanted.blocks())
            self.assertIn("4 macros", original.playback_issues()[0].message)
            with self.assertRaisesRegex(ValueError, "firmware"):
                preview(review.package, prior.freeze())

        # A re-evaluation under different playback evidence would require a
        # new review, even with no change to the package or controller bytes.
        reverted = MappingProxyType({**rules.VADER_BUILDS, REVISION: rules.VADER_7228})
        with patch.object(rules, "VADER_BUILDS", reverted):
            with self.assertRaisesRegex(ValueError, "Review the current playback warnings"):
                review.verify(recovery.load_package(path), self.read().freeze())

        # A newly opened handle must qualify the running build before publication.
        self.pad.history.clear()
        with patch.object(self.pad, "main_firmware", 0x7230), self.assertRaises(
                (identity.WrongDevice, gpa6.ProtocolError)):
            vader5.Gpa6Vader5(self.pad, self.pad.uid).restore(
                review, load=recovery.load_package, publish_recovery=lambda _: self.fail("unexpected recovery"))
        self.assertTrue({cmd for cmd, _ in self.pad.history} <= {1, 4, 7, 0xa1, 0xa3})
        publications = []
        restored = vader5.Gpa6Vader5(self.pad, self.pad.uid).restore(
            review, load=recovery.load_package, publish_recovery=publications.append)
        self.assertEqual(len(publications), 1)
        self.assertEqual(publications[0].blocks(), current.blocks())
        self.assertTrue(restored.same_baseline(wanted.freeze()))
        self.assertEqual(self.read().blocks(), wanted.blocks())
        self.assertIn(0xa4, {cmd for cmd, _ in self.pad.history})


if __name__ == "__main__":
    unittest.main()
