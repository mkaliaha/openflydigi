#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Vader 5 Pro legacy profiles, receiver framing and GPA6 diagnostics."""
from collections import deque
from functools import partial
from contextlib import ExitStack
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import blobs, device, factory_config, gpa6, identity, profile_write, registry, settings
from flydigi.application import gpa6_edit
from flydigi.codecs.gpa6 import blocks, inspection, migration, profile as xmul, rules
from flydigi.domain.devices import Driver
from flydigi.drivers import apex_profiles, bus, gpa6_capture, vader5
from flydigi.storage import apex6, vader5 as backup
from flydigi.codecs import legacy
from flydigi.codecs.legacy import layout
from flydigi.drivers import legacy_profiles as transfers
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from flydigi.mock.pad import FakePad


class FirmwareTests(unittest.TestCase):
    def probe(self, pad):
        return registry.probe_pad(pad, registry.blank(pad.path, registry.KIND_PAD), deep=True)

    def test_only_legacy_vaders_on_the_supported_branch_are_drivable(self):
        for device_type, name in ((130, "Vader 5 Pro"), (144, "Vader 5 Pro Dragon Ball Z"),
                                  (145, "Vader 5 Pro Elysia Elite")):
            for version in ("7.1.4.4", "7.1.5.4"):
                with self.subTest(device_type=device_type, version=version):
                    pad = FakePad(device_type=device_type, firmware=version)
                    self.assertTrue(self.probe(pad)["supported"])
                    self.assertEqual(identity.require(pad)["code"], "f5")
            for version in (None, "7.0.4.5", "7.2.0.0", "7.2.2.8", "7.10.0.0", "8.0.0.0"):
                with self.subTest(device_type=device_type, version=version):
                    pad = FakePad(device_type=device_type, firmware=version)
                    with patch.object(pad, "send", wraps=pad.send) as send:
                        entry = self.probe(pad)
                        self.assertEqual(entry["model"], name)
                        self.assertFalse(entry["supported"])
                        self.assertIn(version or "unknown", entry["error"])
                        self.assertIsNone(entry["uid"])
                        with self.assertRaisesRegex(identity.WrongDevice, "7.1.x.x"):
                            identity.require(pad, "f5")
                        with self.assertRaises(identity.WrongDevice):
                            transfers.reset_config(pad, 0, factory=factory_config, expected_uid=pad.uid)
                        self.assertEqual([call.args[0][3] for call in send.call_args_list], [1, 1, 1])

    def test_gpa6_vader_is_inventory_only_even_with_a_legacy_version(self):
        pad = FakeApex6(device_type=130)
        info = gpa6.Protocol(pad).info()
        info["firmware"] = (0x7154,) + info["firmware"][1:]
        with patch.object(gpa6.Protocol, "info", return_value=info):
            pad.history.clear()
            entry = self.probe(pad)
            self.assertIn("GPA6", entry["error"])
            self.assertFalse(entry["supported"])
            self.assertNotIn("format_versions", entry)
            with self.assertRaisesRegex(identity.WrongDevice, "GPA6"):
                identity.require(pad)
            self.assertFalse(pad.history)

    def test_apex_5_does_not_inherit_vader_firmware_limits(self):
        for version in (None, "7.0.4.5", "7.2.2.8"):
            pad = FakePad(device_type=128, firmware=version)
            self.assertTrue(self.probe(pad)["supported"])
            self.assertEqual(identity.require(pad)["code"], "k5")

    def test_controller_is_checked_again_when_opened_by_path(self):
        pad = FakePad(device_type=130, firmware="7.2.2.8")
        with patch.object(registry, "open_pad", return_value=pad), \
                patch.object(pad, "send", wraps=pad.send) as send:
            with self.assertRaisesRegex(identity.WrongDevice, "7.2.2.8"):
                registry.open_identified_pad(pad.path, "f5", expected_uid=pad.uid)
            self.assertEqual([call.args[0][3] for call in send.call_args_list], [1])


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeVader5()

    def test_a1_separates_live_and_stored_mappings_from_lighting_and_motors(self):
        p = gpa6.Protocol(self.pad)
        original = p.config_state()
        self.assertEqual(original[1], int.from_bytes(self.pad.ram(5)[2:4], "little"))
        self.assertEqual(original[2:5], (0, 0, 0))
        self.pad.configs[0][4] = blocks.encode_lighting({"base": {"mode": 0}})
        p.configure_trigger(1, 0)
        self.assertEqual(p.config_state(), original)
        mapping = xmul.timing(self.pad.ram(5), double_ms=480)
        p.write_ram(5, mapping, expected=p.ram_info(5))
        changed = p.config_state()
        self.assertNotEqual(changed[1], original[1])
        self.assertEqual(changed[1], int.from_bytes(mapping[2:4], "little"))
        self.pad.change_profile(1)
        self.assertEqual(p.config_state(), (1, changed[1], original[1], 0, 0, original[5]))
        self.pad.change_profile(2)
        self.assertEqual(p.config_state(), (2, changed[1], 0, original[1], 0, original[5]))

    def probe(self):
        return registry.probe_pad(self.pad, registry.blank(self.pad.path, registry.KIND_PAD), deep=True)

    def test_gpa6_discovery_does_not_authorize_legacy_or_apex_editors(self):
        entry = self.probe()
        self.assertTrue(entry["vader5_gpa6"])
        self.assertFalse(entry["supported"] or entry["experimental"] or entry["error"])
        self.assertEqual(entry["format_versions"], (22, 110, 10))
        self.assertEqual(registry.key(entry), f"uid:{self.pad.uid}")
        self.assertEqual([cmd for cmd, _ in self.pad.history], [1, 4, 7])
        for operation in (lambda: identity.require(self.pad, "f5"),
                          lambda: apex_profiles.snapshot(self.pad),
                          lambda: identity.require_apex6_info(self.pad)):
            with self.assertRaises(identity.WrongDevice):
                operation()
        self.assertNotIn(0xa3, [cmd for cmd, _ in self.pad.history])

    def test_unknown_identity_formats_or_uid_never_open_ram(self):
        for field, value in (("device_type", 201), ("device_type", 151),
                             ("main_firmware", 0x7229), ("features", 0x37),
                             ("versions", (22, 19, 10)), ("versions", (25, 110, 10)),
                             ("versions", (22, 110, 11)), ("uid", "0" * 32), ("uid", "1" * 32)):
            with self.subTest(field=field, value=value), patch.object(self.pad, field, value):
                entry = self.probe()
                self.assertTrue(entry["error"])
                self.assertFalse(entry.get("vader5_gpa6") or entry["uid"])
                error = gpa6.ReloadRequired if field == "versions" else identity.WrongDevice
                with self.assertRaises(error):
                    vader5.snapshot(self.pad, expected_uid=self.pad.uid)
        self.assertTrue(all(cmd in (1, 4, 7) for cmd, _ in self.pad.history))

    def test_gpa6_reader_refuses_a_legacy_only_layout_before_any_commands(self):
        pad = FakePad(device_type=130, firmware="7.1.5.4")
        with patch.object(pad, "send", wraps=pad.send) as send, self.assertRaises(identity.WrongDevice):
            gpa6_capture.qualify(pad, Driver.VADER5)
        send.assert_not_called()

    def test_active_slot_mapping_macros_and_motor_bytes_are_read_only(self):
        self.pad.change_profile(2)
        profile = xmul.MappingConfig(self.pad.ram(5))
        steps = [{"key": "x", "event": 1, "delay": 0}, {"key": "x", "event": 0, "delay": 17}]
        profile.set_macro(1, steps)
        profile.set_activators("c", [{"type": "simple", "target": {"type": "macro", "macro_id": 1}}])
        profile.set_activators("z", [{"type": "simple", "target": "x"}])
        self.pad.configs[2][5] = bytes(profile.blob)
        self.pad.maps[2][12:16] = b"\x02\0\x40\x01"
        data = vader5.snapshot(self.pad, expected_uid=self.pad.uid)
        self.assertEqual(data["schema"], "openflydigi.vader5.snapshot.v1")
        self.assertEqual(data["active_slot"], 2)
        self.assertEqual(set(data["blocks"]), {"global", "lighting", "mapping", "motors"})
        for block in data["blocks"].values():
            self.assertEqual(bytes.fromhex(block["data_hex"]), self.pad.ram(block["ram_id"]))
        decoded = data["blocks"]["mapping"]["decoded"]
        self.assertEqual(decoded["version"], "1.8")
        layer = decoded["layers"][0]
        self.assertEqual(layer["overrides"]["c"]["activators"][0]["target"]["macro_id"], 1)
        self.assertEqual(layer["overrides"]["z"], "x")
        self.assertEqual(layer["macros"][0]["steps"], steps)
        self.assertEqual(data["blocks"]["motors"]["decoded"]["triggers"]["right"],
                         {"mode": 2, "params_hex": "004001"})
        self.assertTrue(all(cmd in (1, 4, 7, 0xa1, 0xa3) for cmd, _ in self.pad.history))
        with self.assertRaises(ValueError):
            apex6.unpack_config(json.dumps(data))
        with self.assertRaises(gpa6.ProtocolError):
            blocks.mapping_header(profile.blob, protocol_version=110)

    def test_changed_device_or_configuration_discards_snapshot(self):
        with self.assertRaises(identity.WrongDevice):
            vader5.snapshot(self.pad, expected_uid=self.pad.uid[:26])
        self.assertNotIn(0xa3, [cmd for cmd, _ in self.pad.history])
        for field, value, error in (("main_firmware", 0x7229, identity.WrongDevice),
                                    ("features", 0, identity.WrongDevice),
                                    ("slot", 1, gpa6.ReloadRequired),
                                    ("versions", (22, 19, 10), gpa6.ReloadRequired)):
            pad = FakeVader5()
            ram = pad.ram
            def replace(ram_id):
                setattr(pad, field, value)
                return ram(ram_id)
            with self.subTest(field=field), patch.object(pad, "ram", side_effect=replace):
                with self.assertRaises(error):
                    vader5.snapshot(pad, expected_uid=pad.uid)

    def test_opaque_mapping_preserved_but_empty_block_rejected(self):
        self.pad.configs[0][5] = b"unexpected mapping"
        data = vader5.snapshot(self.pad, expected_uid=self.pad.uid)
        block = data["blocks"]["mapping"]
        self.assertIn("decode_error", block)
        self.assertEqual(bytes.fromhex(block["data_hex"]), self.pad.ram(5))
        self.pad.configs[0][5] = b""
        with self.assertRaisesRegex(gpa6.ProtocolError, "empty"):
            vader5.snapshot(self.pad, expected_uid=self.pad.uid)

    def test_offline_migration_keeps_shift_ids_without_relaxing_apex_gate(self):
        config = xmul.MappingConfig(self.pad.ram(5))
        config.ensure_layer(3)
        config.set_activators("c", [{"type": "simple", "target": "x"}], layer=3)
        before = bytes(config.blob)
        with self.assertRaises(gpa6.ProtocolError):
            migration.mapping_for_write(before, 110)
        upgraded = xmul.MappingConfig(migration.upgrade_to_110(config.blob))
        self.assertEqual(bytes(config.blob), before)
        self.assertEqual(upgraded.layer_ids(), [0, 1, 2, 3])
        self.assertEqual(upgraded.activators("c", layer=3), config.activators("c", layer=3))
        self.assertNotIn("activation_warnings", inspection.describe(upgraded.blob, rules=rules.VADER_7228))

    def test_110_diagnostics_distinguish_sources_from_unloadable_outputs(self):
        config = xmul.MappingConfig(self.pad.ram(5))
        config.set_activators("m1", [{"type": "simple", "target": "none"}])
        self.assertNotIn("activation_warnings", inspection.describe(config.blob, rules=rules.VADER_7228))
        config = xmul.MappingConfig(migration.upgrade_to_110(config.blob))
        config.set_activators("c", [])
        config.set_activators("z", [{"type": "simple", "target": "m2"}])
        config.set_macro(1, [{"key": "z", "event": 1, "delay": 0},
                             {"key": "z", "event": 0, "delay": 17}])
        config.set_trigger_zones("left", [{"start": 10, "stop": 80,
                                          "target": {"type": "btn_gamepad", "id": "c"}}])
        self.pad.configs[0][5] = bytes(config.blob)
        block = vader5.snapshot(self.pad, expected_uid=self.pad.uid)["blocks"]["mapping"]
        self.assertEqual(block["data_hex"], config.blob.hex())
        self.assertCountEqual(block["decoded"]["activation_warnings"], [
            "Layer 0 m1 uses unsupported onboard output none",
            "Layer 0 c has an empty override",
            "Layer 0 z uses unsupported onboard output m2",
            "Layer 0 macro 1 uses unsupported onboard output z",
            "Layer 0 left trigger uses unsupported onboard output c",
        ])

    def test_repeated_toggles_and_timed_actions_remain_readable_and_repairable(self):
        config = xmul.MappingConfig(migration.upgrade_to_110(self.pad.ram(5)))
        config.ensure_layer(1)
        for kind in ("toggle", "timing_single", "timing_double", "timing_long"):
            actions = [{"type": kind, "target": key} for key in "ab"]
            config.set_activators("c", actions, layer=1)
            self.pad.configs[0][5] = bytes(config.blob)
            decoded = vader5.snapshot(self.pad, expected_uid=self.pad.uid)["blocks"]["mapping"]["decoded"]
            self.assertNotIn("activation_warnings", decoded)
            self.assertIn("Layer 1 C", decoded["playback_warnings"][0])
            self.assertNotIn("playback_warnings", inspection.describe(config.blob))
            stored = vader5.read_config(self.pad, expected_uid=self.pad.uid)
            copy = backup.unpack_config(backup.pack_config(stored))
            self.assertEqual(copy.blocks(), stored.blocks())
            edit = {"source": "c", "layer": 1, "activators": actions[:1]}
            repaired = gpa6_edit.edited(copy, {"bindings": [edit, dict(edit, layer=0)]})
            self.assertNotIn("playback_warnings", repaired.describe_mapping())
            with self.assertRaisesRegex(ValueError, "only one"):
                gpa6_edit.edited(repaired, {"bindings": [dict(edit, activators=actions)]})
            cleared = gpa6_edit.edited(copy, {"bindings": [dict(edit, activators=None)]})
            self.assertIsNone(cleared.mapping.activators("c", layer=1))

    def test_held_and_pulse_chords_and_distinct_timed_actions_are_permitted(self):
        current = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        for kinds in (("simple",) * 2, ("pulse_press",) * 2, ("pulse_release",) * 2,
                      ("toggle", "timing_single", "timing_double", "timing_long")):
            actions = [{"type": kind, "target": key} for kind, key in zip(kinds, "abxy")]
            edited = gpa6_edit.edited(current, {"bindings": [{"source": "c", "activators": actions}]})
            self.assertEqual([a["type"] for a in edited.mapping.activators("c")], list(kinds))
            self.assertNotIn("playback_warnings", edited.describe_mapping())

    def test_fixed_long_press_preserves_the_stored_header_while_double_press_is_editable(self):
        self.pad.configs[0][5] = xmul.timing(self.pad.ram(5), long_ms=725)
        current = vader5.read_config(self.pad, expected_uid=self.pad.uid)
        with self.assertRaisesRegex(ValueError, "300 ms"):
            gpa6_edit.edited(current, {"timing": {"long_ms": 120, "double_ms": 89}})
        edited = gpa6_edit.edited(current, {"timing": {"double_ms": 89}})
        decoded = edited.describe_mapping()
        self.assertEqual(decoded["long_press_ms"], 725)
        self.assertEqual(decoded["effective_long_press_ms"], 300)
        self.assertEqual(decoded["double_press_ms"], 89)

    def test_cli_mixed_bus_requires_explicit_selection_and_never_replaces(self):
        with tempfile.TemporaryDirectory() as directory:
            bus = Path(directory) / "bus.json"
            bus.write_text(json.dumps({"hide_real": True, "devices": [
                {"code": "k5"}, {"code": "f5"}, {"code": "k6"}, {"code": "f5", "dialect": "gpa6"}]}))
            target = Path(directory) / "snapshot.json"
            def capture(*args):
                return subprocess.run([sys.executable, Path(__file__).resolve().parents[1] / "tools/flydigi-devices",
                                       "vader5-snapshot", target, *args], text=True, capture_output=True,
                                      env={**os.environ, "FLYDIGI_MOCK_BUS": str(bus)})
            self.assertNotEqual(capture().returncode, 0)
            for path in ("mock:pad0", "mock:pad1", "mock:pad2", "uid:0000"):
                self.assertNotEqual(capture("--device", path).returncode, 0)
                self.assertFalse(target.exists())
            uid = f"{4:026x}000000"
            result = capture("--device", f"uid:{uid}")
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(target.read_text())
            self.assertEqual(data["uid"], uid)
            self.assertTrue(data["mock"])
            self.assertNotEqual(capture("--device", "mock:pad3").returncode, 0)
            self.assertEqual(json.loads(target.read_text()), data)


class MacroTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakePad(device_type=130)
        # Synthetic 7.1.5.4 recording. The recorder reserves 288 bytes per
        # body and copies the penultimate event over the final release.
        store = bytearray(83 * 20)
        store[:8] = bytes.fromhex("00 01 02 00 00 00 48 00")
        for start, key in ((24, 18), (312, 16)):
            store[start:start + 6] = bytes([key, 4, 0, 1, 100, 0])
            store[start + 12:start + 19] = f"Macro{key}".encode()
            store[start + 32:start + 48] = bytes.fromhex(
                "00 00 04 01  4f 00 04 00  79 00 05 01  ad 00 05 01")
        store[-4:] = b"tail"  # outside the firmware's 1,656-byte buffer
        self.pad.macro_blobs[2] = store
        self.pad.blobs[2][67:70] = b"\x20\0\0"  # explicit M1 binding
        self.pad.blobs[2][73:76] = b"\x07\0\0"  # unrelated M3 -> X

    def read(self):
        config = transfers.select_and_read(self.pad, 2)
        return legacy.unpack_config(legacy.pack_config(config), 2)

    def test_raw_restore_refuses_other_profile_format_before_writing(self):
        apex = FakePad()
        old = transfers.select_and_read(apex, 2)
        vader = legacy.MappingConfig(self.pad.blobs[2], 2)
        with patch.object(apex, "send", wraps=apex.send) as send:
            with self.assertRaisesRegex(profile_write.ProfileWriteRefused, "different format"):
                profile_write.write_profile(
                    apex, 2, vader, old, code="k5", save=True, expected_active=2)
            send.assert_not_called()

    def test_factory_reset_clears_the_separate_store_even_on_a_v31_slot(self):
        self.pad.blobs[2][:2] = b"\x01\x03"
        other = self.pad.macro_blobs[2].copy()
        self.pad.macro_blobs[1] = other.copy()
        self.assertIsNone(self.read().macro_store)

        restored, saved = transfers.reset_config(self.pad, 2, factory=factory_config, expected_uid=self.pad.uid)
        self.assertTrue(saved)
        self.assertEqual(restored.proto_version, legacy.PROTO_V32)
        self.assertIsNotNone(restored.macro_store)
        self.assertEqual(self.pad.saved_macros[2], restored.macro_store.blob)
        self.assertEqual(self.pad.saved_macros[2][-4:], b"tail")
        self.assertNotIn(1, self.pad.saved_macros)
        self.assertEqual(self.pad.macro_blobs[1], other)
        self.assertEqual(self.read().macros(), [])

    def test_factory_reset_aborts_before_writing_if_the_separate_read_fails(self):
        self.pad.blobs[2][:2] = b"\x01\x03"
        with patch.object(self.pad, "_read_macros", return_value=[]):
            with self.assertRaises(blobs.ProtocolError):
                transfers.reset_config(self.pad, 2, factory=factory_config, expected_uid=self.pad.uid)
        self.assertEqual(self.pad.packets_received, 0)
        self.assertFalse(self.pad.saved)

    def test_onboard_recording_survives_the_desktop_boundary(self):
        profile = self.read()
        self.assertEqual(len(profile.blob), 840)
        self.assertEqual(profile.macro_page, self.pad.macro_blobs[2])
        self.assertEqual(profile.mapping("m1")[0], "macro")
        self.assertEqual(profile.mapping("c")[0], "macro")  # recorder left 0xff
        self.assertEqual(profile.blob[61], 0xff)
        self.assertEqual([m["key"] for m in profile.macros()], ["m1", "c"])
        self.assertEqual(profile.macro("m1"), {
            "key": "m1", "name": "Macro18", "type": 1, "interval": 100,
            "steps": [{"delay": 0, "key": "a", "event": 1},
                      {"delay": 79, "key": "a", "event": 0},
                      {"delay": 42, "key": "b", "event": 1},
                      {"delay": 52, "key": "b", "event": 1}]})
        profile.set_mapping("c", "y")
        self.assertIsNone(profile.macro("c"))
        self.assertEqual(profile.mapping("c")[0], "y")
        self.assertIsNotNone(profile.macro("m1"))

    def test_editor_save_and_fresh_read(self):
        before = self.read()
        edited = before.copy()
        edited.set_macro("m2", [{"delay": 1, "key": "x", "event": 1},
                                {"delay": 7, "key": "x", "event": 0}],
                         macro_type=2, interval=3003, name="Test")
        with patch.object(self.pad, "send", wraps=self.pad.send) as send:
            result = profile_write.write_profile(
                self.pad, 2, edited, before, code="f5", save=True, expected_active=2)
        commands = [c.args[0][3] for c in send.call_args_list]
        self.assertEqual([cmd for cmd in commands if cmd in (163, 172)], [163, 172] * 3)
        # A low-level write also verifies model and UID before staging.
        self.assertIn(1, commands)
        self.assertIn(4, commands)
        frames = [c.args[0] for c in send.call_args_list if c.args[0][3] not in (1, 4, 161, 163, 172)]
        self.assertTrue(result.saved)
        self.assertEqual([f[3] for f in frames], [164, 165, 173, 174, 173, 174, 174, 166])
        self.assertEqual(frames[2][5:9], bytes([2, 0, 1, 20]))
        self.assertEqual(frames[4][5:9], bytes([2, 30, 2, 20]))
        self.assertEqual([f[5] for f in frames if f[3] == 174], [0, 0, 1])
        saved = self.pad.saved_macros[2]
        self.assertEqual(len(saved), 1660)
        self.assertEqual(saved[24:600], before.macro_page[24:600])
        self.assertEqual(saved[-4:], b"tail")
        self.assertEqual(saved[8:10], b"\x90\0")
        self.assertEqual(saved[600:606], bytes.fromhex("13 02 00 02 bb 0b"))
        self.assertEqual(saved[632:640], bytes.fromhex("01 00 07 01 08 00 07 00"))
        self.assertEqual(self.pad.saved[2][70:73], b"\x20\0\0")
        self.assertEqual(self.pad.saved[2][73:76], b"\x07\0\0")
        self.assertEqual(self.pad.saved[2][:70], before.blob[:70])
        self.assertNotEqual(before.data_version, result.data_version)
        before.data_version = result.data_version
        self.assertEqual(self.pad.saved[2][73:], before.blob[73:])
        self.assertEqual(self.read().macros(), before.macros() + [edited.macro("m2")])

    def test_replacing_first_recording_keeps_three_distinct_offsets(self):
        # Re-recording the first of three on 7.1.5.4 itself left two
        # offsets pointing at the same body. Host edits must keep all three.
        store = self.pad.macro_blobs[2]
        store[2:10] = bytes.fromhex("03 00 00 00 48 00 90 00")
        store[600:888] = store[312:600]
        store[600] = 19
        store[612:619] = b"Macro19"
        before = self.read()
        edited = before.copy()
        steps = edited.macro("m1")["steps"]
        steps[1]["delay"] = 83
        edited.set_macro("m1", steps, macro_type=3, interval=17, name="Edited")
        result = profile_write.write_profile(
            self.pad, 2, edited, before, code="f5", save=True, expected_active=2)
        self.assertTrue(result.saved)
        after = self.read()
        before.data_version = result.data_version
        self.assertEqual(after.blob, before.blob)
        self.assertEqual(after.macro_page[312:], before.macro_page[312:])
        self.assertEqual(after.macro_page[4:10], bytes.fromhex("00 00 48 00 90 00"))
        self.assertEqual(after.macros(), [edited.macro("m1"), before.macro("c"), before.macro("m2")])
        self.assertEqual(after.macro_page[56:72], bytes.fromhex(
            "00 00 04 01  53 00 04 00  7d 00 05 01  b1 00 05 01"))

    def test_sdk_sized_backup_stays_aligned_on_edit(self):
        self.pad.macro_blobs[2] = self.pad.macro_blobs[2][:1620]
        profile = self.read()
        self.assertEqual(len(profile.blob), 840)
        self.assertEqual(profile.macro("c")["interval"], 100)
        profile.clear_macro("c")
        self.assertEqual(len(legacy.pack_config(profile)), 2460)
        self.assertEqual(profile.macro("m1")["name"], "Macro18")

    def test_apply_stages_without_saving_or_switching(self):
        before = self.read()
        edited = before.copy()
        edited.clear_macro("c")
        self.pad.active = 1
        with self.assertRaises(profile_write.ProfileWriteRefused):
            profile_write.write_profile(
                self.pad, 2, edited, before, code="f5", save=False, expected_active=1)
        self.assertEqual(self.pad.packets_received, 0)
        self.assertEqual(self.pad.active, 1)
        transfers.select_and_read_macros(self.pad, 2)
        self.assertEqual(self.pad.active, 2)
        result = profile_write.write_profile(
            self.pad, 2, edited, before, code="f5", save=False, expected_active=2)
        self.assertFalse(result.saved or result.macro_reapplied or self.pad.saved_macros)
        self.assertEqual(self.read().macros(), edited.macros())

    def test_external_recording_with_unchanged_tag_blocks_save(self):
        before = self.read()
        edited = before.copy()
        edited.title = "Edited"
        self.pad.macro_blobs[2][56] = 9
        with self.assertRaisesRegex(profile_write.ProfileWriteRefused, "changed on the pad"):
            profile_write.write_profile(
                self.pad, 2, edited, before, code="f5", save=True, expected_active=2)
        self.assertEqual(self.pad.packets_received, 0)
        self.assertFalse(self.pad.saved)
        self.assertEqual(self.pad.macro_blobs[2][56], 9)

    def test_tail_change_is_not_a_recording_or_a_write(self):
        before = self.read()
        self.pad.macro_blobs[2][-4:] = b"next"
        result = profile_write.write_profile(
            self.pad, 2, before.copy(), before, code="f5", save=True, expected_active=2)
        self.assertEqual(result.packets, 0)
        self.assertEqual(self.pad.saved_macros[2][-4:], b"next")

    def test_save_after_switch_away_and_back_detects_lost_apply(self):
        before = self.read()
        edited = before.copy()
        edited.clear_macro("c")
        profile_write.write_profile(
            self.pad, 2, edited, before, code="f5", save=False, expected_active=2)
        transfers.apply_config(self.pad, 3)
        transfers.apply_config(self.pad, 2)
        with self.assertRaisesRegex(profile_write.ProfileWriteRefused, "changed on the pad"):
            profile_write.write_profile(
                self.pad, 2, edited.copy(), edited, code="f5", save=True, expected_active=2)
        self.assertFalse(self.pad.saved)
        self.assertEqual(self.read().macro_page, before.macro_page)

    def test_ack_without_the_requested_bytes_never_reaches_save(self):
        before = self.read()
        edited = before.copy()
        edited.title = "Edited"
        with patch.object(self.pad, "_write_pack", return_value=[self.pad._ack(165)]):
            with self.assertRaisesRegex(profile_write.ProfileWriteRefused, "readback"):
                profile_write.write_profile(
                    self.pad, 2, edited, before, code="f5", save=True, expected_active=2)
        self.assertFalse(self.pad.saved)

    def test_wrong_bank_and_inactive_inline_profile_are_refused(self):
        self.pad.blobs[2][:2] = b"\x01\x03"
        before = self.read()
        edited = before.copy()
        edited.title = "Edited"
        for slot, active in ((6, 2), (2, 1)):
            self.pad.active = active
            with self.assertRaises(profile_write.ProfileWriteRefused):
                profile_write.write_profile(
                    self.pad, slot, edited, before, code="f5", save=False, expected_active=active)
            self.assertEqual(self.pad.active, active)
            self.assertEqual(self.pad.packets_received, 0)

    def test_wrong_ack_does_not_commit_a_partial_store(self):
        before = self.read()
        edited = before.copy()
        edited.clear_macro("c")
        with patch.object(self.pad, "_write_macros_pack",
                          return_value=[self.pad._ack(174, b"\1")]):
            with self.assertRaisesRegex(blobs.ProtocolError, "packet 0"):
                profile_write.write_profile(
                    self.pad, 2, edited, before, code="f5", save=True, expected_active=2)
        self.assertFalse(self.pad.saved)

    def test_read_refuses_other_slots_and_incomplete_transfers(self):
        packets = self.pad._read_macros([2, 20])
        with patch.object(self.pad, "send", return_value=packets):
            with self.assertRaises(blobs.ProtocolError):
                transfers.select_and_read_macros(self.pad, 1, retries=1)
            # The Switch bank can report slot 6 for logical slot 2, but
            # mixing fragments from the two banks would corrupt the store.
            last = packets[-1]
            packets[-1] = last[:6] + b"\x06" + last[7:]
            with self.assertRaises(blobs.ProtocolError):
                transfers.select_and_read_macros(self.pad, 2, retries=1)
            packets.pop()
            with self.assertRaises(blobs.ProtocolError):
                transfers.select_and_read_macros(self.pad, 2, retries=1)
        self.pad.macro_blobs[2] = bytearray(82 * 20)
        with self.assertRaisesRegex(blobs.ProtocolError, "macro store size"):
            self.read()

    def test_firmware_playback_bounds_and_opaque_sibling(self):
        # A stick-direction event cannot be created in the button editor.
        self.pad.macro_blobs[2][346:348] = b"\xa1\x02"
        profile = self.read()
        before = profile.macro_page
        tap = [{"key": "x", "delay": 1, "event": event} for event in (1, 0)]
        with self.assertRaisesRegex(ValueError, "64 steps"):
            profile.set_macro("m2", tap * 33)
        with self.assertRaisesRegex(ValueError, "repeat gap"):
            profile.set_macro("m2", tap, macro_type=3, interval=65534)
        self.assertEqual(profile.macro_page, before)
        profile.set_macro("m2", tap * 32)
        self.assertEqual(profile.macro_page[312:600], before[312:600])
        self.assertEqual(len(profile.macro("m2")["steps"]), 64)


