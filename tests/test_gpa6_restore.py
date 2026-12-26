#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 package identity and consent, exercised only on simulated controllers."""
from collections import deque
from dataclasses import replace
from functools import partial
import hashlib
from io import StringIO
from itertools import permutations, product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import gpa6
from flydigi.application import gpa6_edit
from flydigi.application.restore import preview
from flydigi.cli import apex6 as apex_cli, vader5 as vader_cli
from flydigi.cli.common import Context
from flydigi.codecs.gpa6 import blocks, inspection, rules, wire
from flydigi.domain import models
from flydigi.domain.devices import Driver
from flydigi.domain.gpa6_profile import RestoreScope
from flydigi.drivers import apex_profiles, bus, gpa6_capture, vader5
from flydigi.mock.apex6 import FakeApex6, FakeVader5, build_pad
from flydigi.storage import apex6, gpa6_packages, packages, vader5 as recovery, vader5_library
from flydigi.storage.catalog import Catalog, reviewed_loader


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
            path = self.root / (source.__name__ + ".json")
            source.export_config(path, config)
            for target, _ in cases:
                with self.subTest(source=source.SCHEMA, target=target.SCHEMA):
                    if source is target:
                        self.assertEqual(target.load_config(path).blocks(), config.blocks())
                    else:
                        with self.assertRaises(ValueError):
                            target.load_config(path)
        # Explicit import is the only supported full → portable conversion.
        full = self.root / (recovery.__name__ + ".json")
        self.assertEqual(vader5_library.load_config(full, allow_backup=True).blocks(), profile.blocks())

    def test_gpa6_scope_and_complete_identity_are_covered_by_the_digest(self):
        apex = apex_profiles.read_config(FakeApex6())
        pad = FakeVader5()
        vader = vader5.read_config(pad, expected_uid=pad.uid)
        for scope, export, load, config in (
                (RestoreScope.APEX_PROFILE, apex6.export_config, apex6.load_package, apex),
                (RestoreScope.APEX_FULL, apex6.export_backup, apex6.load_recovery, apex),
                (RestoreScope.VADER_PROFILE, vader5_library.export_config, vader5_library.load_package,
                 vader5_library.Profile.from_config(vader)),
                (RestoreScope.VADER_FULL, recovery.export_config, recovery.load_package, vader)):
            with self.subTest(scope=scope):
                path = self.root / scope.value
                export(path, config)
                package = load(path)
                self.assertEqual(package.scope, scope)
                self.assertEqual(set(package.contents.blocks()), {1, 4, 5, 6} if scope.full else {4, 5, 6})
                self.assertIs(package.contents.source()["mock"], True)
                data = path.read_bytes()
                for key, value in (("slot", 1), ("uid", "02" * 13 + "000000"), ("mock", False)):
                    doc = json.loads(data)
                    doc["source"][key] = value
                    path.write_text(json.dumps(doc))
                    with self.assertRaisesRegex(ValueError, "checksum"):
                        load(path)
                for marker in (None, 0, "true"):
                    doc = json.loads(data)
                    doc.pop("sha256")
                    doc["source"]["mock"] = marker
                    doc["sha256"] = packages.digest(doc)
                    path.write_text(json.dumps(doc))
                    with self.assertRaises(ValueError):
                        load(path)

    def test_portable_vader_snapshot_never_includes_controller_settings(self):
        pad = FakeVader5()
        live = vader5.read_config(pad, expected_uid=pad.uid)
        profile = vader5_library.Profile.from_config(live)
        profile.observed_global = live.global_data
        self.assertEqual(profile.freeze().blocks(), live.profile_blocks())

    def test_legacy_profile_and_backup_documents_remain_readable_in_their_original_scopes(self):
        apex = apex_profiles.read_config(FakeApex6())
        source = dict(apex.source)
        del source["mock"]  # Historical Apex profiles have no mock provenance.
        original = {"schema": "openflydigi.apex6.profile.v1", "name": apex.name, "source": source,
                    "blocks": {name: {"length": len(value), "sha256": hashlib.sha256(value).hexdigest(),
                                      "data_hex": value.hex()}
                               for name, ram in apex6.DOMAINS.items() for value in (apex.blocks()[ram],)}}
        self.path.write_text(json.dumps(original))
        entry = apex6.Library(self.root / "apex")
        legacy = entry.get(entry.import_file(self.path))
        self.assertEqual(legacy.source, source)
        self.assertEqual(legacy.blocks(), apex.blocks())
        self.assertNotIn(1, legacy.freeze().blocks())
        with self.assertRaises(ValueError):
            apex6.load_recovery(self.path)
        del apex.source["mock"]
        with self.assertRaises(ValueError):
            apex6.pack_config(apex)
        original["blocks"]["mapping"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "checksum"):
            apex6.unpack_config(json.dumps(original))

        pad = FakeVader5()
        vader = vader5.read_config(pad, expected_uid=pad.uid)
        for kind, reader, config in (("backup", recovery, vader),
                                     ("profile", vader5_library, vader5_library.Profile.from_config(vader))):
            doc = {"schema": f"openflydigi.vader5.{kind}.v1", "source": config.source,
                   "blocks": {blocks.RAM_BLOCKS[ram]: value.hex() for ram, value in config.blocks().items()}}
            if kind == "profile":
                doc["name"] = config.name
            doc["sha256"] = packages.digest(doc)
            self.path.write_text(json.dumps(doc))
            self.assertEqual(reader.load_config(self.path).blocks(), config.blocks())
            with self.assertRaises(ValueError):
                apex6.load_package(self.path, allow_backup=True)

    def test_library_discloses_full_copies_but_only_exports_verified_portable_profiles(self):
        apex = apex_profiles.read_config(FakeApex6())
        pad = FakeVader5()
        vader = vader5.read_config(pad, expected_uid=pad.uid)
        for storage, publish, full, before in (
                (apex6, apex6.export_backup, apex6.load_recovery, apex),
                (vader5_library, recovery.export_config, recovery.load_package, vader)):
            with self.subTest(storage=storage.__name__):
                library = storage.Library(self.root / storage.__name__)
                library.directory.mkdir()
                path = library.path("e" * 32)
                publish(path, before)
                entry, = library.list(include_packages=True)
                self.assertTrue(entry["full_backup"])
                with self.assertRaises(ValueError):
                    storage.load_package(path)
                package = entry["package"]
                self.assertEqual(package, storage.load_package(path, allow_backup=True))
                self.assertFalse(package.scope.full)
                self.assertNotIn(1, package.contents.blocks())
                original = full(path)
                self.assertTrue(original.contents.same_baseline(before.freeze()))
                self.assertEqual(original.sha256, package.sha256)
                library.export(entry["id"], self.path)
                self.assertEqual(storage.load_package(self.path).contents, package.contents)
                imported = library.import_file(path, name="Portable")
                self.assertNotIn(1, storage.load_package(library.path(imported)).contents.blocks())
                self.assertEqual(full(path), original)
                self.path.unlink()

    def test_offline_library_commands_are_identical_and_never_look_for_a_pad(self):
        apex = apex_profiles.read_config(FakeApex6())
        pad = FakeVader5()
        vader = vader5.read_config(pad, expected_uid=pad.uid)
        for cli, storage, publish, before in (
                (apex_cli, apex6, apex6.export_backup, apex),
                (vader_cli, vader5_library, recovery.export_config, vader)):
            with self.subTest(cli=cli.__name__), \
                    patch.object(bus, "find_nodes", side_effect=AssertionError("unexpected discovery")), \
                    patch.object(bus, "open_pad", side_effect=AssertionError("unexpected device open")):
                root = self.root / storage.__name__
                output = self.root / (storage.__name__ + ".json")
                publish(self.path, before)

                def invoke(*args):
                    context = Context(StringIO(), StringIO(), StringIO())
                    code = cli.main(["library", "--directory", str(root), *args], context)
                    self.assertEqual(code, 0, context.stderr.getvalue())
                    return json.loads(context.stdout.getvalue())

                self.assertEqual(invoke("list"), [])
                entry = invoke("import", str(self.path), "--name", "Game")["id"]
                row, = invoke("list")
                self.assertEqual((row["id"], row["name"]), (entry, "Game"))
                portable = invoke("show", entry)
                self.assertEqual(set(portable["blocks"]), {"mapping", "lighting", "motors"})
                self.assertEqual(invoke("export", entry, str(output)), {"exported": str(output)})
                self.assertEqual(json.loads(output.read_text()), portable)
                self.assertEqual(storage.load_config(output).blocks()[5], before.freeze().block(5))
                self.assertEqual(invoke("remove", entry), {"removed": entry})
                self.assertEqual(invoke("list"), [])
                self.path.unlink()

    def test_catalog_guards_slot_driver_and_recovery_domain(self):
        apex = apex_profiles.read_config(FakeApex6())
        pad = FakeVader5()
        vader = vader5.read_config(pad, expected_uid=pad.uid)
        with self.assertRaises(ValueError):
            Catalog(Driver.LEGACY)
        for driver, current, other in ((Driver.APEX6, apex, vader), (Driver.VADER5, vader, apex)):
            with self.subTest(driver=driver):
                catalog = Catalog(driver, self.root / driver.value)
                snapshot = current.freeze()
                for slot in (False, 1):
                    with self.assertRaises(ValueError):
                        catalog.add(snapshot, expected_slot=slot)
                    with self.assertRaises(ValueError):
                        catalog.export(self.path, snapshot, full=True, expected_slot=slot)
                self.assertFalse(self.path.exists())
                entry = catalog.add(snapshot, expected_slot=0)
                package = catalog.load_entry(entry)
                catalog.require_entry(entry, package)
                self.assertEqual(reviewed_loader(package)(package.path), package)
                publish = catalog.publisher("switch", path=self.path)
                with self.assertRaises(ValueError):
                    publish(other)
                self.assertIsNone(publish.path)
                self.assertEqual(publish(current), self.path)
                self.assertEqual(publish.path, self.path)
                self.assertIsNone(publish.entry)
                full = catalog.load_backup(self.path)
                self.assertTrue(full.contents.same_baseline(snapshot))
                self.assertEqual(reviewed_loader(full)(full.path), full)
                # Existing emergency restore commands may pass the full library path.
                # This never authorizes globals, even with an otherwise valid backup.
                copied = catalog.library.path("f" * 32)
                copied.write_bytes(self.path.read_bytes())
                portable = catalog.load_profile(copied)
                self.assertEqual(portable, catalog.load_entry(copied.stem))
                self.assertNotIn(1, portable.contents.blocks())
                self.assertEqual(catalog.load_backup(copied).contents, full.contents)
                outside = self.root / copied.name
                outside.write_bytes(copied.read_bytes())
                with self.assertRaises(ValueError):
                    catalog.load_profile(outside)
                self.assertEqual(catalog.load_profile(outside, extract=True).contents, portable.contents)
                outside.unlink()
                with self.assertRaises(ValueError):
                    catalog.require_entry(entry, replace(full, path=package.path))
                self.path.unlink()

    def test_wrong_controller_and_incomplete_live_captures_cannot_be_published(self):
        # A valid Apex UID can have the same suffix as a Vader UID.
        apex = apex_profiles.read_config(FakeApex6(uid="12" * 13 + "000000"))
        pad = FakeVader5()
        vader = vader5.read_config(pad, expected_uid=pad.uid)
        portable = vader5_library.Profile.from_config(vader)
        for driver, current, other, export in (
                (Driver.VADER5, vader, apex, vader5_library.export_config),
                (Driver.APEX6, apex, portable, apex6.export_config)):
            catalog = Catalog(driver, self.root / driver.value)
            with self.subTest(driver=driver, wrong_family=True):
                with self.assertRaises(ValueError):
                    export(self.path, other)
                self.assertFalse(self.path.exists())
            captured = current.freeze()
            for domains in (captured.values[1:], captured.values[:-1],
                            captured.values + ((42, b"extra"),), captured.values + captured.values[:1]):
                invalid = replace(captured, values=domains)
                with self.subTest(driver=driver, domains=[ram for ram, _ in domains]):
                    with self.assertRaises(ValueError):
                        catalog.add(invalid)
                    for full in (False, True):
                        with self.assertRaises(ValueError):
                            catalog.export(self.path, invalid, full=full)
                    self.assertFalse(self.path.exists())
                    self.assertFalse(catalog.library.directory.exists())

    def test_invalid_full_backup_cannot_be_laundered_into_a_portable_profile(self):
        for driver, pad, reader in ((Driver.APEX6, FakeApex6(), apex_profiles),
                                    (Driver.VADER5, FakeVader5(), vader5)):
            with self.subTest(driver=driver):
                captured = reader.read_config(pad, expected_uid=pad.uid).freeze()
                catalog = Catalog(driver, self.root / driver.value)
                catalog.export(self.path, captured, full=True)
                data = json.loads(self.path.read_bytes())
                data.pop("sha256")
                data["blocks"]["global"] = "ff" + data["blocks"]["global"][2:]
                data["sha256"] = packages.digest(data)
                self.path.write_text(json.dumps(data))
                with self.assertRaises(ValueError) as malformed:
                    catalog.load_profile(self.path, extract=True)
                self.assertNotIsInstance(malformed.exception, wire.ReloadRequired)
                with self.assertRaises(ValueError):
                    catalog.library.import_file(self.path)
                self.assertFalse(catalog.library.directory.exists())
                self.path.unlink()

    def test_only_complete_matching_live_captures_can_be_projected_to_a_profile(self):
        for driver, pad, reader in ((Driver.APEX6, FakeApex6(), apex_profiles),
                                    (Driver.VADER5, FakeVader5(), vader5)):
            live = reader.read_config(pad, expected_uid=pad.uid)
            catalog = Catalog(driver, self.root / driver.value)
            for label, raw in (("slot", bytes([1, 3]) + live.freeze().block(1)[2:]), ("length", b"\x01\x00")):
                with self.subTest(driver=driver, label=label):
                    captured = live.freeze()
                    invalid = replace(captured, values=((1, raw), *captured.values[1:]))
                    with self.assertRaises(ValueError):
                        catalog.add(invalid)
                    with self.assertRaises(ValueError):
                        catalog.export(self.path, invalid, full=False)
                    self.assertFalse(self.path.exists() or catalog.library.directory.exists())

    def test_direct_apex_exports_validate_live_origins_but_keep_portable_edits_independent(self):
        library = apex6.Library(self.root / "apex")
        live = apex_profiles.read_config(FakeApex6())
        portable = apex6.unpack_config(apex6.pack_config(live), cfg_id=3)
        live.require_global()[1] = 3
        with self.assertRaises(ValueError):
            library.add(live)
        with self.assertRaises(ValueError):
            apex6.export_config(self.path, live)
        self.assertFalse(self.path.exists() or library.directory.exists())

        portable.name = "Edited on slot 4"
        portable.motors.blob[-3:] = b"abc"
        entry = library.add(portable)
        apex6.export_config(self.path, portable)
        self.assertEqual(self.path.read_bytes(), library.portable_bytes(entry))
        restored = apex6.load_config(self.path)
        self.assertEqual(restored.name, portable.name)
        self.assertEqual(restored.blocks(), portable.blocks())
        self.assertEqual(restored.source["slot"], 0)
        self.assertIsNone(restored.observed_global)

    def test_recovery_rejects_replaced_bytes_even_when_config_and_document_checksum_are_valid(self):
        publish = packages.publish_bytes

        def substitute(path, content):
            # The Vader full configuration omits its presentation name when decoded.
            body = json.loads(content)
            body.pop("sha256")
            body["name"] = "Another label"
            body["sha256"] = packages.digest(body)
            publish(path, packages.encode(body, sort_keys=True))

        for driver, pad, reader in ((Driver.APEX6, FakeApex6(), apex_profiles),
                                    (Driver.VADER5, FakeVader5(), vader5)):
            with self.subTest(driver=driver):
                current = reader.read_config(pad, expected_uid=pad.uid)
                catalog = Catalog(driver, self.root / driver.value)
                publisher = catalog.publisher("restore", path=self.path)
                with patch.object(packages, "publish_bytes", substitute), self.assertRaisesRegex(
                        ValueError, "did not verify"):
                    publisher(current)
                self.assertIsNone(publisher.path)
                self.assertIsNone(publisher.entry)
                self.assertTrue(catalog.load_backup(self.path).contents.same_baseline(current.freeze()))
                self.path.unlink()

    def test_automatic_recovery_keeps_public_format_and_location_without_granting_restore_consent(self):
        apex = apex_profiles.read_config(FakeApex6())
        pad = FakeVader5()
        vader = vader5.read_config(pad, expected_uid=pad.uid)
        for driver, current, folder in ((Driver.APEX6, apex, "apex6"), (Driver.VADER5, vader, "vader5")):
            for operation in ("edit", "switch", "restore"):
                with self.subTest(driver=driver, operation=operation), patch.dict(
                        os.environ, XDG_DATA_HOME=str(self.root)):
                    catalog = Catalog(driver)
                    publish = catalog.publisher(operation)
                    path = publish(current)
                    in_library = driver is Driver.APEX6 and operation in ("switch", "restore")
                    directory = self.root / "openflydigi" / folder / ("profiles" if in_library else "recovery")
                    self.assertEqual(path.parent, directory)
                    self.assertEqual(path.stat().st_mode & 0o077, 0)
                    self.assertEqual(publish.entry, path.stem if in_library else None)
                    with self.assertRaises(ValueError):
                        publish(current)
                    baseline = current.freeze()
                    name = baseline.name or f"Profile {baseline.slot + 1}"
                    if in_library:
                        name = f"Before {operation} — profile {baseline.slot + 1}"
                        self.assertNotIn(1, catalog.load_entry(publish.entry).contents.blocks())
                    else:
                        with self.assertRaises(ValueError):
                            catalog.load_profile(path)
                    body = {"schema": "openflydigi.gpa6.backup.v2", "scope": catalog.backup_scope.value,
                            "source": baseline.source(), "name": name,
                            "blocks": {blocks.RAM_BLOCKS[ram]: value.hex() for ram, value in baseline.values}}
                    self.assertEqual(path.read_bytes(), packages.encode(
                        {**body, "sha256": packages.digest(body)}, sort_keys=True))
                    self.assertTrue(catalog.load_backup(path).contents.same_baseline(baseline))


class RestoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "backup.json"

    def prepare(self, scope, *, save=False, desktop=False):
        apex = scope in (RestoreScope.APEX_PROFILE, RestoreScope.APEX_FULL)
        self.pad = FakeApex6() if apex else FakeVader5()
        driver = apex_profiles if apex else vader5
        self.original = driver.read_config(self.pad, expected_uid=self.pad.uid)
        wanted = self.original.copy()
        wanted.lighting = blocks.encode_lighting(
            {"base": {"mode": 5, "config": {"brightness": 30, "speed": 42}}})
        if apex:
            data = bytearray(wanted.observed_global)
            data[5] = 23
            wanted.observed_global = bytes(data)
            apex6.export_backup(self.path, wanted)
            self.load = apex6.load_recovery if scope.full else partial(apex6.load_package, allow_backup=True)
            pad_type = apex_profiles.Apex6
        else:
            wanted.global_data[5] = 23
            recovery.export_config(self.path, wanted)
            self.load = (recovery.load_package if scope is RestoreScope.VADER_FULL
                         else partial(vader5_library.load_package, allow_backup=True))
            pad_type = vader5.Gpa6Vader5
        connection = gpa6_capture.Connection(self.pad, scope.driver, self.pad.uid) if desktop else None
        self.selected = pad_type(self.pad, self.pad.uid, connection=connection)
        self.pad.history = deque()
        self.review = preview(self.load(self.path), self.original.freeze(), save=save)
        self.assertEqual(self.review.package.scope, scope)
        self.assertFalse(self.pad.history)
        self.copies = []

    def execute(self, *, publish=None):
        return self.selected.restore(self.review, load=self.load,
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
            (149, 0x9086, True, (110, "1.9"), True),
        ):
            with self.subTest(sku=sku, version=version):
                build = rules.from_info(dict(device_type=sku, firmware=[version]))
                self.assertEqual((build.verify_mapping_crc, build.verify_global_crc), (crc, crc))
                self.assertEqual((build.retained_mapping, build.measured), (retained, measured))

    def test_apex_review_uses_the_destination_playback_rule(self):
        self.prepare(RestoreScope.APEX_PROFILE)
        info = self.original.source
        build = replace(rules.from_info(info), long_press_ms=450, evidence="synthetic timing")
        with patch.object(rules, "APEX_BUILDS", {info["firmware"][0]: build}), \
                patch.object(inspection, "playback_issues", return_value=()) as inspect:
            preview(self.load(self.path), self.original.freeze())
            self.assertIs(inspect.call_args.kwargs["rules"], build)
        self.assert_no_changes()

    def test_portable_restore_between_apex_editions_keeps_destination_identity_and_grips(self):
        for source, target in permutations((*gpa6.SKUS, 201), 2):
            with self.subTest(source=source, target=target):
                spec = dict(code="k6", firmware="9.0.8.6", usb_product=0x2502)
                original = build_pad("mock:pad0", 0, dict(spec, device_type=source))
                pad = build_pad("mock:pad1", 1, dict(spec, device_type=target))
                if (original.features ^ pad.features) & 0x80:
                    pad.maps[0][24] = 75
                profile = apex_profiles.read_config(original)
                profile.mapping.set_activators("m1", [dict(type="simple", target="x")])
                path = self.root / f"{source}-{target}.json"
                apex6.export_config(path, profile)
                before = apex_profiles.read_config(pad).freeze()
                review = preview(apex6.load_package(path), before, save=True)
                copies = []
                result = apex_profiles.Apex6(pad, pad.uid).restore(review, load=apex6.load_package, publish_recovery=copies.append)
                self.assertEqual(review.package.contents.source()["device_type"], source)
                self.assertEqual((result.uid, result.source()["device_type"]), (pad.uid, target))
                self.assertEqual(result.block(6)[23:27], before.block(6)[23:27])
                self.assertTrue(copies[0].freeze().same_baseline(before))
                self.assertEqual(result.global_data, before.global_data)
                self.assertEqual(blocks.mapping_header(result.block(5))["version"], "1.10")
                pad.power_cycle()
                saved = apex_profiles.read_config(pad)
                self.assertEqual(saved.mapping.activators("m1")[0]["target"]["id"], "x")

    def test_vader_editions_transfer_portable_profiles_and_preserve_destination(self):
        for source, target in permutations((*models.VADER5_SKUS, 201), 2):
            with self.subTest(source=source, target=target):
                original = FakeVader5(device_type=source, usb_product=0x2401)
                pad = FakeVader5(device_type=target, usb_product=0x2401, uid="cc" * 13 + "000000")
                config = vader5.read_config(original, expected_uid=original.uid)
                edited = gpa6_edit.edited(config, {
                    "bindings": [{"source": "m1", "activators": [{"type": "simple", "target": "x"}]}],
                })
                profile = vader5_library.Profile.from_config(edited)
                path = self.root / f"{source}-{target}.json"
                vader5_library.export_config(path, profile)
                pad.maps[0][24] = 74
                before = vader5.read_config(pad, expected_uid=pad.uid).freeze()
                review = preview(vader5_library.load_package(path), before, save=True)
                copies = []
                result = vader5.Gpa6Vader5(pad, pad.uid).restore(
                    review, load=vader5_library.load_package, publish_recovery=copies.append)
                self.assertEqual(review.package.contents.source()["device_type"], source)
                self.assertEqual((result.uid, result.source()["device_type"]), (pad.uid, target))
                self.assertEqual(result.block(6)[23:], before.block(6)[23:])
                self.assertEqual(result.global_data, before.global_data)
                self.assertTrue(copies[0].freeze().same_baseline(before))
                pad.power_cycle()
                saved = vader5.read_config(pad, expected_uid=pad.uid)
                self.assertEqual(saved.mapping.activators("m1")[0]["target"]["id"], "x")

    def test_family_evidence_in_new_edition_backups_is_scoped_and_survives_catalog_updates(self):
        for code, product_id, reader, write, load in (
            ("k6", 0x2502, apex_profiles, apex6.export_backup, apex6.load_recovery),
            ("f5", 0x2401, vader5, recovery.export_config, recovery.load_package),
        ):
            with self.subTest(code=code):
                pad = build_pad("mock:pad0", 0, dict(code=code, device_type=201, usb_product=product_id))
                config = reader.read_config(pad, expected_uid=pad.uid)
                self.assertEqual(config.source["usb_product"], product_id)
                config.lighting = blocks.encode_lighting({
                    "base": {"mode": 5, "config": {"brightness": 30, "speed": 42}},
                })
                write(self.path, config)
                for key, value in (("usb_product", None), ("usb_product", 0x2501),
                                   ("usb_product", 0x2401 if code == "k6" else 0x2502),
                                   ("device_type", 151), ("device_type", 255)):
                    invalid = config.copy()
                    if value is None:
                        invalid.source.pop(key)
                    else:
                        invalid.source[key] = value
                    with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                        invalid.validate()
                with patch.dict(models.DEVICE_TYPES, {201: code}):
                    current = reader.read_config(pad, expected_uid=pad.uid)
                    self.assertNotIn("usb_product", current.source)
                    package = load(self.path)
                    driver = apex_profiles.Apex6 if code == "k6" else vader5.Gpa6Vader5
                    review = preview(package, current.freeze(), save=True)
                    copies = []
                    result = driver(pad, pad.uid).restore(review, load=load, publish_recovery=copies.append)
                    self.assertEqual(result.blocks(), config.freeze().blocks())
                    self.assertNotIn("usb_product", result.source())
                    self.assertTrue(copies[0].freeze().same_baseline(current.freeze()))
                    current.source["device_type"] = 130 if code == "f5" else 149
                    with self.assertRaisesRegex(ValueError, "Full backup"):
                        preview(package, current.freeze())
                self.path.unlink()

    def test_apex_edition_compatibility_is_limited_to_portable_profiles(self):
        self.prepare(RestoreScope.APEX_PROFILE)
        destination = self.original.copy()
        destination.source["device_type"] = 153
        with self.assertRaisesRegex(ValueError, "Full backup"):
            preview(apex6.load_recovery(self.path), destination.freeze())
        with self.assertRaisesRegex(ValueError, "device_type"):
            apex_profiles.write_config(self.pad, destination)
        for changed, reason in ((dict(features_raw=destination.source["features_raw"] ^ 16), "capabilities"),
                                (dict(format_versions=[25, 19, 10]), "format_versions")):
            with self.subTest(changed=changed):
                other = destination.copy()
                other.source.update(changed)
                with self.assertRaisesRegex(ValueError, reason):
                    preview(self.load(self.path), other.freeze())
        self.assert_no_changes()

    def test_a_different_pro_edition_never_counts_as_the_original_slot(self):
        source = build_pad("mock:pad0", 0, dict(code="k6", device_type=152, firmware="9.0.8.6"))
        original = apex_profiles.read_config(source)
        apex6.export_config(self.path, original)
        package = apex6.load_package(self.path)
        self.assertFalse(preview(package, original.freeze()).converted)
        other = original.copy()
        other.source["device_type"] = 153
        self.assertTrue(preview(package, other.freeze()).converted)

    def test_restore_refuses_unreviewed_steps_even_with_the_original_file(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope)
                self.review = replace(self.review, plan=replace(self.review.plan, steps=(), wanted=self.review.plan.before))
                with self.assertRaisesRegex(ValueError, "conversion changed"):
                    self.execute()
                self.assert_no_changes()
                self.assertFalse(self.copies)
                self.path.unlink()

    def test_restore_rejects_another_drivers_scope_before_opening_the_file(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope)
                other = vader5.Gpa6Vader5 if isinstance(self.selected, apex_profiles.Apex6) else apex_profiles.Apex6
                with self.assertRaisesRegex(ValueError, "scope differs"):
                    other(self.pad, self.pad.uid).restore(self.review, load=lambda path: self.fail(path), publish_recovery=self.copies.append)
                self.assertFalse(self.pad.history)
                self.assertFalse(self.copies)
                self.path.unlink()

    def test_scopes_and_verified_recovery(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope)
                result = self.execute()
                self.assertEqual(self.copies[0].freeze().blocks(), self.original.freeze().blocks())
                self.assertEqual(result.block(4), self.review.plan.wanted.block(4))
                self.assertNotEqual(result.block(4), self.original.blocks()[4])
                if scope.full:
                    self.assertEqual(self.pad.ram(1)[5], 23)
                else:
                    self.assertEqual(self.pad.ram(1), self.original.freeze().block(1))
                self.assertFalse(any(c == 0xa7 for c, _ in self.pad.history))
                self.path.unlink()

    def test_desktop_noop_verifies_the_live_destination_without_another_copy(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope, desktop=True)
                restored = self.execute()
                self.assertTrue(self.copies[0].freeze().same_baseline(self.original.freeze()))
                self.review = preview(self.load(self.path), restored)
                self.pad.history.clear()
                self.assertTrue(self.execute().same_baseline(restored))
                self.assertEqual(len(self.copies), 1)
                self.assertCountEqual([cmd for cmd, _ in self.pad.history], [1, 7] + [0xa3] * 4)
                self.path.unlink()

    def test_desktop_shortcut_during_recovery_stops_the_first_write(self):
        for scope in RestoreScope:
            with self.subTest(scope=scope):
                self.prepare(scope, desktop=True)
                with self.assertRaisesRegex(wire.ReloadRequired, "slot changed"):
                    self.execute(publish=lambda _: self.pad.change_profile(1))
                self.assert_no_changes()
                self.path.unlink()

    def test_desktop_verifies_the_global_edit_before_uploading_lighting(self):
        for scope in (RestoreScope.APEX_FULL, RestoreScope.VADER_FULL):
            with self.subTest(scope=scope):
                self.prepare(scope, desktop=True)
                self.execute()
                history = list(self.pad.history)
                commands = [cmd for cmd, _ in history]
                start, end = commands.index(0xa0), commands.index(0xa4)
                self.assertEqual(history[start + 1:end].count((0xa3, bytes([1, 1]))), 1)
                self.assertEqual(self.pad.ram(1), self.review.plan.wanted.block(1))
                self.path.unlink()

    def test_honest_checksum_cannot_authorize_incompatible_full_recovery(self):
        for scope in (RestoreScope.APEX_FULL, RestoreScope.VADER_FULL):
            self.prepare(scope)
            data = self.path.read_bytes()
            for change in ("uid", "mock", "firmware", "slot", "global", "motors", "unsupported"):
                with self.subTest(scope=scope, change=change):
                    body = json.loads(data)
                    del body["sha256"]
                    source = body["source"]
                    if change == "uid":
                        source["uid"] = "02" * 13 + "000000"
                    elif change == "mock":
                        source["mock"] = False
                    elif change == "firmware":
                        source["firmware"][1] ^= 1
                    else:
                        key = "motors" if change == "motors" else "global"
                        raw = bytearray.fromhex(body["blocks"][key])
                        if change == "slot":
                            raw[1] = source["slot"] = 1
                        elif change == "unsupported":
                            raw[6] = 2  # Unknown switch encoding, not an OFF state.
                        else:
                            raw[-1] ^= 1  # Reserved bytes have no authorized write path.
                        body["blocks"][key] = raw.hex()
                    body["sha256"] = packages.digest(body)
                    self.path.write_text(json.dumps(body))
                    with self.assertRaises(ValueError):
                        preview(self.load(self.path), self.original.freeze(), save=True)
                    self.assert_no_changes()
            self.path.unlink()

    def test_portable_profiles_cannot_cross_the_mock_boundary(self):
        for scope in (RestoreScope.APEX_PROFILE, RestoreScope.VADER_PROFILE):
            with self.subTest(scope=scope):
                self.prepare(scope)
                destination = self.original.copy()
                destination.source["mock"] = False
                with self.assertRaisesRegex(ValueError, "mock"):
                    preview(self.load(self.path), destination.freeze())
                self.assert_no_changes()
                self.path.unlink()

    def test_later_lighting_failure_reverts_the_prior_global_step(self):
        for scope, desktop in product((RestoreScope.APEX_FULL, RestoreScope.VADER_FULL), (False, True)):
            with self.subTest(scope=scope, desktop=desktop):
                self.prepare(scope, save=not desktop, desktop=desktop)
                self.pad.faults[0xa4] = deque(["write_error"])
                with self.assertRaisesRegex((OSError, ValueError), "write failure"):
                    self.execute()
                commands = [cmd for cmd, _ in self.pad.history]
                self.assertEqual(commands.count(0xa0), 2)
                self.assertNotIn(0xa7, commands)
                for ram, value in self.original.freeze().blocks().items():
                    self.assertEqual(self.pad.ram(ram), value)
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

    def test_profile_only_consent_never_covers_a_full_backup(self):
        for scope, load in ((RestoreScope.VADER_PROFILE, recovery.load_package),
                            (RestoreScope.APEX_PROFILE, apex6.load_recovery)):
            self.prepare(scope)
            self.load = load
            with self.assertRaisesRegex(ValueError, "scope changed"):
                self.execute()
            self.assert_no_changes()
            self.path.unlink()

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
                gpa6.Protocol(self.pad).configure_trigger(0, 2, bytes((4, 5, 6)))
                self.pad.history.clear()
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
            apex_profiles.Apex6(pad, pad.uid).restore(plan, load=apex6.load_package, publish_recovery=fail)
        self.assertFalse(any(c == 0xa7 for c, _ in pad.history))

    def test_recovery_must_decode_exactly_before_dispatch(self):
        unpack = gpa6_packages.Backup.unpack

        def tamper(format, raw):
            recovered = unpack(format, raw)
            recovered.require_global()[5] ^= 1
            return recovered

        for scope in (RestoreScope.APEX_PROFILE, RestoreScope.VADER_PROFILE):
            with self.subTest(scope=scope):
                self.prepare(scope)
                publisher = Catalog(scope.driver).publisher("restore", path=self.root / scope.value)
                with patch.object(gpa6_packages.Backup, "unpack", tamper), self.assertRaisesRegex(
                        ValueError, "did not verify"):
                    self.execute(publish=publisher)
                self.assertIsNone(publisher.path)
                self.assert_no_changes()
                self.path.unlink()


if __name__ == "__main__":
    unittest.main()
