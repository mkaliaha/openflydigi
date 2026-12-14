#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Native package identity and consent, exercised only on simulated controllers."""
from collections import deque
from dataclasses import replace
from functools import partial
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi.application.restore import preview
from flydigi.codecs.gpa6 import blocks, inspection, rules
from flydigi.domain.native import RestoreScope
from flydigi.drivers import apex_profiles, restore, vader5
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from flydigi.storage import apex6, packages, vader5 as recovery, vader5_library


class FileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "backup.json"

    def test_limit_applies_to_encoded_bytes_and_duplicate_keys_at_any_depth(self):
        for text in ('{"a":{"key":1,"key":2}}', '["\\ud800"]', '[NaN]', '[1e9999]',
                     '"' + "🎮" * (packages.MAX_PACKAGE_SIZE // 4) + '"'):
            with self.subTest(prefix=text[:10]), self.assertRaises(ValueError):
                packages.decode(text)
        self.path.write_bytes(b"X" * (packages.MAX_PACKAGE_SIZE + 1))
        with self.assertRaisesRegex(ValueError, "too large"):
            packages.read(self.path)

    def test_special_files_do_not_block_shutdown(self):
        os.mkfifo(self.path)
        completed = subprocess.run([sys.executable, "-c", """
from flydigi.storage import packages
import sys
try:
    packages.read(sys.argv[1])
except ValueError as exc:
    assert 'regular' in str(exc)
else:
    raise AssertionError('accepted FIFO')
""", str(self.path)], cwd=ROOT, timeout=3, capture_output=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_no_overwrite_even_when_another_publisher_wins(self):
        link = os.link

        def race(temp, target):
            Path(target).write_bytes(b"other publisher")
            link(temp, target)

        with patch.object(os, "link", race), self.assertRaises(FileExistsError):
            packages.publish(self.path, {"mine": True})
        self.assertEqual(self.path.read_bytes(), b"other publisher")
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_every_format_rejects_unrelated_documents(self):
        apex = apex_profiles.read_config(FakeApex6())
        pad = FakeVader5()
        vader = vader5.read_config(pad, expected_uid=pad.uid)
        profile = vader5_library.Profile.from_config(vader)
        cases = ((apex6, apex), (recovery, vader), (vader5_library, profile))
        for source, config in cases:
            path = self.root / (source.SCHEMA + ".json")
            source.export_config(path, config)
            for target, _ in cases:
                with self.subTest(source=source.SCHEMA, target=target.SCHEMA):
                    if source is target:
                        self.assertEqual(target.load_config(path).blocks(), config.blocks())
                    else:
                        with self.assertRaises(ValueError):
                            target.load_config(path)
        # Explicit import is the only supported full → portable conversion.
        full = self.root / (recovery.SCHEMA + ".json")
        self.assertEqual(vader5_library.load_config(full, allow_backup=True).blocks(), profile.blocks())


class RestoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "backup.json"

    def prepare(self, scope, *, save=False):
        self.pad = FakeApex6() if scope is RestoreScope.APEX_PROFILE else FakeVader5()
        driver = apex_profiles if scope is RestoreScope.APEX_PROFILE else vader5
        self.original = driver.read_config(self.pad, expected_uid=self.pad.uid)
        wanted = self.original.copy()
        wanted.lighting = blocks.encode_lighting(
            {"base": {"mode": 5, "config": {"brightness": 30, "speed": 42}}})
        if scope is RestoreScope.APEX_PROFILE:
            apex6.export_config(self.path, wanted)
            self.load, self.restore = apex6.load_package, restore.apex
        else:
            wanted.global_data[5] = 23
            recovery.export_config(self.path, wanted)
            self.load = (recovery.load_package if scope is RestoreScope.VADER_FULL
                         else partial(vader5_library.load_package, allow_backup=True))
            self.restore = restore.vader
        self.pad.history = deque()
        self.review = preview(self.load(self.path), self.original.freeze(), save=save)
        self.assertEqual(self.review.package.scope, scope)
        self.assertFalse(self.pad.history)
        self.copies = []

    def execute(self, *, publish=None):
        return self.restore(self.pad, self.review, load=self.load,
                            publish_recovery=publish or self.copies.append)

    def tearDown(self):
        if self.path.exists():
            self.path.unlink()

    def assert_no_changes(self):
        self.assertFalse({0x53, 0xa0, 0xa2, 0xa4, 0xa7}.intersection(c for c, _ in self.pad.history))

    def test_apex_verification_and_retention_are_independent_of_measured_playback(self):
        for sku, version, crc, retained, measured in (
            (150, 0x9068, True, None, False),
            (150, 0x9086, True, (110, "1.9"), True),
            (150, 0x9087, False, None, False),
            (152, 0x9086, False, None, False),
        ):
            with self.subTest(sku=sku, version=version):
                build = rules.from_info(dict(device_type=sku, firmware=[version]))
                self.assertEqual((build.verify_mapping_crc, build.retained_mapping, build.measured),
                                 (crc, retained, measured))

    def test_apex_review_uses_the_destination_playback_rule(self):
        self.prepare(RestoreScope.APEX_PROFILE)
        info = self.original.source
        key = info["device_type"], info["firmware"][0]
        build = replace(rules.from_info(info), long_press_ms=450, evidence="synthetic timing")
        with patch.object(rules, "QUALIFIED_BUILDS", {**rules.QUALIFIED_BUILDS, key: build}), \
                patch.object(inspection, "playback_issues", return_value=()) as inspect:
            preview(self.load(self.path), self.original.freeze())
            self.assertIs(inspect.call_args.kwargs["rules"], build)
        self.assert_no_changes()

    def test_scopes_and_verified_recovery(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope)
                result = self.execute()
                self.assertEqual(self.copies[0].blocks(), self.original.blocks())
                self.assertEqual(result.block(4), self.review.plan.wanted.block(4))
                self.assertNotEqual(result.block(4), self.original.blocks()[4])
                if scope is RestoreScope.VADER_FULL:
                    self.assertEqual(self.pad.ram(1)[5], 23)
                elif scope is RestoreScope.VADER_PROFILE:
                    self.assertEqual(self.pad.ram(1), self.original.blocks()[1])
                self.assertFalse(any(c == 0xa7 for c, _ in self.pad.history))
                self.path.unlink()

    def test_same_decoded_bytes_do_not_authorize_a_replaced_file(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope)
                self.path.write_bytes(self.path.read_bytes() + b" ")
                self.assertEqual(self.load(self.path).contents, self.review.package.contents)
                with self.assertRaisesRegex(ValueError, "changed"):
                    self.execute()
                self.assert_no_changes()
                self.assertFalse(self.copies)
                self.path.unlink()

    def test_profile_only_consent_never_covers_a_full_vader_backup(self):
        self.prepare(RestoreScope.VADER_PROFILE)
        self.load = recovery.load_package
        with self.assertRaisesRegex(ValueError, "scope changed"):
            self.execute()
        self.assert_no_changes()

    def test_replacement_during_recovery_blocks_first_effect(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope, save=True)
                def substitute(_):
                    self.path.write_bytes(b" " + self.path.read_bytes())
                with self.assertRaisesRegex(ValueError, "changed during recovery"):
                    self.execute(publish=substitute)
                self.assert_no_changes()
                self.path.unlink()

    def test_destination_motor_change_invalidates_review_even_when_mapping_matches(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope)
                self.pad.maps[self.pad.slot][-1] ^= 1
                with self.assertRaisesRegex(ValueError, "changed"):
                    self.execute()
                self.assert_no_changes()
                self.assertFalse(self.copies)
                self.path.unlink()

    def test_warning_identity_and_conversion_come_from_the_destination(self):
        old = FakeApex6()
        source = apex_profiles.read_config(old)
        source.mapping.set_trigger_zones("left", [dict(start=0, stop=255, target="x")])
        source.mapping.set_activators("m1", [dict(type="toggle", target=k) for k in ("a", "b")])
        apex6.export_config(self.path, source)
        package = apex6.load_package(self.path)
        pro = FakeApex6(versions=(25, 110, 10))
        pro.main_firmware = 0x9086
        before = apex_profiles.read_config(pro).freeze()
        pro.history = deque()
        proposal = preview(package, before)
        self.assertTrue(proposal.converted)
        self.assertGreaterEqual(len(proposal.issues), 2)
        renamed = tuple(replace(issue, message="Translated") for issue in proposal.issues)
        replace(proposal, issues=renamed).verify(package, before)
        changed = tuple(replace(issue, code="new") for issue in proposal.issues)
        with self.assertRaisesRegex(ValueError, "playback warnings"):
            replace(proposal, issues=changed).verify(package, before)
        self.assertFalse(pro.history)

    def test_explicit_save_without_a_ram_delta_still_requires_verified_recovery(self):
        pad = FakeApex6()
        current = apex_profiles.read_config(pad)
        apex6.export_config(self.path, current)
        plan = preview(apex6.load_package(self.path), current.freeze(), save=True)
        self.assertFalse(plan.plan.steps)
        pad.history = deque()
        def fail(_):
            raise OSError("disk full")
        with self.assertRaisesRegex(OSError, "disk full"):
            restore.apex(pad, plan, load=apex6.load_package, publish_recovery=fail)
        self.assertFalse(any(c == 0xa7 for c, _ in pad.history))

    def test_apex_recovery_must_read_back_exactly_before_dispatch(self):
        self.prepare(RestoreScope.APEX_PROFILE)
        library = apex6.Library(self.root)
        tampered = self.original.copy()
        tampered.motors.blob[-1] ^= 1
        with patch.object(library, "get", return_value=tampered), self.assertRaisesRegex(
                ValueError, "did not verify"):
            self.execute(publish=library.publish_recovery)
        self.assert_no_changes()


if __name__ == "__main__":
    unittest.main()
