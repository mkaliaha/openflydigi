#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Macro authoring through Qt models, independent fixtures and fake hardware."""
from collections import deque
import json
import os
from pathlib import Path
import struct
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_apex6_gui import MockBusTests, QT, until
from flydigi import evdev, macros, mock
from flydigi.drivers import apex_profiles
from flydigi.codecs.gpa6 import actions, targets, blocks, macros as gpa6_macros, profile as xmul
from flydigi.codecs import legacy as legacy_codec
from flydigi.mock.apex6 import FakeApex6
from gui.app import App
from gui.models.profile import ProfileModel
from tests.fake_pad import bind_worker
from tests.qml_harness import TestPad

CASES = json.loads((Path(__file__).parent / "fixtures/apex6-macros.json").read_text())["cases"]


class MacroModelTests(unittest.TestCase):
    def setUp(self):
        self.model = ProfileModel()
        self.model.modelCode = "k6"
        self.model.setSlotCount(4)
        self.model.setActive(0)
        self.package = apex_profiles.read_config(FakeApex6())
        self.load()
        self.editor = self.model.gpa6Macros

    def load(self, blob=None):
        if blob is not None:
            self.package.mapping = xmul.MappingConfig(blob)
            version = blocks.mapping_header(blob)["version"]
            self.package.source["format_versions"][1] = int(version.replace(".", ""))
        self.model.profileLoaded(0, self.package.freeze(), "Profile 1")

    def macro(self, macro_id=None, layer=None):
        return self.model.gpa6Config.mapping.macro(
            self.editor.macroId if macro_id is None else macro_id,
            layer=self.editor.layer if layer is None else layer)

    def set_steps(self, steps):
        editor = self.editor
        while editor.stepCount:
            editor.removeStep()
        for step in steps:
            editor.addStep()
            editor.delay, editor.stepEvent = step["delay"], 1 - step["event"]
            target = actions.decode_target(actions.encode_target(gpa6_macros.step_target(step)))
            editor.target = gpa6_macros.TARGET_TYPES.index(target["type"])
            for i, (field, _, _) in enumerate(targets.CATALOG[target["type"]].fields):
                choices = editor._targets._choices(field)
                value = [v for v, _ in choices].index(target[field]) if choices else target[field]
                editor.setField(i, value)

    def test_macro_steps_leave_qt_event_dispatch_available(self):
        # PySide 6.8 looks up QObject.event while attaching the editor's first child.
        self.assertTrue(callable(self.editor.event))
        self.editor.create(3)
        self.editor.addStep()
        self.editor.stepEvent = 1
        self.assertEqual(self.editor.stepEvent, 1)
        self.assertEqual(self.editor.target_entry()["event"], 0)

    def test_gui_edits_match_all_43_complete_vendor_profiles(self):
        for case in CASES:
            with self.subTest(case=case["name"]):
                self.load(bytes.fromhex(case["before_hex"]))
                args, editor = case["args"], self.editor
                editor.layer = args.get("layer", 0)
                ids = [m["macro_id"] for m in editor._read()["macros"]]
                if args["macro_id"] not in ids:
                    editor.create(args["macro_id"])
                else:
                    editor.current = ids.index(args["macro_id"])
                if case["operation"] == "clear":
                    editor.remove()
                else:
                    if "macro_type" in args:
                        editor.mode = gpa6_macros.MODES.index(args["macro_type"])
                    if "steps" in args:
                        self.set_steps(args["steps"])
                    if "interval" in args:
                        editor.interval = args["interval"]
                    if "name" in args:
                        editor.name = args["name"]
                    self.assertFalse(editor.validation)
                    editor.commit()
                self.assertFalse(editor.error)
                self.assertFalse(editor.draftDirty)
                actual = blocks.unwrap_blob(self.model.gpa6Config.mapping.blob, b"XMUL")
                self.assertEqual(actual.hex(), case["after_hex"])

    def test_open_selection_and_legacy_calls_do_not_modify_profiles(self):
        self.load(bytes.fromhex(CASES[0]["before_hex"]))
        before = self.model._snapshot()
        for layer in range(4):
            self.editor.layer = layer
            self.editor.macroNames, self.editor.fields, self.editor.stepNames
        self.assertEqual(self.model._snapshot(), before)
        self.assertFalse(self.model.dirty)
        self.model.clear()
        self.model.modelCode = "k5"
        self.model.setActive(0)
        self.model.profileLoaded(0, legacy_codec.pack_config(legacy_codec.MappingConfig(TestPad().blobs[0])), "Legacy")
        before = self.model._snapshot()
        self.editor.create(3)
        self.editor.addStep()
        self.editor.createLayer()
        self.editor.remove()
        self.assertEqual(self.model._snapshot(), before)
        self.assertFalse(self.editor.editable)

    def test_balanced_draft_is_atomic_and_blocks_all_profile_writes(self):
        editor = self.editor
        editor.create(7)
        before = self.model._snapshot()
        sent, refused = [], []
        self.model.gpa6Controller.requested.connect(sent.append)
        self.model.saveRefused.connect(refused.append)
        editor.setField(0, 1)  # Press B, but release A until its partner is edited.
        self.assertTrue(editor.draftDirty)
        self.assertTrue(editor.validation)
        editor.commit()
        self.assertEqual(self.model._snapshot(), before)
        self.model.write(False)
        self.model.write(True)
        self.assertEqual(len(refused), 2)
        self.assertFalse(sent)
        editor.step = 1
        editor.setField(0, 1)
        self.assertTrue(editor.canCommit)
        editor.commit()
        self.assertEqual([s["key"] for s in self.macro()["steps"]], ["b", "b"])
        self.assertFalse(editor.draftDirty)

    def test_dirty_draft_cannot_switch_or_overwrite_another_definition(self):
        editor = self.editor
        editor.create(7)
        editor.duplicate(9)
        editor.step = 1
        editor.delay = 123
        before = self.model._snapshot()
        editor.current = 0
        editor.layer = 3
        editor.remove()
        editor.create(12)
        editor.duplicate(13)
        self.assertEqual((editor.macroId, editor.layer), (9, 0))
        self.assertEqual(self.model._snapshot(), before)
        self.assertEqual(editor.delay, 123)
        editor.discard()
        self.assertEqual(editor.delay, 50)
        editor.current = 0
        editor.create(7)
        self.assertIn("already used", editor.error)
        self.assertEqual(self.model._snapshot(), before)

    def test_recorded_draft_can_be_discarded_and_bad_captures_preserve_profile(self):
        editor = self.editor
        editor.create(0)
        before = self.model._snapshot()
        steps = [dict(key="rt", delay=0, event=1), dict(key="rt", delay=93, event=0)]
        for invalid in ([], steps * 17, [dict(key="home", delay=0, event=1)]):
            editor.recorded(0, 1, invalid)
            self.assertTrue(editor.error)
            self.assertFalse(editor.draftDirty)
            self.assertEqual(editor.macroId, 0)
        editor.recorded(0, 1, steps)
        self.assertTrue(editor.canCommit)
        self.assertTrue(editor.editable)
        self.assertEqual(editor.duration, 93)
        self.assertIn("Trigger", editor.stepNames[0])
        self.assertEqual(self.model._snapshot(), before)
        editor.discard()
        self.assertEqual(editor.macroId, 0)
        self.assertEqual(len(editor.macroNames), 1)
        self.assertFalse(editor.draftDirty)
        self.assertEqual(self.model._snapshot(), before)

    def test_new_id_follows_recording_and_preserves_a_free_manual_choice(self):
        editor = self.editor
        steps = [dict(key="a", delay=0, event=1), dict(key="a", delay=33, event=0)]
        editor.create(editor.newId)
        self.assertEqual(editor.newId, 1)
        self.assertTrue(editor.recorded(0, editor.nextId, steps))
        editor.commit()
        self.assertEqual(editor.newId, 2)
        editor.newId = 19
        self.assertTrue(editor.recorded(0, editor.nextId, steps))
        editor.commit()
        self.assertEqual(editor.newId, 19)
        editor.duplicate(editor.newId)
        self.assertEqual((editor.macroId, editor.newId), (19, 3))

    def test_copy_limits_ids_layers_and_names(self):
        editor = self.editor
        editor.create(255)
        editor.name = "Комбо 🐾"
        editor.commit()
        editor.duplicate(7)
        self.assertEqual(self.macro()["name"], "Комбо 🐾")
        for i in range(8):
            editor.create(i + 30)
        self.assertFalse(editor.canAdd)
        self.assertEqual(len(editor.macroNames), 10)
        before = self.model._snapshot()
        editor.create(99)
        self.assertEqual(self.model._snapshot(), before)
        editor.layer = 3
        editor.createLayer()
        self.assertTrue(editor.canAdd)
        editor.create(255)
        self.assertEqual(len(editor.macroNames), 1)
        self.assertEqual(len(self.model.gpa6Config.mapping.macros(layer=0)), 10)
        self.model.gpa6Buttons.layer = 3
        self.assertTrue(self.model.gpa6Buttons.layerExists)

    def test_name_removal_utf8_limits_and_older_formats(self):
        editor = self.editor
        editor.create(0)
        editor.name = "Комбо 🐾"
        editor.commit()
        editor.name = ""
        editor.commit()
        self.assertIsNone(self.macro()["name"])
        before = self.model._snapshot()
        editor.name = "🐾" * 64
        self.assertTrue(editor.validation)
        editor.commit()
        self.assertEqual(self.model._snapshot(), before)
        editor.discard()
        self.load(bytes.fromhex(CASES[0]["before_hex"]))
        before = self.model._snapshot()
        self.assertFalse(editor.namesSupported)
        editor.name = "Not supported"
        self.assertFalse(editor.draftDirty)
        self.assertEqual(self.model._snapshot(), before)

    def test_unsupported_body_metadata_edits_preserve_exact_record(self):
        self.editor.create(7)
        config = self.model.gpa6Config.mapping
        data, _, records, _ = config._macro_layout(0)
        start, end = records[0][1:]
        raw = bytearray(data)
        raw[start + 1], raw[start + 5] = 99, 0xa5
        raw[start + 2:start + 4] = b"\xff\xff"
        raw[start + 6:start + 11] = b"\x80\x81\x82\x83\x84"
        self.load(blocks.wrap_blob(raw))
        editor = self.editor
        self.assertFalse(editor.editable)
        self.assertEqual(editor.interval, 65535)
        self.assertIn("unknown:128", editor.stepNames[0])
        editor.fields
        before = self.model._snapshot()
        editor.mode = 0
        editor.delay = 4
        editor.target = 1
        editor.setField(0, 4)
        editor.addStep()
        editor.removeStep()
        self.assertEqual(self.model._snapshot(), before)
        editor.name = "Only name"
        editor.commit()
        changed = blocks.unwrap_blob(self.model.gpa6Config.mapping.blob, b"XMUL")
        self.assertEqual(changed[:end], raw[:end])
        editor.interval = 77
        editor.commit()
        changed = blocks.unwrap_blob(self.model.gpa6Config.mapping.blob, b"XMUL")
        self.assertEqual(changed[start + 4:end], raw[start + 4:end])
        self.assertEqual(self.macro()["interval"], 77)

    def test_nested_reference_deletion_is_refused_and_reserved_bytes_survive_edits(self):
        editor = self.editor
        editor.create(7)
        editor.create(8)
        config = self.model.gpa6Config.mapping
        data, _, records, _ = config._macro_layout(0)
        first, second = records[0][1], records[1][1]
        raw = bytearray(data)
        raw[first + 5] = 0xa5
        raw[first + 9:first + 11] = b"\xc3\x7f"
        raw[second + 7:second + 11] = bytes([30, 7, 0xa6, 0xb7])
        self.load(blocks.wrap_blob(raw))
        self.assertEqual(editor.macroId, 7)
        before = self.model._snapshot()
        editor.remove()
        self.assertIn("referenced by another macro", editor.error)
        self.assertEqual(self.model._snapshot(), before)
        editor.step = 1
        editor.delay = 73
        editor.commit()
        changed = blocks.unwrap_blob(self.model.gpa6Config.mapping.blob, b"XMUL")
        self.assertEqual(changed[first + 5], 0xa5)
        self.assertEqual(changed[first + 9:first + 11], b"\xc3\x7f")
        self.assertEqual(changed[second:], raw[second:])

    def test_ambiguous_macro_ids_show_issue_and_preserve_bytes(self):
        self.editor.create(7)
        self.editor.create(8)
        data, _, records, _ = self.model.gpa6Config.mapping._macro_layout(0)
        raw = bytearray(data)
        raw[records[1][1]] = 7
        self.load(blocks.wrap_blob(raw))
        self.assertIn("duplicate", self.editor.readIssue)
        before = self.model._snapshot()
        self.editor.create(9)
        self.editor.remove()
        self.editor.fields
        self.assertEqual(self.model._snapshot(), before)
        self.model.gpa6Buttons.addAction()
        self.assertEqual(self.editor.readIssue, "duplicate macro IDs in selected layer")

    def test_timeline_bounds_reordering_modes_and_step_limit(self):
        editor = self.editor
        editor.create(7)
        editor.step = 1
        editor.delay = 65535
        self.assertTrue(editor.canCommit)
        editor.step = 0
        editor.delay = 1
        self.assertIn("duration", editor.validation)
        editor.delay = 0
        editor.moveStep(1)
        self.assertIn("release before press", editor.validation)
        editor.moveStep(-1)
        self.assertFalse(editor.validation)
        editor.mode = 3
        self.assertTrue(editor.canCommit, editor.validation)
        editor.commit()
        self.assertEqual([step["event"] for step in self.macro()["steps"]], [1, 0])
        editor.step = 1
        editor.removeStep()
        self.assertFalse(editor.validation)
        editor.commit()
        self.assertEqual(self.macro()["type"], "press_hold")
        editor.mode = 0
        self.assertIn("missing a release", editor.validation)
        editor.discard()
        for _ in range(40):
            editor.addStep()
        self.assertEqual(editor.stepCount, 32)
        editor.discard()
        editor.removeStep()
        editor.commit()
        self.assertEqual(self.macro()["steps"], [])

    def test_delete_cleans_only_matching_layer_bindings_and_refreshes_editors(self):
        editor = self.editor
        editor.create(7)
        editor.layer = 1
        editor.createLayer()
        editor.create(7)
        config = self.model.gpa6Config.mapping.copy()
        target = dict(type="macro", macro_id=7)
        config.set_activators("a", [dict(type="simple", target=target), dict(type="timing_long", target="y")])
        config.set_activators("a", [dict(type="simple", target=target)], layer=1)
        config.set_trigger_zones("left", [dict(start=0, stop=255, target=target)])
        config.set_stick_zones("left", [dict(start=0, stop=255, dir="up", target=target)])
        self.model.setGpa6Mapping(config)
        editor.layer = 0
        editor.remove()
        config = self.model.gpa6Config.mapping
        self.assertEqual(config.activators("a"), [dict(type="timing_long", target=dict(type="btn_gamepad", id="y"))])
        self.assertEqual(config.activators("a", layer=1)[0]["target"], target)
        self.assertIsNotNone(config.macro(7, layer=1))
        self.assertFalse(self.model.gpa6Sticks.zoneNames)
        self.assertFalse(self.model.gpa6Triggers.zoneNames)
        self.assertEqual(len(self.model.gpa6Buttons.actionNames), 1)

    def test_other_edits_and_late_ack_preserve_draft_and_new_macro_changes(self):
        editor = self.editor
        editor.create(7)
        self.model.write(False)
        request = self.model.gpa6Controller.session.request
        editor.step = 1
        editor.delay = 87
        self.model.gpa6Buttons.addAction()
        self.assertEqual(editor.delay, 87)
        self.assertTrue(editor.draftDirty)
        self.assertTrue(self.model.gpa6Controller.finished(request, request.candidate))
        self.assertTrue(self.model.dirty)
        editor.commit()
        self.assertTrue(self.model.dirty)
        self.assertEqual(self.macro()["steps"][1]["delay"], 87)
        self.assertTrue(self.model.gpa6Buttons.actionNames)

    def test_external_same_macro_change_refuses_draft_commit(self):
        editor = self.editor
        editor.create(7)
        editor.interval = 20
        config = self.model.gpa6Config.mapping.copy()
        config.set_macro(7, interval=30)
        self.model.setGpa6Mapping(config)
        self.assertIn("definition changed", editor.validation)
        editor.commit()
        self.assertEqual(self.macro()["interval"], 30)
        editor.discard()
        self.assertEqual(editor.interval, 30)