DESCRIPTOR = bytes.fromhex("06 a0 ff 09 01 a1 01 75 08 95 20 91 02 81 02 c0")
INFO = bytes.fromhex("5a a5 01 01 00 82 02 00 00 00 00 05 45 01 00 71 44 04 67").ljust(31, b"\0") + b"\x27"
UID = bytes(range(13))


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.path = stack.enter_context(tempfile.NamedTemporaryFile()).name
        self.drop_next = 0
        self.frames = []
        self.pending = deque()
        stack.enter_context(patch.object(device, "hid_ids", return_value=(device.VID, 0x2401)))
        stack.enter_context(patch.object(device, "hid_name", return_value="Flydigi Vader 5 Pro"))
        stack.enter_context(patch.object(device, "open", create=True,
                                         side_effect=lambda *args: BytesIO(DESCRIPTOR)))
        stack.enter_context(patch.object(device.os, "write", side_effect=self.write))
        stack.enter_context(patch.object(device.os, "read", side_effect=lambda *_: self.pending.popleft()))
        stack.enter_context(patch.object(device.select, "select", side_effect=self.ready))

    def ready(self, readers, writers, errors, timeout):
        if not self.pending and timeout:
            time.sleep(timeout)
        return (readers if self.pending else []), [], []

    def write(self, fd, frame):
        previous = self.frames[-1] if self.frames else None
        self.frames.append(frame)
        self.assertEqual(len(frame), 32)
        self.assertEqual(frame[:3], b"\x00\x5a\xa5")
        end = 3 + frame[4]
        cmd = frame[3]
        # 171's length and checksum both exclude the destination slot.
        checksum_index = end + 1 if cmd == layout.CMD_SAVE_SWITCH else end
        self.assertEqual(frame[checksum_index], sum(frame[3:end]) & 255)
        if self.drop_next:
            self.drop_next -= 1
            return len(frame)
        if previous == frame and cmd == device.CMD_GET_INFO:
            return len(frame)  # firmware remembers the last read across opens
        if cmd == device.CMD_GET_INFO:
            self.pending.append(INFO)
        else:
            body = {identity.CMD_READ_UID: UID, identity.CMD_READ_NICKNAME: b"Desk"}.get(cmd, b"")
            self.pending.append((bytes((0x5a, 0xa5, cmd, 1, 0)) + body).ljust(32, b"\0"))
        return len(frame)

    def test_unlisted_edition_on_2401_needs_matching_protocol_and_firmware(self):
        def answer(fd, frame):
            if len(frame) == 33:
                self.pending.extend(pad.send(frame))
            elif legacy_reply and frame[3] == 1:
                reply = bytearray(INFO)
                reply[5] = 201
                reply[31] = sum(reply[2:31]) & 255
                self.pending.append(bytes(reply))
            return len(frame)

        for legacy_reply in (True, False):
            pad = FakeVader5(device_type=201)
            with self.subTest(legacy=legacy_reply), patch.object(device.os, "write", side_effect=answer), \
                    patch.object(device.fcntl, "ioctl", return_value=struct.pack("=IHH", 3, device.VID, 0x2401)), \
                    device.Controller(self.path) as ctrl:
                found = identity.identify(ctrl, wait=0.01)
                self.assertEqual(found["code"], "f5")
                self.assertEqual(found["device_type"], 201)
                self.assertEqual(found["dialect"], "legacy" if legacy_reply else "gpa6")
                self.assertIn("Vader 5 Pro", found["name"])
                if legacy_reply:
                    self.assertEqual(identity.require(ctrl)["firmware"], "7.1.4.4")
                else:
                    self.assertEqual(gpa6_capture.qualify(ctrl, Driver.VADER5).uid, pad.uid)
                    pad.main_firmware = 0x7229
                    with self.assertRaises(identity.WrongDevice):
                        gpa6_capture.qualify(ctrl, Driver.VADER5)

    def test_device_registry_and_reopened_receiver(self):
        for deep in (False, False, True):
            entry = registry.probe(self.path, registry.KIND_PAD, deep=deep)
            self.assertIsNone(entry["error"])
            self.assertEqual((entry["code"], entry["firmware"], entry["battery"]), ("f5", "7.1.4.4", 5))
            self.assertTrue(entry["supported"])
        self.assertEqual((entry["nickname"], entry["uid"]), ("Desk", UID.hex()))
        self.assertEqual([frame[3] for frame in self.frames[:4]], [1, 1, 16, 1])

    def test_gpa6_only_receiver_reports_firmware_without_opening_a_profile(self):
        reply = bytearray(INFO)
        reply[15:17] = bytes.fromhex("72 28")
        reply[31] = sum(reply[2:31]) & 255

        def gpa6_only(fd, frame):
            self.frames.append(frame)
            if frame == b"\0" + gpa6.frame(1):
                self.pending.append(bytes(reply))
            return len(frame)

        with patch.object(device.os, "write", side_effect=gpa6_only):
            entry = registry.probe(self.path, registry.KIND_PAD, deep=True)
            self.assertEqual((entry["code"], entry["firmware"]), ("f5", "7.2.2.8"))
            self.assertIn("GPA6", entry["error"])
            self.assertFalse(entry["supported"])
            with device.Controller(self.path) as ctrl:
                with self.assertRaisesRegex(identity.WrongDevice, "7.2.2.8"):
                    identity.require(ctrl, wait=0.01)
                self.assertEqual(ctrl.dialect, "gpa6")
                with self.assertRaises(gpa6.ProtocolError):
                    ctrl.send(blobs.build(175), wait=0)
        self.assertEqual([frame for frame in self.frames if len(frame) == 33],
                         [b"\0" + gpa6.frame(1)] * 2)
        self.assertTrue(all(frame[3] in (1, 16) for frame in self.frames))

    def test_gpa6_driver_refuses_a_legacy_handle_without_probing(self):
        with device.Controller(self.path) as ctrl, self.assertRaises(identity.WrongDevice):
            gpa6_capture.qualify(ctrl, Driver.VADER5)
        self.assertFalse(self.frames)

    def test_gpa6_reads_use_native_unnumbered_frames_without_legacy_probes(self):
        pad = FakeVader5()

        def gpa6_only(fd, frame):
            self.frames.append(frame)
            if len(frame) == 33:
                self.pending.extend(pad.send(frame))
            return len(frame)

        with patch.object(device.os, "write", side_effect=gpa6_only), bus.open_gpa6_pad(self.path) as ctrl:
            reader = gpa6_capture.qualify(ctrl, Driver.VADER5)
            self.assertEqual((reader.uid, reader.versions), (pad.uid, pad.versions))
            self.assertEqual([frame[3] for frame in self.frames], [1, 4, 7])
            data = vader5.snapshot(ctrl, expected_uid=pad.uid)
            self.assertEqual(ctrl.dialect, "gpa6")
            self.assertEqual(ctrl.report_layout, gpa6.ReportLayout(0, 32, (0,)))
            with patch.object(pad, "main_firmware", 0x7229), self.assertRaises(identity.WrongDevice):
                gpa6_capture.qualify(ctrl, Driver.VADER5)
            self.assertEqual(self.frames[-1][3], 1)
        self.assertEqual(data["blocks"]["mapping"]["data_hex"], pad.ram(5).hex())
        self.assertEqual({cmd for cmd, _ in pad.history}, {1, 4, 7, 0xa1, 0xa3})
        self.assertTrue(all(len(frame) == 33 for frame in self.frames))

    def test_gpa6_write_and_switch_stay_on_native_frames(self):
        pad = FakeVader5()
        def gpa6_only(fd, frame):
            self.frames.append(frame)
            self.pending.extend(pad.send(frame))
            return len(frame)

        with tempfile.TemporaryDirectory() as directory, bus.open_gpa6_pad(self.path) as ctrl, \
                patch.object(device.os, "write", side_effect=gpa6_only):
            before = vader5.read_config(ctrl, expected_uid=pad.uid)
            wanted = before.copy()
            wanted.set_vibration("grips", level=3)
            wanted.set_vibration("left", enabled=False)
            result = vader5.write_config(ctrl, wanted, expected_uid=pad.uid, expected_slot=0,
                expected_config=before, publish_recovery=partial(backup.publish_recovery, Path(directory) / "backup.json"), save=True)
            selected = vader5.Gpa6Vader5(ctrl, pad.uid).switch(
                1, expected_config=result.freeze(), publish_recovery=partial(backup.publish_recovery, Path(directory) / "switch.json"))
            self.assertEqual(selected.cfg_id, 1)
            self.assertEqual(ctrl.dialect, "gpa6")
            self.assertEqual(result.blocks(), wanted.blocks())
            self.assertFalse(result.source["mock"])
        self.assertTrue(all(len(frame) == 33 and frame[:3] == b"\0\x5a\xa5" for frame in self.frames))
        self.assertEqual({frame[3] for frame in self.frames}, {1, 4, 7, 0xa1, 0xa2, 0xa3, 0xa4, 0x53, 0xa7})

    def test_lost_ack_never_repeats_a_setting_restart_selection_or_flash_command(self):
        operations = (
            (19, settings.set_feature, (1, True)),
            (20, settings.set_report_rate, (1,)),
            (21, settings.set_precision, (1,)),
            (22, settings.set_sensitivity, (1,)),
            (23, settings.set_sleep_minutes, (15,)),
            (29, settings.restart, ()),
            (162, transfers.apply_config, (1,)),
            (166, transfers.save_config, (123,)),
            (171, transfers.save_switch_config, (5, 123)),
            (175, transfers.reset_all_configs, ()),
        )
        with device.Controller(self.path) as ctrl:
            for cmd, operation, args in operations:
                with self.subTest(cmd=cmd):
                    self.frames.clear()
                    self.drop_next = 3
                    self.assertFalse(operation(ctrl, *args, wait=0.005))
                    self.assertEqual([frame[3] for frame in self.frames], [cmd])

    def test_other_commands_including_unknown_commands_default_to_one_attempt(self):
        with device.Controller(self.path) as ctrl:
            for cmd in (17, 24, 81, 82, 254):
                with self.subTest(cmd=cmd):
                    self.frames.clear()
                    self.drop_next = 3
                    self.assertFalse(ctrl.send(blobs.build(cmd), wait=0.005, until=blobs.answers(cmd)))
                    self.assertEqual([frame[3] for frame in self.frames], [cmd])

    def test_retry_uses_a_separator_only_for_receiver_reads(self):
        reads = (1, 2, 3, 4, 16, 161, 163, 167, 172)
        indexed = (164, 165, 168, 169, 173, 174)
        with device.Controller(self.path) as ctrl:
            for cmd in (*reads, *indexed):
                with self.subTest(cmd=cmd):
                    self.frames.clear()
                    self.drop_next = 1
                    self.assertTrue(ctrl.send(blobs.build(cmd), wait=0.005, until=blobs.answers(cmd)))
                    separator = [1 if cmd == 16 else 16] if cmd in reads else []
                    self.assertEqual([frame[3] for frame in self.frames], [cmd, *separator, cmd])

    def test_writes_retain_legacy_bytes_and_retry_only_missing_acks(self):
        with device.Controller(self.path) as ctrl:
            self.assertEqual(ctrl.dialect, "legacy")
            packet = blobs.build(layout.CMD_WRITE_MACROS_PACK, bytes([1]) + bytes(range(20)))
            self.drop_next = 1
            self.assertTrue(ctrl.send(packet, wait=0.01, until=blobs.answers(packet[3])))
            self.assertEqual(self.frames, [b"\0" + packet[1:]] * 2)
            self.frames.clear()
            self.drop_next = 3
            self.assertFalse(ctrl.send(packet, wait=0.01, until=blobs.answers(packet[3])))
            self.assertEqual(len(self.frames), 3)
            ctrl.send(packet, wait=0)
            self.assertEqual(len(self.frames), 4)

    def test_shared_pid_and_report_shape(self):
        with patch.object(device, "hid_name", return_value="Flydigi APEX6"), device.Controller(self.path) as ctrl:
            self.assertEqual(ctrl.dialect, "gpa6")
        for extra in ("95 40", "85 04"):
            desc = DESCRIPTOR[:-3] + bytes.fromhex(extra) + DESCRIPTOR[-3:]
            with patch.object(device, "open", create=True, side_effect=lambda *args: BytesIO(desc)), self.assertRaises(gpa6.ProtocolError):
                device.Controller(self.path)


if __name__ == "__main__":
    unittest.main()
