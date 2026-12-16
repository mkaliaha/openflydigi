#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run the same profile commands through both installed GPA6 CLI adapters."""
import argparse
from collections import deque
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import mock, registry
from flydigi.cli import apex6, vader5
from flydigi.cli.common import Context, Effect, resolve
from flydigi.domain.devices import Driver
from flydigi.drivers import feedback
from flydigi.drivers.gpa6_pad import Gpa6Pad
from flydigi.storage.catalog import Catalog, Publisher


class ProfileCommands(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        bus = self.root / "bus.json"
        bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k6", "device_type": 150, "firmware": "9.0.8.6"},
            {"code": "f5", "dialect": "gpa6"},
            {"code": "k6", "device_type": 150, "firmware": "9.0.6.8"}]}))
        env = patch.dict(os.environ, FLYDIGI_MOCK_BUS=str(bus), XDG_DATA_HOME=home.name)
        env.start()
        self.addCleanup(env.stop)
        mock.reset()
        self.addCleanup(mock.reset)
        self.edit = self.root / "edits.json"
        self.edit.write_text('{"settings":{"sleep_time":31,"allow_third_party":true}}')

    def paired(self):
        for index, (adapter, driver) in enumerate(((apex6, Driver.APEX6), (vader5, Driver.VADER5))):
            self.adapter, self.driver = adapter, driver
            self.directory = self.root / driver.value
            self.directory.mkdir()
            self.catalog = Catalog(driver, self.directory)
            with registry.open_pad(f"mock:pad{index}") as pad:
                self.pad = pad
                pad.history = deque()
                yield pad

    def invoke(self, *args, error=False, offline=False):
        context = Context(StringIO(), StringIO())
        selector = [] if offline else ["--device", self.pad.path]
        status = self.adapter.main([*selector, *map(str, args)], context)
        out, err = context.stdout.getvalue(), context.stderr.getvalue()
        self.assertEqual(bool(status), error, (args, out, err))
        return err if error else out

    def mutations(self):
        return [cmd for cmd, _ in self.pad.history if cmd in (0x53, 0xa0, 0xa2, 0xa4, 0xa7)]

    def test_profile_leaves_share_the_execution_handler(self):
        def leaves(parser, prefix=""):
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for name, child in action.choices.items():
                        yield from leaves(child, (prefix + " " + name).strip())
                    return
            yield prefix, parser

        apex, vader = (dict(leaves(tool.build_parser())) for tool in (apex6, vader5))
        self.assertEqual(set(apex) - set(vader),
                         {"trigger-scene", "tone", "play", "forza-play", "fusion-preview", "fusion-play"})
        for name, leaf in vader.items():
            self.assertIs(leaf.get_default("handler"), apex[name].get_default("handler"), name)
            self.assertEqual(leaf.get_default("effect"), apex[name].get_default("effect"), name)

    def test_shortcut_reads_match_show_and_keep_the_diagnostic_schema(self):
        for pad in self.paired():
            shown = json.loads(self.invoke("show"))
            self.assertEqual(json.loads(self.invoke("info"))["uid"], pad.uid)
            for command, section in (("settings", "settings"), ("profile", "mapping"), ("light", "lighting")):
                self.assertEqual(json.loads(self.invoke(command)), shown[section])
            feedback_state = json.loads(self.invoke("vibration"))
            self.assertEqual(feedback_state["vibration"], shown["vibration"])
            self.assertEqual("trigger_scenes" in feedback_state, self.driver is Driver.APEX6)
            path = self.directory / "raw.json"
            self.invoke("snapshot", path)
            capture = json.loads(path.read_text())
            self.assertEqual(capture["uid"], pad.uid)
            model = "apex6" if self.driver is Driver.APEX6 else "vader5"
            self.assertEqual(capture["schema"], f"openflydigi.{model}.snapshot.v1")
            interrupted = self.directory / "interrupted.json"
            pad.faults[0xa3] = deque([None, "drop", "drop", "drop"])
            self.invoke("snapshot", interrupted, error=True)
            self.assertFalse(interrupted.exists())
            self.assertFalse(self.mutations())

    def test_vader_shortcuts_require_selector_slot_and_consent_before_discovery(self):
        with patch.object(registry, "resolve_vader5", side_effect=AssertionError("unexpected probe")):
            for args in (["map", "m1", "b"], ["set-setting", "sleep_time", "20"], ["vibration-test"],
                         ["light", "--save"], ["gyro", "--mouse-window-radius", "0"], ["macro", "2", "--name", ""]):
                for flags in (["--from-slot", "1"], ["--yes"], ["--yes", "--from-slot", "1"]):
                    selector = [] if len(flags) == 3 else ["--device", "mock:pad1"]
                    context = Context(StringIO(), StringIO())
                    self.assertEqual(vader5.main([*selector, *args, *flags], context), 2, (args, flags))
                    self.assertIn("--device" if not selector else "--from-slot", context.stderr.getvalue())

    def test_shortcut_writes_are_guarded_recoverable_and_read_back(self):
        for pad in self.paired():
            for args in (["set-setting", "sleep_time", 37], ["light", "--mode", "solid", "--color", "010203"],
                         ["map", "m1", "b"], ["bind", "m2", "--action", "simple", "x"],
                         ["macro", 7, "--step", 20, "press", "a", "--step", 30, "release", "a"],
                         ["layer-add", 1], ["timing", "--double-ms", 180], ["gyro", "--mouse-window-radius", 14],
                         ["stick", "left", "--invert-x", "on"], ["trigger", "right", "--end", 225],
                         ["trigger-zones", "left", "--zone", 100, 240, "a"],
                         ["stick-zones", "right", "--zone", "up", 120, 200, "b"],
                         ["tilt-stick", "on"], ["stick-mouse", "on"], ["zone-output", "trigger", "left", "suppress"],
                         ["vibration", "grips", "--level", 2, "--save"]):
                with self.subTest(driver=self.driver, args=args):
                    before = {ram: pad.ram(ram) for ram in (1, 4, 5, 6)}
                    path = self.directory / f"{args[0]}.json"
                    pad.history.clear()
                    guard = ["--yes", "--recovery", path, "--from-slot"]
                    self.invoke(*args, *guard, 2, error=True)
                    self.assertFalse(path.exists() or self.mutations())
                    json.loads(self.invoke(*args, *guard, 1))
                    self.assertEqual(self.catalog.load_backup(path).contents.blocks(), before)
                    self.assertNotIn(0xa2, self.mutations())
                    self.assertEqual(self.mutations().count(0xa7), int("--save" in args))
            self.assertEqual(json.loads(self.invoke("settings"))["sleep_time"], 37)
            self.assertEqual(json.loads(self.invoke("macro", 7))["steps"][0]["delay"], 20)
            self.assertEqual(json.loads(self.invoke("vibration", "grips"))["level"], 2)

    def test_shortcuts_obey_the_selected_loader_and_preserve_factory_mapping(self):
        for pad in self.paired():
            guard = ["--yes", "--from-slot", 1]
            original = pad.ram(5)
            self.assertIn("300 ms", self.invoke("timing", "--long-ms", 725, *guard, error=True))
            self.assertFalse(self.mutations())
            if self.driver is Driver.VADER5:
                self.invoke("bind", "m1", "--action", "simple", "none", *guard, error=True)
                self.assertFalse(self.mutations())
                self.invoke("vibration", "left", "--enabled", "off", *guard)
                self.assertEqual(pad.ram(5), original)
                self.invoke("map", "c", "a", *guard)
                self.assertEqual(json.loads(self.invoke("profile"))["version"], "1.10")
            else:
                self.invoke("bind", "m1", "--action", "simple", "none", *guard)
                self.assertEqual(json.loads(self.invoke("bind", "m1"))["activators"][0]["target"]["id"], "none")

    def test_timing_uses_the_selected_firmware_even_on_the_same_model(self):
        self.adapter = apex6
        with registry.open_pad("mock:pad2") as self.pad:
            self.invoke("timing", "--long-ms", 725, "--from-slot", 1, "--yes")
            self.assertEqual(json.loads(self.invoke("profile"))["long_press_ms"], 725)
        with registry.open_pad("mock:pad0") as self.pad:
            self.assertIn("300 ms", self.invoke("timing", "--long-ms", 725, "--from-slot", 1, "--yes", error=True))

    def test_vibration_test_uses_the_desktop_runner_and_never_writes_a_profile(self):
        for pad in self.paired():
            with patch.object(feedback, "test_vibration") as run:
                self.invoke("vibration-test", "--duration", "3", "--yes", "--from-slot", 1)
                run.assert_called_once()
                selected, = run.call_args.args
                self.assertEqual((selected.driver, selected.uid), (self.driver, pad.uid))
                self.assertEqual(run.call_args.kwargs["expected_slot"], 0)
                self.assertEqual(run.call_args.kwargs["seconds"], 3)
            self.assertFalse(self.mutations())

    def test_shared_commands_do_not_build_unrelated_options(self):
        declared = []
        add = argparse.ArgumentParser.add_argument

        def record(parser, *names, **options):
            declared.extend(names)
            return add(parser, *names, **options)

        with patch.object(argparse.ArgumentParser, "add_argument", record):
            parser = apex6.build_parser()
            self.assertIn("gyro", parser.format_help())
            self.assertIs(resolve(parser, parser.parse_args(["show"])), Effect.INSPECT)
            self.assertNotIn("--mouse-window-radius", declared)
            self.assertNotIn("--watch", declared)

            # A reused parser must install each command's grammar once, even
            # when help is requested before parsing an actual edit.
            leaf = next(action for action in parser._actions
                        if isinstance(action, argparse._SubParsersAction)).choices["gyro"]
            self.assertIn("--mouse-window-radius", leaf.format_usage())
            self.assertIn("--mouse-window-radius", leaf.format_help())
            edit = parser.parse_args(["gyro", "--mouse-window-radius", "0"])
            self.assertIs(resolve(parser, edit), Effect.WRITE)
            self.assertIs(resolve(parser, parser.parse_args(["gyro"])), Effect.INSPECT)
            self.assertEqual(declared.count("--mouse-window-radius"), 1)
            self.assertNotIn("--watch", declared)

    def test_trigger_scenes_and_playback_stay_scoped_to_apex(self):
        args = ["fusion-play", "renderer", "--watch", "--from-slot", "3"]
        parser = apex6.build_parser()
        playback = parser.parse_args(args)
        self.assertIs(resolve(parser, playback), Effect.LIVE)
        self.assertEqual(playback.options, args[2:])
        with patch.object(registry, "resolve_vader5", side_effect=AssertionError("unexpected probe")):
            for command in (args, ["trigger-scene", "left", "--scene", "normal", "--yes", "--from-slot", "1"],
                            ["tone"], ["play", "a.wav"], ["forza-play"], ["fusion-preview"],
                            ["light", "--vibration", "on", "--yes", "--from-slot", "1"]):
                context = Context(StringIO(), StringIO())
                status = vader5.main(["--device", "mock:pad1", *command], context)
                self.assertEqual(status, 2)
                self.assertIn("--vibration" if command[0] == "light" else command[0], context.stderr.getvalue())

    def test_repeated_selectors_cannot_replace_the_target_before_discovery(self):
        for pad in self.paired():
            with patch.object(registry, "open_apex6", side_effect=AssertionError("unexpected Apex probe")), \
                    patch.object(registry, "resolve_vader5", side_effect=AssertionError("unexpected Vader probe")):
                for repeated in (["--device", pad.path], ["--device=" + pad.path]):
                    context = Context(StringIO(), StringIO())
                    args = ["--device", "mock:invalid", *repeated, "save", "--from-slot", "1", "--yes"]
                    self.assertEqual(self.adapter.main(args, context), 2)
                    self.assertIn("--device", context.stderr.getvalue())
            self.assertFalse(pad.history)

    def test_reviewed_same_slot_cannot_acknowledge_intervening_global_drift(self):
        original = Gpa6Pad.switch
        for pad in self.paired():
            def changed(driver, *args, **kwargs):
                pad.global_data[5] = 45
                return original(driver, *args, **kwargs)

            recovery = self.directory / "drift.json"
            with patch.object(Gpa6Pad, "switch", changed):
                self.invoke("slot", 1, "--from-slot", 1, "--yes", "--recovery", recovery, error=True)
            self.assertFalse(self.mutations() or recovery.exists())

    def test_verified_publication_precedes_mutation_for_each_operation(self):
        for pad in self.paired():
            guard = ["--from-slot", 1, "--yes"]
            full = self.directory / "original.json"
            self.invoke("backup", full, "--full")
            original = self.catalog.load_backup(full).contents.blocks()
            preview = json.loads(self.invoke("apply", self.edit, "--preview"))
            self.assertTrue(preview["settings"]["allow_third_party"])
            self.assertEqual(preview["settings"]["sleep_time"], 31)
            self.assertFalse(self.mutations())
            for index, (command, operation, last) in enumerate((
                    (["apply", self.edit], "edit", 0xa0), (["save"], "edit", 0xa7),
                    (["restore", full, "--full"], "restore", 0xa0), (["slot", 2], "switch", 0xa2))):
                before = {ram: pad.ram(ram) for ram in original}
                recovery = self.directory / f"before-{index}.json"
                pad.history.clear()
                published = []
                real_publish = Publisher.__call__

                def publish(publisher, config):
                    published.append((publisher.operation, self.mutations()))
                    return real_publish(publisher, config)

                with patch.object(Publisher, "__call__", publish):
                    self.invoke(*command, *guard, "--recovery", recovery)
                self.assertEqual(published, [(operation, [])])
                self.assertEqual(self.catalog.load_backup(recovery).contents.blocks(), before)
                self.assertEqual(self.mutations()[-1], last)
                self.assertEqual(self.mutations().count(0xa7), int(last == 0xa7))
                if operation == "restore":
                    self.assertEqual({ram: pad.ram(ram) for ram in original}, original)

    def test_catalog_offline_and_existing_backup_refusal_need_no_device(self):
        for pad in self.paired():
            file = self.root / f"{self.driver.value}.json"
            self.invoke("backup", file)
            if self.driver is Driver.APEX6:
                self.assertIsNone(self.catalog.load_profile(file).contents.global_data)
            else:
                self.assertEqual(self.catalog.load_backup(file).contents.global_data, pad.ram(1))
            library = ["library", "--directory", self.directory]
            pad.history.clear()
            with patch.object(registry, "open_apex6", side_effect=AssertionError("unexpected Apex probe")), \
                    patch.object(registry, "resolve_vader5", side_effect=AssertionError("unexpected Vader probe")):
                self.invoke("backup", file, error=True)
                entry = json.loads(self.invoke(*library, "import", file, offline=True))["id"]
                self.assertIn(entry, self.invoke(*library, "list", offline=True))
                self.invoke(*library, "remove", entry, offline=True)
                self.assertEqual(json.loads(self.invoke(*library, "list", offline=True)), [])
            self.assertFalse(pad.history)

    def test_preview_matches_the_verified_mixed_edit_on_both_builds(self):
        self.edit.write_text(json.dumps({
            "settings": {"sleep_time": 30},
            "lighting": {"mode": 5, "config": {"brightness": 30, "speed": 42}},
            "bindings": [{"source": "m1", "activators": [{"type": "simple", "target": "b"}]}],
            "vibration": {"grips": {"level": 2}, "left": {"enabled": False}},
        }))
        for pad in self.paired():
            with self.subTest(driver=self.driver):
                preview = json.loads(self.invoke("show", "--preview", self.edit, "--from-slot", 1))
                self.assertTrue(preview["preview"])
                self.assertEqual(preview["vibration"]["grips"]["level"], 2)
                self.assertFalse(self.mutations())
                self.invoke("apply", self.edit, "--yes", "--from-slot", 1)
                self.assertIn(0xa0, self.mutations())
                self.assertIn(0xa4, self.mutations())
                self.assertNotIn(0xa2, self.mutations())
                self.assertNotIn(0xa7, self.mutations())
                self.assertEqual(json.loads(self.invoke("show")), dict(preview, preview=False))

    def test_existing_recovery_or_lost_save_reply_never_replays_persistence(self):
        for pad in self.paired():
            path = self.directory / "recovery.json"
            save = ["save", "--from-slot", 1, "--yes", "--recovery", path]
            path.write_bytes(b"keep")
            self.invoke(*save, error=True)
            self.assertEqual(path.read_bytes(), b"keep")
            self.assertFalse(self.mutations())
            path.unlink()
            pad.faults[0xa7] = deque(["drop"])
            error = self.invoke(*save, error=True)
            self.assertIn(str(path), error)
            self.assertEqual(self.catalog.load_backup(path).contents.uid, pad.uid)
            self.assertEqual(self.mutations(), [0xa7])


if __name__ == "__main__":
    unittest.main()
