#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One global field on a synthetic Apex, with an independent settings record."""
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import gpa6, identity
from flydigi.application.settings import PendingSettings, SettingCancelled, SettingChange, set_setting
from flydigi.domain.devices import SettingsRoute
from flydigi.drivers import journal
from flydigi.drivers.settings import ApexSettings
from flydigi.mock.apex6 import FakeApex6
from flydigi.storage import apex6, gpa6_settings, packages


class PendingSettingsTests(unittest.TestCase):
    def test_profile_settings_share_one_queue_and_require_each_readback(self):
        for route in (SettingsRoute.EDITOR, SettingsRoute.INDEPENDENT):
            for confirmed, reviewed in ((True, True), (False, True), (True, False)):
                with self.subTest(route=route, confirmed=confirmed, reviewed=reviewed):
                    queue = PendingSettings(route)
                    first = SettingChange("pad", "a", True)
                    last = SettingChange("pad", "b", 2)
                    self.assertTrue(queue.offer(first, ()))
                    self.assertFalse(queue.offer(SettingChange("pad", "b", 1), ("a",)))
                    self.assertFalse(queue.offer(last, ("a",)))
                    result = queue.complete(first, {"a": True, "b": 1}, confirmed=confirmed,
                                            reviewed=reviewed, baseline=None, current=None, observed=None)
                    if confirmed and reviewed:
                        self.assertEqual(result, last)
                    else:
                        self.assertIsNone(result)
                        self.assertFalse(queue.wanted)

    def test_unknown_route(self):
        with self.assertRaises(ValueError):
            PendingSettings(None)


class GlobalRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = patch.dict(os.environ, XDG_DATA_HOME=directory.name)
        home.start()
        self.addCleanup(home.stop)
        self.root = Path(directory.name) / "openflydigi/apex6/settings-recovery"
        self.pad = FakeApex6()
        self.retired = Event()

    def change(self, value=False, *, publisher=gpa6_settings.publish_recovery):
        change = SettingChange(self.pad.uid, "quick_switch", value)
        return set_setting(change, ApexSettings(self.pad, cancelled=self.retired, publish_recovery=publisher))

    def mutations(self):
        return [(cmd, data) for cmd, data in self.pad.history if cmd not in (1, 4, 7, 0xa1, 0xa3)]

    def test_change_only_global_and_reopen_exact_private_copy_before_dispatch(self):
        for sku, version, firmware in ((152, 22, 0x9041), (150, 25, 0x9086)):
            with self.subTest(sku=sku):
                self.pad = FakeApex6(device_type=sku, versions=(version, 110, 10))
                self.pad.main_firmware = firmware
                self.pad.change_profile(2)
                before = self.pad.ram(1)
                paths = []

                def publish(record):
                    self.assertFalse(self.mutations())
                    paths.append(gpa6_settings.publish_recovery(record))
                    self.assertFalse(self.mutations())
                    return paths[-1]

                result = self.change(publisher=publish)
                self.assertEqual(paths, [result.recovery_path])
                path, = paths
                self.assertEqual(path.parent, self.root)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                doc = json.loads(path.read_bytes())
                self.assertEqual(doc["source"]["uid"], self.pad.uid)
                self.assertEqual(doc["source"]["slot"], 2)
                self.assertEqual(doc["source"]["device_type"], sku)
                self.assertEqual(doc["source"]["firmware"][0], firmware)
                self.assertEqual(doc["source"]["format_versions"], list(self.pad.versions))
                self.assertEqual(doc["setting"], "quick_switch")
                self.assertIs(doc["settings"]["quick_switch"], True)
                self.assertEqual(doc["global_hex"], before.hex())
                self.assertEqual(doc["global_sha256"], hashlib.sha256(before).hexdigest())
                with self.assertRaises(ValueError):
                    apex6.load_config(path)
                self.assertFalse(apex6.Library().list())
                self.assertTrue(result.confirmed)
                self.assertFalse(result.save_acknowledged)
                self.assertEqual(self.mutations(), [(0xa0, b"\x14\0")])
                self.assertEqual({p[1] for cmd, p in self.pad.history if cmd == 0xa3}, {1})

    def test_noop_and_command_line_defaults_never_create_a_file(self):
        self.assertTrue(self.change(True).confirmed)
        self.assertFalse(self.mutations())
        result = set_setting(SettingChange(self.pad.uid, "quick_switch", False), ApexSettings(self.pad))
        self.assertIsNone(result.recovery_path)
        self.assertFalse(self.root.exists())

    def test_unrestorable_field_and_unknown_format_refuse_before_publication(self):
        for reason in ("format", "field"):
            with self.subTest(reason=reason):
                self.pad = FakeApex6()
                if reason == "format":
                    self.pad.versions = (26, 110, 10)
                else:
                    self.pad.global_data[6] = 2
                with self.assertRaises((gpa6.ProtocolError, identity.WrongDevice)):
                    self.change()
                self.assertFalse(self.mutations() or self.root.exists())

    def test_local_failure_or_changed_file_stops_before_a0(self):
        with patch.object(packages, "publish_bytes", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.change()
        with patch.object(packages, "read", return_value=b"{}"):
            with self.assertRaisesRegex(ValueError, "verify"):
                self.change()
        self.assertFalse(self.mutations())

    def test_publication_does_not_authorize_another_target_or_overwrite_a_later_edit(self):
        for reason in ("setting", "unrelated", "uid", "firmware", "slot", "retired"):
            with self.subTest(reason=reason):
                self.pad = FakeApex6()
                self.retired.clear()

                def changed(record):
                    path = gpa6_settings.publish_recovery(record)
                    if reason == "setting":
                        self.pad.global_data[6] = 0
                    elif reason == "unrelated":
                        self.pad.global_data[5] = 19
                    elif reason == "uid":
                        self.pad.uid = "ff" * 16
                    elif reason == "firmware":
                        self.pad.main_firmware ^= 1
                    elif reason == "slot":
                        self.pad.change_profile(1)
                    else:
                        self.retired.set()
                    return path

                with self.assertRaises((gpa6.ReloadRequired, identity.WrongDevice, SettingCancelled)):
                    self.change(publisher=changed)
                self.assertFalse(self.mutations())

    def test_unknown_switch_is_never_projected_to_a_false_recovery_value(self):
        self.pad.global_data[41] = 2
        record = self.change().recovery_path
        doc = json.loads(record.read_bytes())
        self.assertNotIn("stick_center_auto_adjust", doc["settings"])
        self.assertEqual(bytes.fromhex(doc["global_hex"])[41], 2)

    def test_invalid_global_prefix_refuses_the_record_and_write(self):
        ram = self.pad.ram
        for prefix in (b"\x02\0", b"\x01\x04", b"\x01\x02"):
            with self.subTest(prefix=prefix):
                with patch.object(self.pad, "ram", lambda number: prefix + ram(number)[2:]):
                    with self.assertRaises(gpa6.ReloadRequired):
                        self.change()
                self.assertFalse(self.mutations() or self.root.exists())

    def test_late_edit_prevents_rollback_after_lost_reply(self):
        self.pad.faults[0xa0] = deque(["drop"])
        original = gpa6.Protocol.set_global

        def race(protocol, field, data, **kwargs):
            if self.mutations():
                self.pad.global_data[5] = 23
            return original(protocol, field, data, **kwargs)

        with patch.object(gpa6.Protocol, "set_global", race), self.assertRaisesRegex(gpa6.ProtocolError, "rollback"):
            self.change()
        self.assertEqual(len(list(self.root.glob("*.json"))), 1)
        self.assertEqual(self.mutations(), [(0xa0, b"\x14\0")])
        self.assertEqual(self.pad.global_data[5], 23)

    def test_external_change_during_lost_reply_is_not_a_verified_rollback(self):
        send = self.pad.send
        def race(packet, **kwargs):
            result = send(packet, **kwargs)
            if packet[3] == 0xa0:
                self.pad.global_data[5] = 28
                return []
            return result
        with patch.object(self.pad, "send", race), self.assertRaises(journal.RollbackIncomplete):
            self.change()
        self.assertEqual(self.mutations(), [(0xa0, b"\x14\0")])
        self.assertEqual(self.pad.global_data[5], 28)

    def test_qualified_build_checks_global_crc_during_final_readback(self):
        self.pad = FakeApex6(versions=(25, 110, 10))
        self.pad.main_firmware = 0x9086
        send = self.pad.send
        def race(packet, **kwargs):
            if packet[3] == 0xa1 and self.mutations():
                self.pad.global_data[6] = 1
            return send(packet, **kwargs)
        with patch.object(self.pad, "send", race), self.assertRaises(gpa6.ReloadRequired):
            self.change()
        self.assertEqual(self.mutations(), [(0xa0, b"\x14\0")])

    def test_lost_reply_keeps_one_recovery_and_only_reverses_the_exact_change(self):
        before = self.pad.ram(1)
        self.pad.faults[0xa0] = deque(["drop"])
        with self.assertRaises(gpa6.ReplyTimeout):
            self.change()
        self.assertEqual(len(list(self.root.glob("*.json"))), 1)
        self.assertEqual(self.mutations(), [(0xa0, b"\x14\0"), (0xa0, b"\x14\1")])
        self.assertEqual(self.pad.ram(1), before)


if __name__ == "__main__":
    unittest.main()
