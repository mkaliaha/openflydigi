#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""XMUL firmware selection, Flydigi encoder vectors and profile transactions."""
from contextlib import redirect_stdout, redirect_stderr
from itertools import product
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.apex6_cli import invoke, set_field
from flydigi import gpa6
from flydigi.codecs.gpa6 import blocks as gpa6_blocks
from flydigi.drivers import apex_profiles, feedback as feedback_driver
from flydigi.storage import apex6 as packages
from flydigi.codecs.gpa6 import inspection, layout, migration, profile
from flydigi.domain import controls
from flydigi.mock.apex6 import FakeApex6, build_pad

VECTORS = json.loads((ROOT / "tests/fixtures/apex6-mapping-110.json").read_text())
CURVE = dict(start=(3, 4), end=(241, 236), points=[(60, 40), (195, 200)])
SLOTS = [dict(button="lt", activation="hold"), dict(button="rt", activation="toggle")]


def vector(name):
    return gpa6_blocks.wrap_blob(bytes.fromhex(VECTORS[name]))


def pad_for(protocol):
    pad = FakeApex6(versions=(25 if protocol == 110 else 22, protocol, 10))
    if protocol == 18:
        data = bytearray(gpa6_blocks.unwrap_blob(pad.ram(5), b"XMUL"))
        data[4] = 8
        blob = gpa6_blocks.wrap_blob(data)
    else:
        blob = vector("legacy")
    pad.configs[0][5] = pad.stored_configs[0][5] = blob
    return pad


def run_cli(pad, *args):

    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        status = invoke(pad, *args)
    assert status == 0, out.getvalue()
    return out.getvalue().strip() if args[-1] == "save" else json.loads(out.getvalue())