class SelectedRecordingTests(MockBusTests):
    def setUp(self):
        super().setUp()
        self.configure(("k5", "k6"), (True, True))
        self.launch()
        self.legacy = mock.instance("mock:pad0")
        self.gpa6_pad = mock.instance("mock:pad1")
        self.live = self.app.profile.gpa6Controller.live

    def test_selected_id_and_layer_are_retained_and_collision_never_starts(self):
        self.select(1, self.gpa6_pad)
        editor = self.app.profile.gpa6Macros
        editor.create(7)
        editor.newId = 7
        pair = [dict(key="x", event=1, delay=0), dict(key="x", event=0, delay=50)]
        with patch.object(macros, "record_from_pad", return_value=pair) as capture:
            self.live.begin("record")
            self.assertFalse(self.live.running)
            self.assertIn("already used", self.app.device.error)
            capture.assert_not_called()
            editor.newId = 33
            self.live.begin("record")
            until(lambda: not self.live.running)
            capture.assert_called_once()
        self.assertEqual(editor.macroId, 33)
        self.assertTrue(editor.draftDirty)
        editor.commit()
        self.assertEqual(self.app.profile.gpa6Config.mapping.macro(33)["steps"], pair)

    def test_legacy_recording_drops_input_if_the_active_bank_changes_before_delivery(self):
        self.select(0, self.legacy)
        profile = self.app.profile
        before = profile._snapshot()

        def capture(ctrl, seconds, should_stop, ready, step_limit):
            ready()
            ctrl.active = 1
            return [dict(key="x", event=1, delay=0), dict(key="x", event=0, delay=50)]

        with patch.object(macros, "record_from_pad", capture):
            profile.macros.record(profile.padKeys.index("m1"))
            until(lambda: not self.app.macroRecording)
        self.assertIn("Reload", self.app.device.error)
        self.assertEqual(self.legacy.active, 1)
        self.assertEqual(profile._snapshot(), before)

    def test_gpa6_recording_drops_input_if_slot_changes_before_or_during_capture(self):
        self.select(1, self.gpa6_pad)
        self.gpa6_pad.change_profile(1)
        with patch.object(macros, "record_from_pad") as capture:
            self.live.begin("record")
            until(lambda: not self.live.running)
            capture.assert_not_called()
        controller = self.app.profile.gpa6Controller
        self.assertTrue(controller.verifyRequired)
        self.gpa6_pad.change_profile(0)
        controller.checkAgain()
        until(lambda: controller.ready)

        def capture(ctrl, seconds, should_stop, ready, step_limit):
            ready()
            ctrl.change_profile(1)
            return [dict(key="x", event=1, delay=0), dict(key="x", event=0, delay=50)]

        with patch.object(macros, "record_from_pad", capture):
            self.live.begin("record")
            until(lambda: not self.live.running)
        self.assertFalse(self.app.profile.gpa6Macros.draftDirty)
        self.assertEqual(self.gpa6_pad.slot, 1)
        self.assertIn("Reload", self.app.device.error)

    def test_gpa6_recording_drops_transient_controller_change(self):
        self.select(1, self.gpa6_pad)
        with patch.object(macros, "time") as clock:
            clock.monotonic.return_value = 10

            def capture(ctrl, seconds, should_stop, ready, step_limit):
                should_stop()
                ready()
                with patch.object(ctrl, "uid", "03" * 16):
                    clock.monotonic.return_value += .1
                    should_stop()
                return [dict(key="x", event=1, delay=0), dict(key="x", event=0, delay=50)]

            with patch.object(macros, "record_from_pad", capture):
                self.live.begin("record")
                until(lambda: not self.live.running)
        self.assertIn("UUID changed", self.app.device.error)
        self.assertFalse(self.app.profile.gpa6Macros.draftDirty)

    def test_selected_pad_supplies_each_recording_and_gpa6_stop_stages_a_draft(self):
        entered = threading.Event()
        def capture(ctrl, seconds, should_stop, ready, step_limit):
            ready()
            if ctrl is self.gpa6_pad:
                entered.set()
                deadline = time.monotonic() + 2
                while not should_stop() and time.monotonic() < deadline:
                    time.sleep(.005)
                key = "x"
            else:
                key = "b"
            return [dict(key=key, event=1, delay=0), dict(key=key, event=0, delay=80)]

        with patch.object(macros, "record_from_pad", side_effect=capture) as recorder:
            self.select(0, self.legacy)
            profile = self.app.profile
            profile.macros.record(profile.padKeys.index("m1"))
            until(lambda: not self.app.macroRecording)
            self.assertIs(recorder.call_args.args[0], self.legacy)
            self.assertEqual(profile.config.macros()[0]["steps"][0]["key"], "b")
            self.select(1, self.gpa6_pad)
            editor = profile.gpa6Macros
            editor.layer = 2
            editor.createLayer()
            before = profile._snapshot()
            self.live.begin("record")
            until(lambda: entered.is_set() and self.live.ready)
            self.live.stop(self.live.operation)
            until(lambda: not self.live.running)
            self.assertIs(recorder.call_args.args[0], self.gpa6_pad)
            self.assertEqual(profile._snapshot(), before)
            self.assertTrue(editor.canCommit)
            editor.step = 1
            editor.delay = 123
            editor.commit()
            profile.write(False)
            until(lambda: not profile.writing)
            config = xmul.MappingConfig(self.gpa6_pad.ram(5))
            self.assertEqual(config.macro(0, layer=2)["steps"], [
                dict(key="x", event=1, delay=0), dict(key="x", event=0, delay=123)])
            self.assertFalse(config.macros(layer=0))

    def test_cancel_during_save_then_capture_from_first_tap_to_step_limit(self):
        self.select(1, self.gpa6_pad)
        busy, release = threading.Event(), threading.Event()
        send = self.gpa6_pad.send

        def delayed(*args, **kwargs):
            if self.app.profile.writing and not release.is_set():
                busy.set()
                release.wait(3)
            return send(*args, **kwargs)

        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        with patch.object(self.gpa6_pad, "send", delayed), \
             patch.object(evdev, "usb_device_of_hidraw", return_value="/usb/apex"), \
             patch.object(evdev, "find_device", return_value=(f"/proc/self/fd/{read_fd}", "gamepad")), \
             patch.object(evdev, "input_belongs_to", return_value=True) as matches:
            self.app.profile.write(True)
            until(busy.is_set)
            self.live.begin("record")
            self.assertTrue(self.live.running)
            self.assertFalse(self.live.ready)
            old = self.live._stop
            self.live.stop(self.live.operation)
            self.assertFalse(self.live.running)
            self.live.begin("record")
            self.app.thread.worker.macro_recording_ready.emit(old)
            self.assertFalse(self.live.ready)
            matches.assert_not_called()
            release.set()
            until(lambda: self.live.ready)
            self.assertEqual(matches.call_count, 2)
            for i in range(34):
                sec, usec = divmod(i * 125000, 1000000)
                os.write(write_fd, struct.pack(evdev._EVENT_FMT, sec, usec, evdev.EV_KEY, evdev.BTN_X, 1 - i % 2))
                os.write(write_fd, struct.pack(evdev._EVENT_FMT, sec, usec, evdev.EV_SYN, evdev.SYN_REPORT, 0))
            until(lambda: not self.live.running)
        self.assertFalse(self.live.ready)
        editor = self.app.profile.gpa6Macros
        self.assertTrue(editor.recordingFull and editor.canCommit, editor.error)
        self.assertFalse(self.app.profile.gpa6Config.mapping.macros())
        editor.commit()
        self.assertFalse(editor.recordingFull)
        self.assertEqual(self.app.profile.gpa6Config.mapping.macro(0)["steps"],
                         [dict(key="x", event=1 - i % 2, delay=125 if i else 0) for i in range(32)])

    def test_switching_pads_discards_in_flight_capture(self):
        entered, release = threading.Event(), threading.Event()
        def capture(ctrl, seconds, should_stop, ready, step_limit):
            entered.set()
            release.wait(2)
            ready()
            return [dict(key="a", event=1, delay=0), dict(key="a", event=0, delay=100)]

        self.select(1, self.gpa6_pad)
        with patch.object(macros, "record_from_pad", side_effect=capture):
            self.live.begin("record")
            until(entered.is_set)
            self.app.devices.select(0)
            self.assertFalse(self.live.running)
            release.set()
            until(lambda: self.app.padReady and self.app.profile.loaded and self.app.profile.activeController is None)
            self.assertFalse(self.app.profile.config.macros())
            self.select(1, self.gpa6_pad)
            self.assertFalse(self.app.profile.dirty)
            self.assertEqual(self.app.profile.gpa6Macros.macroId, -1)


class MacroWorkerTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeApex6()
        self.app = App()
        self.app.start(False)
        bind_worker(self.app.thread.worker, self.pad)
        self.errors = []
        self.app.thread.worker.failed.connect(self.errors.append)
        self.app.reload()
        until(lambda: self.app.profile.loaded and self.app.lighting.loaded)

    def tearDown(self):
        self.app.shutdown()
        QT.processEvents()

    def test_combined_definition_and_bindings_apply_save_and_delete(self):
        profile = self.app.profile
        before = {ram: self.pad.ram(ram) for ram in (1, 4, 6)}
        editor = profile.gpa6Macros
        editor.create(7)
        editor.name = "Combo"
        editor.mode = 2
        editor.interval = 123
        editor.commit()
        profile.gpa6Buttons.addAction()
        profile.gpa6Buttons.target = list(targets.CATALOG).index("macro")
        profile.gpa6Triggers.addZone()
        profile.gpa6Triggers.target = list(targets.CATALOG).index("macro")
        profile.write(False)
        until(lambda: not profile.writing)
        self.assertFalse(self.errors)
        self.assertFalse(profile.dirty)
        config = xmul.MappingConfig(self.pad.ram(5))
        self.assertEqual(config.macro(7)["name"], "Combo")
        self.assertEqual(config.macro(7)["interval"], 123)
        self.assertEqual(config.activators("a")[0]["target"]["macro_id"], 7)
        self.assertEqual(config.trigger_zones("left")[0]["target"]["macro_id"], 7)
        self.assertEqual({ram: self.pad.ram(ram) for ram in before}, before)
        profile.write(True)
        until(lambda: not profile.writing)
        self.pad.power_cycle()
        self.assertEqual(self.pad.ram(5), config.blob)
        editor.remove()
        profile.write(True)
        until(lambda: not profile.writing)
        config = xmul.MappingConfig(self.pad.ram(5))
        self.assertIsNone(config.macro(7))
        self.assertIsNone(config.activators("a"))
        self.assertFalse(config.trigger_zones("left"))
        self.assertFalse(self.errors)

    def test_draft_only_reconnect_preserves_it_and_explicit_reload_discards(self):
        profile = self.app.profile
        editor = profile.gpa6Macros
        editor.create(7)
        profile.write(True)
        until(lambda: not profile.writing)
        self.assertFalse(profile.dirty)
        editor.step = 1
        editor.delay = 123
        self.assertTrue(profile.dirty)
        self.pad.change_profile(3)
        self.app.editing.read_the_rest(keep_edits=True)
        until(lambda: profile.gpa6Controller.active_slot == 3)
        self.assertEqual(editor.delay, 123)
        self.assertTrue(editor.draftDirty)
        self.assertFalse(profile.canSaveToFlash)
        self.app.reload()
        until(lambda: profile.cfgId == 3 and profile.loaded)
        self.assertFalse(editor.draftDirty)
        self.assertEqual(editor.macroId, -1)
        self.assertFalse(profile.dirty)

    def test_failed_write_retains_definition_and_releases_pending_state(self):
        profile = self.app.profile
        profile.gpa6Macros.create(7)
        before = self.pad.ram(5)
        self.pad.faults[0xa4] = deque(["error"])
        profile.write(False)
        until(lambda: not profile.writing)
        self.assertTrue(self.errors)
        self.assertTrue(profile.dirty)
        self.assertEqual(self.pad.ram(5), before)
        self.assertEqual(profile.gpa6Macros.macroId, 7)


if __name__ == "__main__":
    unittest.main()
