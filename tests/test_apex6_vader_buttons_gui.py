#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vader 7.2.2.8 playback limits in the shared desktop button editor."""
import json
import os
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_apex6_gui import MockBusTests, QUrl, until
from flydigi import mock
from flydigi.storage import vader5 as backup, vader5_library
from flydigi.codecs.gpa6 import blocks, macros as gpa6_macros, migration, profile as xmul


class VaderButtonTests(MockBusTests):
    def setUp(self):
        super().setUp()
        data = patch.dict(os.environ, XDG_DATA_HOME=str(self.bus.parent))
        data.start()
        self.addCleanup(data.stop)
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k6"}, {"code": "f5", "dialect": "gpa6"}]}))
        self.pad = mock.instance("mock:pad1")
        self.pad.configs[0][5] = xmul.timing(self.pad.ram(5), long_ms=725)
        self.launch()
        self.assertEqual(self.app.profile.gpa6Buttons.fixedLongPress, 0)
        self.editor = self.app.vader5
        self.owner = self.editor.gpa6Controller
        self.app.devices.select(1)
        self.owner.reload(self.owner.revision)
        until(lambda: not self.editor.busy)
        self.assertTrue(self.editor.editable, self.owner.message)
        self.buttons = self.editor.gpa6.buttons
        self.buttons.source = self.buttons.sourceNames.index("C")

    def load_mapping(self, mapping):
        self.pad.configs[0][5] = bytes(mapping.blob)
        self.owner.reload(self.owner.revision)
        until(lambda: not self.editor.busy)
        self.assertTrue(self.editor.editable, self.owner.message)

    def test_overview_uses_vader_button_names(self):
        b = self.buttons
        b.addAction()
        b.source = b.sourceNames.index("M5")
        b.addAction()
        self.assertEqual(b.sourceLabels[14:16], ["C → A", "Z"])
        self.assertEqual(b.sourceLabels[-2:], ["M5 → A", "M6"])
        self.assertEqual(b.overrideSummary, "2 overrides · C, M5")

    def test_stuck_outputs_refused_in_either_edit_order(self):
        b = self.buttons
        b.layer = 1
        b.createLayer()
        b.layer = 0
        for output, activators in (("Turbo button", ("On press", "On release", "Single press")),
                                   ("Toggle Shift layer", ("On release",))):
            for when in activators:
                with self.subTest(output=output, when=when):
                    b.addAction()
                    b.activator = b.activatorNames.index(when)
                    before = self.editor.gpa6Config.blocks()
                    b.target = b.targetNames.index(output)
                    self.assertIn("after release", b.error)
                    self.assertEqual(self.editor.gpa6Config.blocks(), before)
                    self.assertEqual(b.target, 0)
                    b.activator = 0
                    b.target = b.targetNames.index(output)
                    before = self.editor.gpa6Config.blocks()
                    b.activator = b.activatorNames.index(when)
                    self.assertIn("after release", b.error)
                    self.assertEqual(self.editor.gpa6Config.blocks(), before)
                    self.assertEqual(b.activator, 0)
                    b.resetButton()

    def test_shift_destination_requires_an_existing_shift_layer_and_base_source(self):
        b = self.buttons
        b.addAction()
        for label in ("Hold Shift layer", "Toggle Shift layer"):
            b.target = b.targetNames.index(label)
            self.assertIn("Create a Shift layer", b.error)
            self.assertEqual(b.target, 0)
        b.layer = 2
        b.createLayer()
        b.addAction()
        b.target = b.targetNames.index("Hold Shift layer")
        self.assertIn("Base", b.error)
        self.assertEqual(b.target, 0)
        b.layer = 0
        b.target = b.targetNames.index("Toggle Shift layer")
        self.assertEqual(b.field(0)["choices"], ["Shift 1", "Shift 2"])
        b.setField(0, 1)
        self.assertEqual(self.editor.gpa6Config.mapping.activators("c")[0]["target"]["layer_id"], 2)

    def test_timed_toggle_shift_advises_without_refusing_the_gesture(self):
        b = self.buttons
        b.layer = 1
        b.createLayer()
        b.layer = 0
        b.addAction()
        for when in ("Long press", "Double press"):
            b.activator = b.activatorNames.index(when)
            b.target = b.targetNames.index("Toggle Shift layer")
            self.assertFalse(b.error)
            self.assertIn(when, b.playbackWarning)
            self.assertIn("return to Base", b.playbackWarning)
            b.target = b.targetNames.index("Hold Shift layer")
            self.assertFalse(b.playbackWarning)
        b.activator = b.activatorNames.index("While held")
        b.target = b.targetNames.index("Toggle Shift layer")
        self.assertFalse(b.playbackWarning)
        b.activator = b.activatorNames.index("Single press")
        self.assertIn("re-enter", b.playbackWarning)
        b.target = b.targetNames.index("Hold Shift layer")
        for when in ("On release", "Single press"):
            b.activator = b.activatorNames.index(when)
            self.assertFalse(b.error)
            self.assertIn("alternates", b.playbackWarning)

    def test_pulse_warning_tracks_macro_draft_and_commit(self):
        m, b = self.editor.gpa6.macros, self.buttons
        m.create(7)
        b.addAction()
        b.target = b.targetNames.index("Macro")
        b.activator = b.activatorNames.index("On press")
        self.assertFalse(m.playbackWarning or b.playbackWarning)
        m.mode = 1  # loop while held and stop immediately
        m.delay = 19
        self.assertIn("before the first", m.playbackWarning)
        self.assertEqual(m.macroRows[0]["warning"], m.playbackWarning)
        self.assertFalse(b.playbackWarning)
        m.commit()
        self.assertIn("19 ms", b.playbackWarning)
        self.assertIn("19 ms", m.macroRows[0]["warning"])
        b.activator = b.activatorNames.index("While held")
        self.assertFalse(m.playbackWarning or b.playbackWarning or m.macroRows[0]["warning"])

    def test_immediate_shift_advice_clears_when_hold_is_delayed(self):
        b = self.buttons
        b.layer = 1
        b.createLayer()
        b.layer = 0
        b.addAction()
        b.activator = b.activatorNames.index("Single press")
        b.addAction()
        b.target = b.targetNames.index("Hold Shift layer")
        self.assertFalse(b.error)
        self.assertIn("Long press", b.playbackWarning)
        b.activator = b.activatorNames.index("Long press")
        self.assertFalse(b.playbackWarning)
        b.activator = b.activatorNames.index("While held")
        b.target = b.targetNames.index("Toggle Shift layer")
        b.action = 0
        b.activator = b.activatorNames.index("Toggle")
        self.assertFalse(b.error)
        self.assertIn("after two presses", b.playbackWarning)

    def test_stick_release_at_nonzero_position_stays_a_repairable_draft(self):
        m = self.editor.gpa6.macros
        m.create(7)
        for step in (0, 1):
            m.step = step
            m.target = m.targetNames.index("Left stick")
            m.setField(0, 127)
        self.assertFalse(m.canCommit)
        self.assertIn("Release centres", m.validation)
        self.assertIn("Release centres", m.playbackWarning)
        m.setField(0, 0)
        self.assertTrue(m.canCommit)
        m.stepEvent = 0  # centred Press also releases
        self.assertTrue(m.canCommit)
        self.assertFalse(m.playbackWarning)

    def test_retime_and_copy_preserve_stored_stick_releases(self):
        original = self.editor.gpa6Config.mapping.copy()
        stick = dict(type="simulate_joystick_left", axis_x=127, axis_y=0)
        press = dict(event=1, delay=0, target=stick)
        release = dict(event=0, delay=20, target=dict(stick, axis_x=-40))
        centre = dict(release, target=dict(stick, axis_x=0))
        original.set_macro(1, steps=[press, centre])
        data, _, [(_, start, end)], _ = original._macro_layout(0)
        for web in (False, True):
            with self.subTest(web=web):
                # The older web convention needs one more centred step.
                steps = [press, release] + ([centre] if web else [])
                record = bytearray(gpa6_macros.encode_record(1, steps, "press_once", 0, web_balance=web))
                record[5], record[17] = 0x79, 0x52  # reserved header and release bytes
                original.blob[:] = blocks.wrap_blob(data[:start] + record + data[end:])
                self.load_mapping(original)
                m = self.editor.gpa6.macros
                m.step = 1
                m.delay = 45
                self.assertTrue(m.canCommit, m.validation)
                m.commit()
                self.assertIn("Release centres", m.playbackWarning)
                m.duplicate(2)
                self.assertEqual(m.macroId, 2, m.error)
                record[18] = 45  # cumulative times
                if web:
                    record[25] = 65
                body, _, records, _ = self.editor.gpa6Config.mapping._macro_layout(0)
                self.assertEqual([body[a:b] for _, a, b in records], [record, b"\x02" + record[1:]])
                m.step = 1
                m.setField(0, 42)
                self.assertFalse(m.canCommit)
                self.assertIn("Release centres", m.validation)
                m.discard()
                m.step = 0
                m.stepEvent = 1  # converting a Press to Release at unchanged coordinates
                self.assertIn("Release centres", m.validation)

    def test_removing_an_earlier_tap_keeps_the_stored_stick_release(self):
        cfg = self.editor.gpa6Config.mapping.copy()
        tap = [dict(key="a", event=e, delay=20) for e in (1, 0)]
        stick = [dict(event=e, delay=20, target=dict(type="simulate_joystick_right", axis_x=0, axis_y=y))
                 for e, y in ((1, -127), (0, -127), (1, 0))]
        cfg.set_macro(1, tap + stick)
        data, _, [(_, start, end)], _ = cfg._macro_layout(0)
        raw = bytearray(data)
        raw[start + 24:end:7] = b"\x71\x72\x73"  # reserved bytes of all three stick targets
        cfg.blob[:] = blocks.wrap_blob(raw)
        self.load_mapping(cfg)
        m = self.editor.gpa6.macros
        m.removeStep()
        m.removeStep()
        self.assertTrue(m.canCommit, m.validation)
        m.commit()
        self.assertIn("Release centres", m.playbackWarning)
        result = self.editor.gpa6Config.mapping
        self.assertEqual(result.macro(1)["steps"], stick)
        data, _, [(_, start, end)], _ = result._macro_layout(0)
        self.assertEqual(data[start + 10:end:7], b"\x71\x72\x73")

    def test_space_station_recordings_at_the_step_limit_survive_switch_backup_and_edit(self):
        # Space Station 5.0.3.10 stops on the 32nd event. Fifteen A taps
        # followed by A+B lack both releases. Hold records only the presses.
        mapping = xmul.MappingConfig(migration.upgrade_to_110(self.pad.ram(5)))
        mapping.set_macro(0, [])
        mapping.set_activators("m1", [dict(type="simple", target=dict(type="macro", macro_id=0))])
        data, _, [(_, start, end)], _ = mapping._macro_layout(0)
        m = self.editor.gpa6.macros
        chord = [(i % 2, 0, i * 40) for i in range(31)] + [(0, 1, 1240)]
        for slot, mode, events, reason in ((2, 0, chord, "without all releases"),
                                           (3, 3, [(0, 0, 0)] * 32, "repeated presses")):
            with self.subTest(slot=slot):
                record = bytes([0, mode, 0, 0, len(events), 0]) + b"".join(
                    struct.pack("<BBBxxH", event, 0, button, ms) for event, button, ms in events)
                blob = blocks.wrap_blob(data[:start] + record + data[end:])
                self.pad.configs[slot - 1][5] = self.pad.stored_configs[slot - 1][5] = blob
                self.owner.switch(slot - 1, self.owner.revision)
                until(lambda: not self.editor.busy)
                self.assertEqual(self.editor.slot, slot, self.owner.message)
                self.assertTrue(self.editor.editable)
                saved = backup.unpack_config(backup.pack_config(self.editor.gpa6Config))
                self.assertEqual(saved.blocks()[5], blob)
                self.assertIn(reason, m.playbackWarning)
                self.buttons.doublePress = 350
                self.owner.write(lighting=False, save=True, revision=self.owner.revision)
                until(lambda: not self.editor.busy)
                self.assertEqual(self.pad.ram(5), xmul.timing(blob, double_ms=350))
                m.duplicate(1)
                self.assertEqual(m.macroId, 1, m.error)
                self.assertIn(reason, m.playbackWarning)
                body, _, records, _ = self.editor.gpa6Config.mapping._macro_layout(0)
                self.assertEqual([body[a:b] for _, a, b in records], [record, b"\x01" + record[1:]])
                m.step = 31
                m.delay += 1
                self.assertIn(reason, m.playbackWarning)
                self.assertTrue(m.canCommit, m.validation)
                m.commit()
                self.owner.write(lighting=False, save=True, revision=self.owner.revision)
                until(lambda: not self.editor.busy)
                result = xmul.MappingConfig(self.pad.ram(5))
                self.assertEqual(result.macro(0), saved.mapping.macro(0))
                self.assertEqual(result.macro(1)["steps"][-1]["delay"], 1 + result.macro(0)["steps"][-1]["delay"])
        # A capped recording remains repairable.
        self.owner.switch(1, self.owner.revision)
        until(lambda: not self.editor.busy)
        m.step = 31
        m.removeStep()
        m.removeStep()
        self.assertTrue(m.canCommit, m.validation)
        m.commit()
        self.assertEqual(len(self.editor.gpa6Config.mapping.macro(0)["steps"]), 30)

    def test_multiple_legacy_macros_can_be_repaired_before_writing(self):
        mapping = self.editor.gpa6Config.mapping.copy()
        for i, key in enumerate(("m1", "m2")):
            mapping.set_macro(i, [dict(key=key, event=e, delay=20) for e in (1, 0)])
            mapping.set_activators(key, [dict(type="simple", target=dict(type="macro", macro_id=i))])
        self.load_mapping(mapping)
        m = self.editor.gpa6.macros
        for i in (0, 1):
            m.current = i
            for step in (0, 1):
                m.step = step
                m.setField(0, 2)  # replace the unsupported output with X
            self.assertTrue(m.canCommit, m.validation)
            m.commit()
            self.assertFalse(m.draftDirty)
            if i == 0:
                self.assertTrue(self.editor.gpa6.mappingIssue)
                self.owner.write(lighting=False, save=True, revision=self.owner.revision)
                self.assertFalse(self.editor.busy)
                self.assertEqual(self.pad.ram(5), mapping.blob)
        self.assertFalse(self.editor.gpa6.mappingIssue)
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        until(lambda: not self.editor.busy)
        saved = xmul.MappingConfig(self.pad.ram(5))
        for i, key in enumerate(("m1", "m2")):
            self.assertEqual(saved.activators(key), mapping.activators(key))
            self.assertEqual([s["key"] for s in saved.macro(i)["steps"]], ["x", "x"])

    def test_refused_additions_leave_the_current_selections_intact(self):
        mapping = self.editor.gpa6Config.mapping.copy()
        for i, key in enumerate(("x", "y")):
            mapping.set_macro(i, [dict(key=key, event=e, delay=20) for e in (1, 0)])
        mapping.set_activators("m1", [dict(type="simple", target="m1")])
        mapping.set_activators("c", [dict(type="simple", target=k) for k in "xya"])
        mapping.set_trigger_zones("left", [dict(start=64, stop=180, target=k) for k in "xya"])
        self.load_mapping(mapping)
        m, b, t = self.editor.gpa6.macros, self.buttons, self.editor.gpa6.triggers
        m.current = m.step = 1
        for add in (m.duplicate, m.create):
            add(2)
            self.assertIn("refused", self.owner.message)
            self.assertEqual((m.current, m.step), (1, 1))
        self.assertFalse(m.beginCreate(2))
        self.assertIn("refused", m.error)
        self.assertEqual((m.current, m.step), (1, 1))
        b.source = b.sourceNames.index("C")
        b.action = 1
        b.addAction()
        self.assertEqual(b.action, 1)
        t.zone = 0
        t.addZone()
        self.assertEqual(t.zone, 0)
        self.assertFalse(self.owner.dirty)
        self.assertEqual(self.editor.gpa6Config.mapping.blob, mapping.blob)
        b.source = b.sourceNames.index("M1")
        b.resetButton()
        b.source = b.sourceNames.index("C")
        b.addAction()
        t.addZone()
        m.duplicate(2)
        self.assertEqual((b.action, t.zone, m.current, m.step), (3, 3, 2, 0))

    def test_exact_legacy_fields_labels_and_repair(self):
        mapping = self.editor.gpa6Config.mapping.copy()
        keyboard = dict(type="btn_keyboard", key_id=255, modifier=0)
        turbo = dict(type="turbo_gamepad", button_id="x", turbo_interval_10ms=6554)
        mapping.set_activators("c", [dict(type="simple", target=t) for t in (keyboard, turbo, "m5", "m6")])
        self.load_mapping(mapping)
        b = self.buttons
        b.source = b.sourceNames.index("C")
        self.assertEqual([f["value"] for f in b.fields], [255, 0])
        self.assertIn("modifier", b.field(0)["warning"])
        self.assertEqual(b.field(0)["maximum"], 254)
        self.assertEqual(b.field(1)["minimum"], 1)
        b.action = 1
        self.assertEqual(b.field(1)["value"], 65540)
        self.assertIn("65530", b.field(1)["warning"])
        b.setField(1, 65535)
        self.assertTrue(b.error)
        for index, name in ((2, "M5"), (3, "M6")):
            b.action = index
            self.assertIn(name, b.actionNames[index])
            self.assertEqual(b.field(0)["storedLabel"], name)
            self.assertNotIn(name, b.field(0)["choices"])
            self.assertIn(name, b.field(0)["warning"])
        self.assertFalse(self.owner.dirty)
        self.assertEqual(mapping.blob, self.editor.gpa6Config.mapping.blob)
        for index, field, value in ((0, 1, 2), (1, 1, 65530), (2, 0, 0), (3, 0, 1)):
            b.action = index
            b.setField(field, value)
            self.assertFalse(b.field(field)["warning"])
        self.assertFalse(self.editor.gpa6.mappingIssue)
        self.assertEqual([a["target"] for a in self.editor.gpa6Config.mapping.activators("c")], [
            dict(keyboard, modifier=2), dict(turbo, turbo_interval_10ms=6553),
            dict(type="btn_gamepad", id="a"), dict(type="btn_gamepad", id="b")])

    def test_key_defaults_and_consumer_id_choices_in_all_target_editors(self):
        self.buttons.addAction()
        self.editor.gpa6.triggers.addZone()
        self.editor.gpa6.sticks.addZone()
        self.editor.gpa6.macros.create(0)
        for editor in (self.buttons, self.editor.gpa6.triggers, self.editor.gpa6.sticks, self.editor.gpa6.macros):
            with self.subTest(editor=editor):
                editor.target = editor.targetNames.index("Keyboard key")
                self.assertEqual([f["value"] for f in editor.fields], [4, 0])
                editor.setField(1, 2)
                editor.setField(0, 0)
                self.assertEqual([f["value"] for f in editor.fields], [0, 2])
                fields = editor.targetFields
                self.assertEqual(fields.keyboardKey, "No key")
                fields.setKeyboard(0, 0)
                self.assertTrue(editor.error)
                self.assertEqual([f["value"] for f in editor.fields], [0, 2])
                fields.setKeyboard(40, 0)
                self.assertEqual(fields.keyboardKey, "Enter")
                self.assertEqual([f["value"] for f in editor.fields], [40, 0])
                fields.setKeyboard(255, 0)
                self.assertTrue(editor.error)
                self.assertEqual([f["value"] for f in editor.fields], [40, 0])
                editor.target = editor.targetNames.index("Consumer key")
                fields.setKeyboard(4, 2)
                self.assertEqual(fields.keyboardKey, "")
                self.assertEqual(editor.fields[0]["choices"], [str(i) for i in (*range(13), *range(100, 113))])
                editor.setField(0, 13)
                self.assertEqual(editor.fields[0]["value"], 100)

    def test_keyboard_bindings_survive_save_reload_and_an_unrelated_change(self):
        mapping = self.editor.gpa6Config.mapping.copy()
        unknown = dict(type="btn_keyboard", key_id=241, modifier=0xa5)
        mapping.set_activators("c", [dict(type="simple", target=unknown)])
        self.load_mapping(mapping)
        b = self.buttons
        b.source = b.sourceNames.index("C")
        self.assertEqual(b.targetFields.keyboardKey, "Usage 241")
        self.assertIn("Left Ctrl + Left Alt + Right Shift + Right Meta + Usage 241", b.actionNames[0])
        self.assertFalse(self.owner.dirty)
        b.source = b.sourceNames.index("M1")
        b.addAction()
        b.target = b.targetNames.index("Keyboard key")
        b.targetFields.setKeyboard(4, 2)
        for zone in (self.editor.gpa6.sticks, self.editor.gpa6.triggers):
            zone.addZone()
            zone.target = zone.targetNames.index("Keyboard key")
            zone.targetFields.setKeyboard(89, 0x40)
            self.assertIn("Right Alt + Numpad 1", zone.zoneNames[0])
        for unrelated_edit in (False, True):
            if unrelated_edit:
                b.source = b.sourceNames.index("M2")
                b.addAction()
                self.assertTrue(self.owner.dirty)
            self.owner.write(lighting=False, save=True, revision=self.owner.revision)
            until(lambda: not self.editor.busy)
            saved = xmul.MappingConfig(self.pad.stored_configs[0][5])
            self.assertEqual(saved.activators("c")[0]["target"], unknown)
            self.assertEqual(saved.activators("m1")[0]["target"], dict(type="btn_keyboard", key_id=4, modifier=2))
            for zone in (saved.stick_zones("left")["zones"][0], saved.trigger_zones("left")[0]):
                self.assertEqual(zone["target"], dict(type="btn_keyboard", key_id=89, modifier=0x40))
            self.load_mapping(saved)
            b.source = b.sourceNames.index("M1")
            self.assertEqual(b.sourceLabels[b.source], "M1 → Keyboard · Left Shift + A")
            self.assertEqual([f["value"] for f in b.fields], [4, 2])
            self.assertFalse(self.owner.dirty)

    def test_switching_paired_outputs_preserves_shift_and_analog_values_on_save(self):
        b, sticks, triggers = self.buttons, self.editor.gpa6.sticks, self.editor.gpa6.triggers
        b.layer = 3
        b.createLayer()
        b.layer = 0
        b.addAction()
        b.target = b.targetNames.index("Hold Shift layer")
        b.setField(0, b.field(0)["choices"].index("Shift 3"))
        sticks.addZone()
        sticks.target = sticks.targetNames.index("Left trigger")
        sticks.setField(0, 105)
        triggers.addZone()
        triggers.target = triggers.targetNames.index("Left stick")
        triggers.setField(0, 80)
        triggers.setField(1, -40)
        for side, mode in (("Right", "Toggle"), ("Left", "Hold")):
            b.target = b.targetNames.index(f"{mode} Shift layer")
            sticks.target = sticks.targetNames.index(f"{side} trigger")
            triggers.target = triggers.targetNames.index(f"{side} stick")
            self.owner.write(lighting=False, save=True, revision=self.owner.revision)
            until(lambda: not self.editor.busy)
            saved = xmul.MappingConfig(self.pad.stored_configs[0][5])
            self.assertEqual(saved.activators("c")[0]["target"], dict(type=f"layer_{mode.lower()}", layer_id=3))
            self.assertEqual(saved.stick_zones("left")["zones"][0]["target"],
                             dict(type=f"simulate_linear_{side.lower()}", linear_value=105))
            self.assertEqual(saved.trigger_zones("left")[0]["target"],
                             dict(type=f"simulate_joystick_{side.lower()}", axis_x=80, axis_y=-40))

    def test_trigger_output_defaults_preserve_explicit_zero_and_macro_releases(self):
        self.buttons.addAction()
        self.editor.gpa6.sticks.addZone()
        self.editor.gpa6.triggers.addZone()
        for editor in (self.buttons, self.editor.gpa6.sticks, self.editor.gpa6.triggers):
            editor.target = editor.targetNames.index("Left trigger")
            self.assertEqual(editor.fields[0]["value"], 255)
            editor.setField(0, 0)
            editor.target = editor.targetNames.index("Right trigger")
            self.assertEqual(editor.fields[0]["value"], 0)
        m = self.editor.gpa6.macros
        m.create(0)
        for step, value in ((0, 255), (1, 0)):
            m.step = step
            m.target = m.targetNames.index("Left trigger")
            self.assertEqual(m.fields[0]["value"], value)
            m.target = m.targetNames.index("Right trigger")
            self.assertEqual(m.fields[0]["value"], value)
        m.commit()
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        until(lambda: not self.editor.busy)
        saved = xmul.MappingConfig(self.pad.stored_configs[0][5])
        for action in (saved.activators("c")[0], saved.stick_zones("left")["zones"][0],
                       saved.trigger_zones("left")[0]):
            self.assertEqual(action["target"], dict(type="simulate_linear_right", linear_value=0))
        self.assertEqual([s["target"]["linear_value"] for s in saved.macro(0)["steps"]], [255, 0])

    def test_motion_switches_remember_only_the_current_profile_draft(self):
        tilt, mouse = self.editor.gpa6.tilt, self.editor.gpa6.mouse
        tilt.active = mouse.active = True
        tilt.setKey(0, tilt.keyNames.index("Left bumper"), False)
        tilt.setFlag("invert_x", True)
        mouse.setChoice("source", "left_stick")
        mouse.setFlag("suspend_native_output", True)
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        until(lambda: not self.editor.busy)
        saved = self.pad.stored_configs[0][5]
        tilt.active = mouse.active = False
        tilt.active = mouse.active = True
        self.assertEqual(self.editor.gpa6Config.mapping.blob, saved)
        self.assertFalse(self.owner.dirty)
        tilt.active = mouse.active = False
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        until(lambda: not self.editor.busy)
        self.assertEqual(xmul.MappingConfig(self.pad.stored_configs[0][5]).mapping_features(), {})
        tilt.active = mouse.active = True
        self.assertNotIn("activation_slots", tilt.settings)
        self.assertEqual(mouse.settings["source"], "right_stick")
        mouse.setChoice("source", "left_stick")
        mouse.active = False
        self.owner.switch(1, self.owner.revision)
        until(lambda: not self.editor.busy)
        self.assertEqual(self.editor.slot, 2)
        mouse.active = True
        self.assertEqual(mouse.settings["source"], "right_stick")

    def test_named_new_macro_on_factory_layout_is_staged_only_on_update(self):
        macros = self.editor.gpa6.macros
        before = self.editor.gpa6Config.blocks()
        self.assertTrue(macros.beginCreate(7))
        self.assertTrue(macros.namesSupported)
        macros.name = "New tap"
        self.assertTrue(macros.canCommit, macros.validation)
        self.assertEqual(self.editor.gpa6Config.blocks(), before)
        macros.discard()
        self.assertFalse(self.owner.dirty)
        self.assertEqual(self.editor.gpa6Config.blocks(), before)
        self.assertTrue(macros.beginCreate(7))
        macros.name = "Kept tap"
        macros.commit()
        self.assertEqual(self.editor.gpa6Config.mapping.macro(7)["name"], "Kept tap")

    def test_zero_time_recording_is_warned_and_editable(self):
        macros = self.editor.gpa6.macros
        steps = [dict(key=key, event=event, delay=0) for event in (1, 0) for key in ("a", "x")]
        self.assertTrue(macros.recorded(0, 0, steps))
        self.assertTrue(macros.canCommit)
        self.assertIn("same time", macros.playbackWarning)
        self.assertEqual(macros.duration, 0)
        macros.step = 2
        macros.delay = 1
        self.assertFalse(macros.playbackWarning)
        macros.commit()
        self.assertEqual(self.editor.gpa6Config.mapping.macro(0)["steps"][2]["delay"], 1)

    def test_long_press_is_fixed_and_double_press_preserves_the_stored_value(self):
        self.assertEqual(self.buttons.fixedLongPress, 300)
        self.assertEqual(self.buttons.longPress, 725)
        self.buttons.longPress = 120
        self.assertFalse(self.owner.dirty)
        self.buttons.doublePress = 170
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        until(lambda: not self.editor.busy)
        header = blocks.mapping_header(self.pad.ram(5))
        self.assertEqual((header["long_press_ms"], header["double_press_ms"]), (725, 170))

    def test_repeated_timed_actions_refused_without_losing_the_existing_chord(self):
        buttons = self.buttons
        for kind in ("Toggle", "Long press", "Single press", "Double press"):
            buttons.addAction()
            buttons.activator = buttons.activatorNames.index(kind)
            buttons.addAction()
            buttons.setField(0, 1)
            before = self.editor.gpa6Config.blocks()
            buttons.activator = buttons.activatorNames.index(kind)
            self.assertIn("only one", buttons.error)
            self.assertEqual(buttons.activator, 0)
            self.assertEqual(self.editor.gpa6Config.blocks(), before)
            buttons.resetButton()
            self.assertEqual(buttons.error, "")

    def test_full_and_library_restore_warn_and_allow_incremental_repair(self):
        saved = self.editor.gpa6Config.copy()
        saved.upgrade_mapping()
        saved.mapping.set_macro(0, [dict(delay=0, event=1, key="a")] * 32, "press_hold")
        saved.mapping.set_activators("c", [{"type": "toggle", "target": key} for key in "abx"])
        path = self.bus.with_name("backup.json")
        backup.export_config(path, saved)
        self.owner.chooseFile(self.owner.revision, QUrl.fromLocalFile(str(path)), True)
        until(lambda: not self.editor.busy)
        self.assertIn("leave an output held", self.owner.restoreInfo)
        self.assertIn("repeated presses", self.owner.restoreInfo)
        self.owner.cancelRestore()
        entry = vader5_library.Library().add(saved)
        self.editor.gpa6.library.refresh()
        until(lambda: not self.editor.gpa6.library.busy)
        review = self.editor.gpa6.library.reviewRestore("uid:" + self.pad.uid, 0, entry)
        warnings = self.editor.gpa6.library.reviewWarnings(review)
        self.assertIn("leave an output held", warnings)
        self.assertIn("repeated presses", warnings)
        self.editor.gpa6.library.restore(review)
        until(lambda: not self.editor.busy and not self.editor.gpa6.library.busy)
        self.assertEqual(self.editor.gpa6Config.mapping.macro(0), saved.mapping.macro(0))
        self.buttons.source = self.buttons.sourceNames.index("C")
        self.assertEqual(len(self.buttons.actionNames), 3)
        before = self.editor.gpa6Config.blocks()
        self.buttons.target = self.buttons.targetNames.index("Keyboard key")
        self.assertIn("only one", self.buttons.error)
        self.assertEqual(self.editor.gpa6Config.blocks(), before)
        self.buttons.removeAction()
        self.assertEqual(len(self.buttons.actionNames), 2)
        self.assertIn("leave an output held", self.buttons.playbackWarning)
        self.buttons.removeAction()
        self.assertEqual(len(self.buttons.actionNames), 1)
        self.assertEqual(self.buttons.playbackWarning, "")


if __name__ == "__main__":
    unittest.main()