class CodecTests(unittest.TestCase):
    def test_edit_matches_complete_independent_vendor_profiles(self):
        c = migration.mapping_feature_config(vector("legacy"), 110)
        self.assertEqual(bytes(c.blob), vector("base"))
        c.set_zone_suspend("trigger", "left", True)
        c.set_motion_mapping("stick_mouse", dict(source="left_stick", suspend_native_output=True))
        c.set_motion_mapping("tilt_stick", dict(axis_y="acc_z", output="right_joystick", activation_slots=[],
                                                curve=dict(start=(0, 0), end=(255, 255))))
        self.assertEqual(bytes(c.blob), vector("simple"))
        c.set_motion_mapping("tilt_stick", dict(axis_x="acc_z", axis_y="acc_x", output="left_joystick",
                             invert_x=True, invert_y=True, activation_slots=SLOTS, curve=CURVE))
        c.set_motion_mapping("stick_mouse", dict(source="right_stick", suspend_native_output=False, curve=CURVE))
        self.assertEqual(bytes(c.blob), vector("rich"))
        decoded = inspection.describe(c.blob)
        self.assertEqual(decoded["tilt_stick"]["activation_slots"], SLOTS)
        self.assertEqual(decoded["stick_mouse"]["curve"], CURVE)
        c.set_motion_mapping("tilt_stick", None)
        c.set_zone_suspend("trigger", "left", None)
        c.set_motion_mapping("stick_mouse", None)
        self.assertEqual(bytes(c.blob), vector("base"))

    def test_zone_masks_and_layers_remain_independent(self):
        c = profile.MappingConfig(vector("base"))
        c.ensure_layer(3)
        self.assertEqual(c.layer_ids(), [0, 1, 2, 3])
        for i, key in enumerate(layout.ZONE_CONTROLS):
            c.set_zone_suspend(*key.split("_"), bool(i % 2), layer=3)
        c.set_zone_suspend("stick", "right", True, layer=0)
        self.assertIn(bytes([35, 3, 0, 8, 8, 35, 3, 3, 15, 10]), c.blob)
        c.set_zone_suspend("stick", "left", None, layer=3)
        self.assertEqual(c.mapping_features()["zone_suspend"], {0: {"stick_right": True}, 3: {
            "trigger_left": False, "trigger_right": True, "stick_right": True}})
        self.assertEqual(c.trigger_zones("left")[0]["start"], 20)

    def test_new_tail_metadata_and_unknown_legacy_extensions(self):
        body = bytes.fromhex(VECTORS["legacy"]).removesuffix(b"\x20\x07\x05Codec\0\xff\0")
        for tail in (b"", b"\xff\0", b"\xe8\x03xyz\xff\0"):
            old = gpa6_blocks.wrap_blob(body + tail)
            self.assertEqual(migration.mapping_for_write(old, 19), old)
            new = gpa6_blocks.unwrap_blob(migration.mapping_for_write(old, 110), b"XMUL")
            self.assertEqual(new, body[:4] + b"\x0a" + body[5:] + tail[:-2] + b"\x20\x02\0\0\xff\0")
        for kind in (33, 34, 35):
            old = gpa6_blocks.wrap_blob(body + bytes([kind, 1, 0, 255, 0]))
            with self.assertRaisesRegex(ValueError, "newly assigned"):
                migration.mapping_for_write(old, 110)

    def test_tilt_preset_and_conflicting_gyro_selections(self):
        c = profile.MappingConfig(vector("base"))
        c.set_motion(target="right stick", keys="m1")
        before = bytes(c.blob)
        with self.assertRaisesRegex(ValueError, "existing gyro"):
            c.set_motion_mapping("tilt_stick", {})
        self.assertEqual(bytes(c.blob), before)
        c.set_motion(target="off")
        c.set_motion_mapping("tilt_stick", {})
        tilt = c.mapping_features()["tilt_stick"]
        self.assertNotIn("activation_slots", tilt)
        self.assertEqual((tilt["axis_x"], tilt["axis_y"], tilt["output"]), ("acc_x", "acc_z", "left_joystick"))
        self.assertEqual(tilt["curve"], dict(start=(13, 0), end=(135, 255), points=[]))
        with self.assertRaisesRegex(ValueError, "Turn off tilt"):
            c.set_motion(target="right stick")
        c.set_motion_mapping("tilt_stick", None)
        c.set_motion(target="right stick")
        self.assertEqual(c.motion()["keys"][0], "m1")

    def test_empty_vs_default_activation_and_opaque_bytes(self):
        data = bytes.fromhex(VECTORS["simple"])
        tilt = data.index(bytes([33, 18]))
        data = bytearray(data[:tilt] + b"\xe8\x03xyz" + data[tilt:])
        pos = tilt + 5 + 2
        data[pos + 9:pos + 13] = bytes([9, 8, 7, 6])  # inactive curve slots
        c = profile.MappingConfig(gpa6_blocks.wrap_blob(data))
        c.set_motion_mapping("tilt_stick", {"activation_slots": None})
        self.assertNotIn("activation_slots", c.mapping_features()["tilt_stick"])
        c.set_motion_mapping("tilt_stick", {"activation_slots": []})
        self.assertEqual(bytes(c.blob), gpa6_blocks.wrap_blob(data))
        c.set_motion_mapping("tilt_stick", {"invert_x": True})
        data[pos + 3] |= 1
        self.assertEqual(bytes(c.blob), gpa6_blocks.wrap_blob(data))

    def test_invalid_module_edits_and_malformed_records(self):
        c = profile.MappingConfig(vector("rich"))
        for changes in ({"axis_x": "imu_x"}, {"output": "mouse"}, {"invert_x": 2}, {"activation_slots": SLOTS * 2},
                        {"activation_slots": [{"activation": "toggle", "button": "home"}]},
                        {"curve": {"start": (241, 3)}}, {"curve": {"points": [(80, 90), (70, 95)]}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                c.set_motion_mapping("tilt_stick", changes)
            self.assertEqual(bytes(c.blob), vector("rich"))
        for record in (b"\x21\x01\x00", b"\x22\x01\xff", bytes([35, 3, 0, 16, 0]), bytes([35, 3, 0, 1, 2]),
                       bytes([35, 3, 1, 0, 0]), bytes([35, 3, 0, 1, 1]) * 2):
            with self.subTest(record=record), self.assertRaises(ValueError):
                profile.MappingConfig(bytes.fromhex(VECTORS["base"])[:-2] + record + b"\xff\0")

    def test_macro_names_and_steps_survive_migration(self):
        c = profile.MappingConfig(vector("legacy"))
        c.set_macro(2, [{"key": "a", "event": event, "delay": 12}
                        for event in (controls.MACRO_PRESS, controls.MACRO_RELEASE)], name="Burst")
        before = c.macros()
        current = migration.mapping_feature_config(c.blob, 110)
        self.assertEqual(current.macros(), before)
        current.set_macro(2, name="Tap")
        self.assertEqual(current.macros()[0]["name"], "Tap")
        self.assertEqual(current.macros()[0]["steps"], before[0]["steps"])

    def test_activation_checks_include_nested_outputs_and_turbo_limits(self):
        modifier = {"type": "btn_keyboard", "key_id": 255, "modifier": 2}
        for target in ("none", "right", "m2", "c", modifier, dict(modifier, modifier=0)):
            for kind in ("macro", "trigger", "stick"):
                with self.subTest(target=target, kind=kind):
                    c = profile.MappingConfig(vector("base"))
                    if kind == "macro":
                        c.set_macro(1, [dict(target=target, delay=1, event=e) for e in (1, 0)])
                    elif kind == "trigger":
                        c.set_trigger_zones("left", [dict(start=1, stop=2, target=target)])
                    else:
                        c.set_stick_zones("left", [dict(dir="up", start=1, stop=2, target=target)])
                    if target in ("none", "right", modifier):
                        self.assertEqual(migration.mapping_for_write(c.blob, 110), c.blob)
                    else:
                        with self.assertRaisesRegex(ValueError, "without a modifier|unsupported onboard output"):
                            migration.mapping_for_write(c.blob, 110)
        c = profile.MappingConfig(vector("legacy"))
        c.ensure_layer(1)
        for key, interval in (("x", 6553), ("x", 6554), ("none", 5), ("m3", 5)):
            turbo = dict(type="turbo_gamepad", button_id=key, turbo_interval_10ms=interval)
            c.set_activators("m3", [dict(type="simple", target=turbo)], layer=1)
            self.assertEqual(migration.mapping_for_write(c.blob, 19), c.blob)
            if (key, interval) == ("x", 6553):
                self.assertEqual(migration.mapping_for_write(c.blob, 110), migration.upgrade_to_110(c.blob))
            else:
                with self.assertRaisesRegex(ValueError, "Layer 1 m3"):
                    migration.mapping_for_write(c.blob, 110)

    def test_v110_rejects_bad_macro_counts_timestamps_and_zone_targets(self):
        base = bytes.fromhex(VECTORS["base"])
        for macros in ([bytes([0, 0, 0, 0, 0, 0])] * 2,
                       [bytes([i, 0, 0, 0, 0, 0]) for i in range(17)],
                       [bytes([0, 0, 0, 0, 33, 0]) + bytes(33 * 7)],
                       [bytes([0, 0, 0, 0, 2, 0]) + bytes(5) + b"\x02\0" + bytes(7)]):
            data = bytearray(base)
            struct.pack_into("<H", data, 32, len(macros))
            data[36:36] = b"".join(macros)
            with self.assertRaises(ValueError):
                profile.MappingConfig(data)
        for zone in ((20,20,0,1,0,0), (20,40,30,3,0,0), (20,40,20,1,0,0),
                     (20,40,10,1,0,0), (20,40,10,1,154,25), (20,40,2,6,0,0)):
            data = bytearray(base)
            data[38:44] = bytes(zone)
            with self.subTest(zone=zone), self.assertRaises(ValueError):
                profile.MappingConfig(data)

    def test_legacy_sparse_layers_keep_ids_and_nonlinear_zone_migration_is_refused(self):
        c = profile.MappingConfig(vector("legacy"))
        c.ensure_layer(3)
        c.set_activators("m1", [dict(type="simple", target="b")], layer=3)
        current = migration.mapping_feature_config(c.blob, 110)
        self.assertEqual(current.layer_ids(), [0, 1, 2, 3])
        self.assertEqual(current.activators("m1", layer=3), c.activators("m1", layer=3))
        self.assertIsNone(current.activators("m1", layer=1))
        c.set_response_curve("trigger", "left", end=(220, 255))
        with self.assertRaisesRegex(ValueError, "custom response"):
            migration.mapping_for_write(c.blob, 110)


class FirmwareTransactionTests(unittest.TestCase):
    def test_local_remap_during_staging_is_neither_committed_over_nor_rolled_back(self):
        for package in (False, True):
            for same in (False, True):
                with self.subTest(package=package, same=same):
                    pad = pad_for(110)
                    pad.main_firmware = 0x9086
                    pad.global_data[42] = 1
                    pad.configs[0][5] = vector("base")
                    pad.maps[0][1:5] = pad.maps[0][12:16] = b"\x02\x00\x40\x06"
                    current = apex_profiles.read_config(pad)
                    shortcut = profile.remap(pad.ram(5), "m1", "a")
                    wanted = current.copy()
                    wanted.mapping.blob[:] = shortcut if same else profile.remap(pad.ram(5), "m2", "x")
                    send = pad.send

                    def remap(report, **kwargs):
                        replies = send(report, **kwargs)
                        if report[3] == 0xa4 and report[5:8] == b"\x01\x00\x00":
                            pad.configs[0][5] = shortcut
                        return replies

                    with patch.object(pad, "send", remap), self.assertRaisesRegex(gpa6.ReloadRequired, "mapping changed"):
                        if package:
                            apex_profiles.write_config(pad, wanted, expected_config=current, save=True)
                        else:
                            apex_profiles.edit_ram(pad, 5, lambda _: wanted.mapping.blob, save=True)
                    self.assertEqual(pad.ram(5), shortcut)
                    self.assertEqual(pad.ram(6), current.motors.blob)
                    self.assertFalse(any(c in (0x53, 0xa7) or c == 0xa4 and d[0] == 2 for c, d in pad.history))
                    self.assertIsNone(pad.transfer)

    def test_mapping_queries_with_save_preserve_pro_profiles_without_editing(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        for original in (pad.ram(5), profile.remap(pad.ram(5), "m1", "m1")):
            pad.configs[0][5] = original
            for command in ("bind m1", "gyro", "macro 0", "tilt-stick", "stick-mouse",
                            "stick left", "trigger right", "trigger-zones left",
                            "stick-zones right", "zone-output trigger left"):
                with self.subTest(command=command, local_clear=original != vector("legacy")):
                    expected = run_cli(pad, *command.split())
                    pad.history.clear()
                    result = run_cli(pad, "--experimental", *command.split(), "--save")
                    self.assertEqual(result, expected)
                    self.assertEqual([cmd for cmd, _ in pad.history if cmd in (0xa4, 0xa7)], [0xa7])
                    self.assertEqual(pad.ram(5), original)
                    self.assertEqual(pad.stored_configs[0][5], original)
        with self.assertRaises(SystemExit):
            run_cli(pad, "bind", "m1", "--save")
        # A real mapping edit must still migrate the repaired profile.
        run_cli(pad, "--experimental", "bind", "m1", "--clear", "--save")
        self.assertEqual(gpa6_blocks.mapping_header(pad.stored_configs[0][5])["version"], "1.10")

    def test_missing_layer_never_commits_or_saves(self):
        for original in (vector("legacy"), vector("base")):
            pad = pad_for(110)
            pad.main_firmware = 0x9086
            pad.configs[0][5] = pad.stored_configs[0][5] = original
            for command in ("bind m1", "zone-output trigger left", "macro 1", "stick-zones right"):
                with self.subTest(command=command), self.assertRaisesRegex(ValueError, "layer does not exist"):
                    run_cli(pad, "--experimental", *command.split(), "--layer", "3", "--save")
                self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))
                self.assertEqual(pad.ram(5), original)
                self.assertEqual(pad.stored_configs[0][5], original)

    def test_light_validates_explicit_fields_and_inherits_first_colour_for_solid(self):
        pad = pad_for(110)
        run_cli(pad, "--experimental", "light", "--mode", "streaming")
        original = pad.ram(4)
        pad.history.clear()
        for options in ("--color 0030ff", "--mode solid --color 0000ff 00ff00",
                        "--mode solid --speed 5", "--mode off --brightness 50"):
            with self.subTest(options=options), self.assertRaises(ValueError):
                run_cli(pad, "--experimental", "light", *options.split(), "--save")
            self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))
            self.assertEqual(pad.ram(4), original)
        run_cli(pad, "--experimental", "light", "--mode", "gradient", "--color", "0000ff", "00ff00",
                "--brightness", "25", "--vibration", "on")
        solid = run_cli(pad, "--experimental", "light", "--mode", "solid")
        self.assertEqual(solid["base"]["config"], dict(color=dict(r=0, g=0, b=255), brightness=25))
        self.assertTrue(solid["vibration"])
        self.assertEqual(gpa6_blocks.lighting_config(pad.ram(4)), solid)

    def test_pro_save_and_recovery_keep_local_clear_on_its_working_layout(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        # Holding M1 + Turbo leaves this valid XMUL 1.9 self-binding.
        original = profile.remap(pad.ram(5), "m1", "m1")
        pad.configs[0][5] = original
        self.assertIn("save acknowledged", run_cli(pad, "--experimental", "save"))
        light = gpa6_blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 42, "speed": 50}}})
        apex_profiles.edit_ram(pad, 4, lambda _: light, save=True)
        feedback_driver.edit(pad, lambda cfg: cfg.set_vibration("left", enabled=True), save=True)
        self.assertEqual(pad.stored_configs[0][5], original)
        self.assertEqual(pad.ram(4), light)
        self.assertEqual(pad.ram(6)[1], 2)

        before = apex_profiles.read_config(pad)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "other.json"
            target = before.copy()
            target.mapping.blob[:] = vector("base")
            packages.export_config(path, target)
            args = ("--slot", "0", "--directory", directory, "--save")
            result = run_cli(pad, "--experimental", "restore", str(path), *args)
            self.assertEqual(pad.ram(5), vector("base"))
            recovery = Path(directory) / (result["recovery_ids"][0] + ".json")
            run_cli(pad, "--experimental", "restore", str(recovery), *args)
        self.assertEqual(apex_profiles.read_config(pad).blocks(), before.blocks())
        self.assertEqual(pad.stored_configs[0][5], original)
        # New mapping edits and 1.10 imports still require valid activation.
        with self.assertRaisesRegex(ValueError, "unsupported onboard output"):
            apex_profiles.edit_ram(pad, 5, lambda b: profile.remap(b, "m2", "x"))
        other_slot = before.copy()
        other_slot.source["slot"] = 1
        with self.assertRaisesRegex(ValueError, "unsupported onboard output"):
            apex_profiles.write_config(pad, other_slot, restore=True)
        target.mapping.blob[:] = migration.upgrade_to_110(original)
        with self.assertRaisesRegex(ValueError, "unsupported onboard output"):
            apex_profiles.write_config(pad, target, restore=True)

    def test_edit_curve_after_migrating_compatible_pro_zones(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        cmd = ("--experimental", "trigger", "left")
        original = profile.MappingConfig(pad.ram(5)).trigger_zones("left")
        self.assertEqual(original[0]["start"], 20)
        with self.assertRaisesRegex(ValueError, "never activates"):
            run_cli(pad, *cmd, "--curve-end", "255", "24")
        self.assertFalse(any(command in (0xa4, 0xa7) for command, _ in pad.history))
        result = run_cli(pad, *cmd, "--curve-start", "10", "0")
        self.assertEqual(result["curve"]["start"], [10, 0])
        self.assertEqual(gpa6_blocks.mapping_header(pad.ram(5))["version"], "1.10")
        self.assertEqual(profile.MappingConfig(pad.ram(5)).trigger_zones("left"), original)

    def test_pro_zone_limits_are_checked_before_writing_and_follow_firmware(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        trigger = ("--experimental", "trigger-zones", "left", "--zone", "5", "255", "a")
        stick = ("--experimental", "stick-zones", "right", "--zone", "down_right", "64", "255", "x")
        with self.assertRaisesRegex(ValueError, "held after release"):
            run_cli(pad, *trigger)
        with self.assertRaisesRegex(ValueError, "8 directions"):
            run_cli(pad, *stick)
        self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))
        result = run_cli(pad, *stick, "--mode", "8way")
        self.assertEqual(result["angle_mode"], "8way")
        with self.assertRaisesRegex(ValueError, "8 directions"):
            run_cli(pad, "--experimental", "stick-zones", "right", "--mode", "4way_overlap")
        pad.main_firmware = 0x9068
        self.assertEqual(run_cli(pad, *trigger)[0]["start"], 5)
        self.assertNotIn("playback_warnings", run_cli(pad, "profile"))
        pad.main_firmware = 0x9086
        self.assertIn("held after release", run_cli(pad, "profile")["playback_warnings"][0])

    def test_press_limits_follow_apex_firmware_and_preserve_the_stored_header(self):
        pad = pad_for(110)
        pad.main_firmware = 0x9086
        stored = profile.timing(pad.ram(5), long_ms=725)
        pad.configs[0][5] = stored
        with self.assertRaisesRegex(ValueError, "300 ms"):
            run_cli(pad, "--experimental", "timing", "--long-ms", "120")
        with self.assertRaisesRegex(ValueError, "only one Toggle"):
            run_cli(pad, "--experimental", "bind", "m1", "--action", "toggle", "a", "--action", "toggle", "b")
        self.assertEqual(pad.ram(5), stored)
        self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))
        result = run_cli(pad, "--experimental", "timing", "--double-ms", "150")
        self.assertEqual(result["long_press_ms"], 725)
        self.assertEqual(result["effective_long_press_ms"], 300)
        self.assertEqual(result["double_press_ms"], 150)
        for sku in (149, 150):
            pad.device_type, pad.main_firmware = sku, 0x9086
            self.assertEqual(run_cli(pad, "profile")["effective_long_press_ms"], 300)
            pad.main_firmware = 0x9068
            self.assertNotIn("effective_long_press_ms", run_cli(pad, "profile"))

    def test_apex_profile_edit_and_backup_keep_the_edition(self):
        builds = (("9.0.4.1", (22, 19, 10), "1.9"), ("9.0.6.8", (22, 19, 10), "1.9"),
                  ("9.0.8.6", (25, 110, 10), "1.10"))
        for sku, (firmware, versions, layout) in product((*gpa6.SKUS, 201), builds):
            with self.subTest(sku=sku, firmware=firmware):
                pad = build_pad("mock:pad0", 0, dict(code="k6", device_type=sku, firmware=firmware,
                                                       usb_product=0x2502))
                before = apex_profiles.read_config(pad, expected_uid=pad.uid)
                self.assertEqual(before.source.get("usb_product"), 0x2502 if sku == 201 else None)
                self.assertEqual(before.source["device_type"], sku)
                self.assertEqual(before.source["features_raw"], 0x9f if sku in (150, 152, 153, 157) else 0x1f)
                self.assertEqual(tuple(before.source["format_versions"]), versions)
                recovery = packages.unpack_backup(packages.pack_backup(before))
                self.assertEqual(recovery.source, before.source)
                run_cli(pad, "--experimental", "bind", "m1", "--action", "simple", "x", "--save")
                saved = apex_profiles.read_config(pad, expected_uid=pad.uid)
                self.assertEqual(saved.mapping.activators("m1")[0]["target"]["id"], "x")
                self.assertEqual(gpa6_blocks.mapping_header(pad.stored_configs[0][5])["version"], layout)
                portable = packages.unpack_config(packages.pack_config(saved))
                self.assertEqual(portable.source["device_type"], sku)
                self.assertEqual(portable.blocks(), saved.blocks())

    def test_read_export_save_and_followup_on_each_firmware(self):
        for version, stored in ((18, "1.8"), (19, "1.9"), (110, "1.10")):
            with self.subTest(version=version):
                pad = pad_for(version)
                before = pad.ram(5)
                package = apex_profiles.read_config(pad)
                self.assertEqual(bytes(packages.unpack_config(packages.pack_config(package)).mapping.blob), before)
                self.assertEqual(pad.ram(5), before)
                run_cli(pad, "--experimental", "save")
                self.assertEqual(gpa6_blocks.mapping_header(pad.stored_configs[0][5])["version"], stored)
                self.assertEqual(pad.stored_configs[0][5], vector("base") if version == 110 else before)
                updated = apex_profiles.edit_ram(pad, 5, lambda b: profile.timing(b, long_ms=724), save=True).data
                self.assertEqual(gpa6_blocks.mapping_header(updated)["version"], stored)
                self.assertEqual(gpa6_blocks.mapping_header(pad.stored_configs[0][5])["long_press_ms"], 724)

    def test_protocol_110_blocks_failed_activation_before_transfer_on_both_apex_models(self):
        for device_type in (149, 150):
            with self.subTest(device_type=device_type):
                pad = pad_for(110)
                pad.device_type = device_type
                with self.assertRaisesRegex(ValueError, "unsupported onboard output"):
                    run_cli(pad, "--experimental", "bind", "m1", "--action", "simple", "m6")
                current = profile.MappingConfig(pad.ram(5))
                current.set_activators("m2", [])
                pad.configs[0][5] = bytes(current.blob)
                for save in (lambda: run_cli(pad, "--experimental", "save"),
                             lambda: apex_profiles.edit_ram(pad, 4, bytes, save=True),
                             lambda: feedback_driver.edit(pad, lambda config: None, save=True)):
                    with self.assertRaisesRegex(ValueError, "empty override"):
                        save()
                self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))
                # Failed migration must still allow repairing the offending binding.
                run_cli(pad, "--experimental", "bind", "m2", "--action", "simple", "none", "--save")
                saved = profile.MappingConfig(pad.stored_configs[0][5])
                self.assertEqual(saved.activators("m2")[0]["target"]["id"], "none")

    def test_new_cli_features_gate_reads_writes_and_opt_in(self):
        for ver in (18, 19, 110):
            pad = pad_for(ver)
            initial = pad.ram(5)
            for args in (["tilt-stick", "on"], ["stick-mouse", "on"], ["zone-output", "trigger", "left", "keep"]):
                with self.assertRaises(SystemExit):
                    run_cli(pad, *args)
                if ver != 110:
                    with self.assertRaisesRegex(ValueError, "protocol 110"):
                        run_cli(pad, "--experimental", *args)
            if ver == 110:
                self.assertIsNone(run_cli(pad, "tilt-stick"))
            else:
                with self.assertRaisesRegex(ValueError, "protocol 110"):
                    run_cli(pad, "tilt-stick")
            self.assertEqual(pad.ram(5), initial)
            self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))

    def test_cli_writes_and_reads_each_new_module(self):
        pad = pad_for(110)
        tilt = run_cli(pad, "--experimental", "tilt-stick", "--axis-y", "acc_z", "--activation", "toggle", "rt",
                       "--point", "80", "100", "--invert-x", "on")
        self.assertEqual(tilt, run_cli(pad, "tilt-stick"))
        self.assertEqual(tilt["activation_slots"], SLOTS[1:])
        self.assertEqual(tilt["curve"]["points"], [[80, 100]])
        self.assertTrue(run_cli(pad, "--experimental", "stick-mouse", "--suspend-native-output", "on")["suspend_native_output"])
        for state in ("suppress", "keep", "default"):
            self.assertEqual(run_cli(pad, "--experimental", "zone-output", "trigger", "left", state), state)
            self.assertEqual(run_cli(pad, "zone-output", "trigger", "left"), state)
        self.assertIsNone(run_cli(pad, "--experimental", "tilt-stick", "off", "--save"))
        self.assertIn("stick_mouse", profile.MappingConfig(pad.stored_configs[0][5]).mapping_features())

    def test_forward_restore_and_refuse_downgrade(self):
        old, new = pad_for(19), pad_for(110)
        previous = apex_profiles.read_config(old)
        restored = apex_profiles.write_config(new, previous, save=True)
        self.assertEqual(restored.source["format_versions"], [25, 110, 10])
        self.assertEqual(previous.mapping.blob, vector("legacy"))
        self.assertEqual(new.stored_configs[0][5], vector("base"))
        with self.assertRaisesRegex(ValueError, "incompatible"):
            apex_profiles.write_config(old, restored, save=True)
        self.assertEqual(old.ram(5), vector("legacy"))

    def test_whole_slot_lighting_and_haptics_save_migrate_mapping(self):
        for command in ("lighting", "haptics"):
            pad = pad_for(110)
            if command == "lighting":
                apex_profiles.edit_ram(pad, 4, bytes, save=True)
            else:
                feedback_driver.edit(pad, lambda config: None, save=True)
            self.assertEqual(pad.stored_configs[0][5], vector("base"))

    def test_global_v25_field_write_and_length_guard(self):
        pad = pad_for(110)
        before = pad.ram(1)
        self.assertEqual(set_field(pad, "sleep_time", 16)["sleep_time"], 16)
        set_field(pad, "sleep_time", before[5])
        self.assertEqual(pad.ram(1), before)
        for version, data in ((25, before[:-1]), (23, before)):
            with self.assertRaises(ValueError):
                gpa6_blocks.global_config(data, version)

    def test_mismatched_unknown_and_legacy_headers_fail_before_writing(self):
        for version, header in ((19, "base"), (18, "rich"), (110, None), (120, "legacy")):
            pad = pad_for(version)
            old = vector(header) if header else pad_for(18).ram(5)
            pad.configs[0][5] = old
            with self.assertRaises(ValueError):
                apex_profiles.edit_ram(pad, 5, bytes, save=True)
            self.assertEqual(pad.ram(5), old)
            self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))


if __name__ == "__main__":
    unittest.main()
