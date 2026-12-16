#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable Vader profiles never transfer controller-wide or opaque motor data."""
from collections import deque
from functools import partial
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi.application.gpa6_profiles import plan_profile
from flydigi.domain.gpa6_profile import RestoreScope
from flydigi.application import gpa6_edit
from flydigi.codecs.gpa6 import blocks
from flydigi.domain import vader5 as drafts
from flydigi.drivers import apex_profiles, vader5
from flydigi.storage import apex6, packages, vader5 as backup, vader5_library as profiles
from flydigi.mock.apex6 import FakeApex6, FakeVader5


def project(profile, destination):
    plan = plan_profile(RestoreScope.VADER_PROFILE, destination.freeze(), profile.freeze())
    return drafts.Config.thaw(plan.wanted)


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = profiles.Library(self.root / "library")
        self.pad = FakeVader5()
        self.pad.change_profile(1)
        self.pad.maps[1][-4:] = b"src!"
        body = self.pad.ram(5)[4:-2] + b"\x71\x03xyz\xff\0"
        self.pad.configs[1][5] = blocks.wrap_blob(body)
        self.original = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        self.source = gpa6_edit.edited(self.original, {
            "settings": {"sleep_time": 44},
            "lighting": {"mode": 5, "config": {"brightness": 40, "speed": 31}},
            "vibration": {"left": {"enabled": False}},
            "macros": [{"macro_id": 7, "name": "Tap X", "steps": [
                {"delay": 0, "event": 1, "key": "x"}, {"delay": 20, "event": 0, "key": "x"}]}],
            "bindings": [{"source": "z", "activators": [
                {"type": "simple", "target": {"type": "macro", "macro_id": 7}}]}],
        })
        self.path = self.root / "profile.json"

    def test_copy_into_another_slot_preserves_destination_identity_globals_and_opaque_motor_data(self):
        target = FakeVader5(uid="12" * 13 + "000000")
        target.change_profile(3)
        target.global_data[-3:] = b"abc"
        target.maps[3][24] = 17
        target.maps[3][-4:] = b"dest"
        before = vader5.read_config(target, expected_uid=target.uid)
        others = [(dict(target.configs[i]), bytes(target.maps[i])) for i in range(3)]
        target.history = deque()
        profile = self.library.get(self.library.add(self.source, name="Game"))
        candidate = project(profile, before)
        self.assertEqual(candidate.source, before.source)
        self.assertEqual(profile.source, self.source.source)
        self.assertEqual(candidate.cfg_id, 3)
        self.assertFalse(target.history)
        with self.assertRaises(ValueError):
            plan_profile(RestoreScope.VADER_FULL, before.freeze(), self.source.freeze())

        recovery = self.root / "before.json"
        restored = vader5.write_config(target, candidate, expected_uid=target.uid, expected_slot=3,
                                       expected_config=before, publish_recovery=partial(backup.publish_recovery, recovery))
        self.assertEqual(backup.load_config(recovery).blocks(), before.blocks())
        self.assertEqual(restored.blocks()[1], before.blocks()[1])
        self.assertEqual(restored.blocks()[6][23:], before.blocks()[6][23:])
        self.assertEqual(restored.blocks()[6][1:23], self.source.blocks()[6][1:23])
        for ram in (4, 5):
            self.assertEqual(restored.blocks()[ram], self.source.blocks()[ram])
        self.assertIn(b"xyz", restored.mapping.blob)
        self.assertEqual(restored.mapping.macro(7)["name"], "Tap X")
        self.assertEqual(others, [(dict(target.configs[i]), bytes(target.maps[i])) for i in range(3)])
        self.assertFalse(any(cmd in (0xa0, 0xa2, 0xa7) for cmd, _ in target.history))

    def test_named_profiles_and_explicit_backup_import_keep_file_formats_distinct(self):
        full = self.root / "full.json"
        backup.export_config(full, self.original)
        with self.assertRaises(ValueError):
            profiles.load_config(full)
        entry = self.library.import_file(full, name="Original")
        restored = project(self.library.get(entry), self.source)
        self.assertEqual(restored.mapping.blob, self.original.mapping.blob)
        self.assertEqual(restored.global_data, self.source.global_data)
        self.library.export(entry, self.path)
        with self.assertRaises(FileExistsError):
            self.library.export(entry, self.path)
        for load in (apex6.load_config, backup.load_config):
            with self.assertRaises(ValueError):
                load(self.path)
        document = json.loads(self.path.read_bytes())
        self.assertEqual(set(document["blocks"]), {"mapping", "lighting", "motors"})
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        second = self.library.import_file(self.path)
        self.assertNotEqual(second, entry)
        self.library.remove(entry)
        self.assertEqual(self.library.list(), [{"id": second, **self.library.get(second).describe()}])
        self.assertEqual(self.library.get(second).name, "Original")
        self.assertEqual(backup.load_config(full).blocks(), self.original.blocks())

    def test_portable_profile_snapshot_retains_original_mapping_identity_and_name(self):
        profile = self.library.get(self.library.add(self.source, name="Game"))
        snapshot = profile.freeze()
        profile.name = "Changed locally"
        profile.source["firmware"][0] += 1
        restored = profiles.Profile.thaw(snapshot)
        self.assertEqual(restored.name, "Game")
        self.assertEqual(restored.source, self.source.source)
        self.assertEqual(restored.freeze(), snapshot)
        self.assertNotIn(1, restored.blocks())

    def test_identity_gates_and_nonrestorable_records(self):
        profile = self.library.get(self.library.add(self.source))
        for key, value in (("firmware", [0x7228, 1, 0, 0, 0, 0, 0]), ("format_versions", [25, 110, 10]),
                           ("mock", False), ("features_raw", 0xf7), ("device_type", 144)):
            changed = profile.copy()
            changed.source[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                project(changed, self.original)
        profile.motors.set_trigger("left", 2, b"\x00\x40\x07")
        with self.assertRaisesRegex(ValueError, "binding"):
            project(profile, self.original)
        with self.assertRaises(ValueError):
            self.library.add(apex_profiles.read_config(FakeApex6()))
        for name in ("", "  ", "two\nlines", "a" * 121):
            with self.assertRaises(ValueError):
                self.library.add(self.source, name=name)

    def test_reject_corrupt_unknown_and_misplaced_data(self):
        entry = self.library.add(self.source)
        self.library.export(entry, self.path)
        original = json.loads(self.path.read_bytes())
        for data in (b"{}", b" " * 65537, b'{"a":1,"a":2}',
                     apex6.pack_config(apex_profiles.read_config(FakeApex6())),
                     json.dumps(vader5.snapshot(self.pad, expected_uid=self.pad.uid)).encode(),
                     backup.pack_config(self.source).replace(b'"slot": 1', b'"slot": 2'),
                     json.dumps({**original, "name": "Changed"}).encode()):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                self.library.import_file(self.path)
        for key, value in (("global", "00"), ("mapping", "0000"), ("motors", "ff")):
            doc = {**original, "blocks": {**original["blocks"], key: value}}
            del doc["sha256"]
            doc["sha256"] = packages.digest(doc)
            self.path.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                self.library.import_file(self.path)
        with self.assertRaises(ValueError):
            self.library.remove("../profile")
        file = self.library.directory / (entry + ".json")
        file.write_text("invalid")
        self.assertIn("error", self.library.list()[0])
        self.library.remove(entry)
        self.assertEqual(self.library.list(), [])


if __name__ == "__main__":
    unittest.main()
