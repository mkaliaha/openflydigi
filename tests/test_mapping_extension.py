#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Add a synthetic action locally without giving a real loader a new wire kind."""
from collections import deque
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
from types import MappingProxyType
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import gpa6
from flydigi.application import apex_profiles as plans, gpa6_draft
from flydigi.application.restore import preview
from flydigi.codecs.gpa6 import actions, edits, feedback, inspection, layout, profile, rules, targets
from flydigi.codecs.gpa6.issues import Handling
from flydigi.drivers import apex_profiles, vader5
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from flydigi.storage import apex6


FEATURE = "test_indicator"
NATIVE = (25, 110, 10)
# Simple activator, kind, intensity, repeat count, opaque byte.
FIRST = bytes.fromhex("00 ee 81 01 c4")
SECOND = bytes.fromhex("00 ee 82 02 4c")


def indicator(intensity, repeat=1):
    return dict(type="simple", target=dict(type=FEATURE, intensity=intensity, repeat=repeat))


class TestPad(FakeApex6):
    mapping_version = 10
    main_firmware = 0x9086


class MappingExtension(unittest.TestCase):
    def setUp(self):
        self.assertNotIn(FEATURE, targets.CATALOG)
        self.assertEqual(actions.decode_target(FIRST[1:])["type"], "unknown")
        self.warning = "Intensity above 128 is clipped."
        self.feature = targets.Target(0xee, (("intensity", 0, 255), ("repeat", 1, 16)),
                                      frozenset({rules.Loader.APEX}), self.predict, v110_zone=True)
        extension = self.install(self.feature)
        extension.start()
        self.addCleanup(extension.stop)
        self.pad = TestPad(versions=NATIVE)
        self.original = apex_profiles.read_config(self.pad)
        self.policy = edits.EditPolicy(rules.from_info(self.original.source), edits.Mode.DRAFT)
        self.copies = []

    def install(self, spec):
        return patch.object(targets, "CATALOG", MappingProxyType({**targets.CATALOG, FEATURE: spec}))

    def predict(self, target):
        if target["intensity"] > 128:
            return targets.Warning("indicator_clipped", self.warning)
        return None

    def imported(self, source=None):
        """Install two independent wire records, bypassing normal authoring."""
        wanted = (source or self.original).copy()
        parsed = layout.parse(wanted.mapping.blob)
        base = parsed.layer(0)
        self.assertFalse(base.entries)
        raw = bytearray(parsed.data)
        raw[base.start + 2] = 1
        raw[base.bindings_end:base.bindings_end] = bytes.fromhex("10 02 a5 5a") + FIRST + SECOND
        wanted.mapping.blob[:] = layout.pack(raw)
        return wanted

    def package(self, wanted):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "profile.json"
        apex6.export_config(path, wanted)
        return apex6.load_package(path)

    def execute(self, review):
        return apex_profiles.Apex6(self.pad, self.pad.uid).restore(
            review, load=apex6.load_package, publish_recovery=self.copies.append)

    def test_wire_kinds_are_unambiguous_and_fields_fit_record(self):
        kinds = [spec.kind for spec in targets.CATALOG.values()]
        self.assertEqual(len(kinds), len(set(kinds)))
        self.assertTrue(all(0 <= value <= 255 for value in kinds))
        for spec in targets.CATALOG.values():
            width = sum(2 if name == "turbo_interval_10ms" else 1 for name, _, _ in spec.fields)
            self.assertLessEqual(width, 3)

    def test_interactive_defaults_limits_and_choices_follow_the_loader(self):
        apex = self.policy
        vader = edits.EditPolicy(rules.VADER_7228, edits.Mode.DRAFT)
        context = dict(layers=[0, 2], macros=[{"macro_id": 3}])
        self.assertEqual(apex.new_target(FEATURE, {}, layer=0, context=context), indicator(0)["target"])
        with self.assertRaises(ValueError):
            vader.new_target(FEATURE, {}, layer=0, context=context)
        self.assertEqual(apex.new_target("macro", {}, layer=0, context=context)["macro_id"], 3)
        self.assertEqual(apex.new_target("layer_hold", {}, layer=0, context=context)["layer_id"], 2)
        self.assertEqual(apex.target_choices("layer_id", context, v110=True), (2,))
        self.assertEqual(apex.target_choices("id", context, v110=True), (*actions.ONBOARD_OUTPUTS, "none"))
        self.assertEqual(vader.target_choices("id", context, v110=True), actions.ONBOARD_OUTPUTS)
        self.assertEqual(apex.target_choices("button_id", context, v110=True), actions.ONBOARD_OUTPUTS)
        for policy in (apex, vader):
            keyboard = policy.new_target("btn_keyboard", {}, layer=0, context=context)
            self.assertEqual(keyboard["key_id"], 4)
            self.assertEqual(policy.target_fields(keyboard, v110=True)[0], ("key_id", 1, 254))
            self.assertEqual(policy.target_fields(dict(keyboard, modifier=1), v110=True)[0], ("key_id", 0, 255))
            with self.assertRaisesRegex(ValueError, "Shift"):
                policy.new_target("layer_toggle", {}, layer=2, context=context)

    def test_interactive_repair_reports_remaining_work_without_mutating_the_capture(self):
        pad = FakeVader5()
        stored = profile.MappingConfig(pad.ram(5))
        for button in ("m1", "m2"):
            stored.set_activators(button, [dict(type="simple", target=button)])
        pad.configs[0][5] = bytes(stored.blob)
        original = vader5.read_config(pad, expected_uid=pad.uid)
        first = stored.copy()
        first.set_activators("m1", None)
        partial, issue = gpa6_draft.checked_mapping(original, first, original)
        self.assertEqual(issue.buttons, ("M2",))
        second = partial.mapping.copy()
        second.set_activators("m2", None)
        fixed, issue = gpa6_draft.checked_mapping(partial, second, original)
        self.assertIsNone(issue)
        self.assertIsNone(fixed.mapping.activators("m2"))
        self.assertIsNotNone(partial.mapping.activators("m2"))
        self.assertEqual(original.mapping.blob, stored.blob)

    def test_zones_use_the_selected_engine_for_reachable_defaults(self):
        curve = dict(start=(0, 255), points=[], end=(255, 0))
        vader = edits.EditPolicy(rules.VADER_7228, edits.Mode.DRAFT)
        self.assertEqual(vader.zone_start_limits("trigger", curve, 250), (0, 250))
        self.assertEqual(self.policy.zone_start_limits("trigger", curve, 250), (6, 250))
        self.assertEqual(vader.new_zone("trigger", curve)["stop"], 250)
        self.assertEqual(vader.trigger_range(curve, repair=dict(start=251, stop=255)), (6, 250))

    def test_decoding_and_reencoding_leave_record_and_layer_bytes_unchanged(self):
        mapping = self.imported().mapping
        before = bytes(mapping.blob)
        rows = mapping.activators("m1")
        self.assertEqual(rows, [indicator(129), indicator(130, 2)])
        self.policy.set_activators(mapping, "m1", rows)
        self.assertEqual(mapping.blob, before)
        # Replacing a value in place owns just that field, plus the outer CRC.
        self.policy.set_activators(mapping, "m1", [indicator(30), rows[1]])
        after = layout.parse(mapping.blob)
        self.assertEqual(after.data, layout.parse(before).data.replace(FIRST, bytes.fromhex("00 ee 1e 01 c4")))

    def test_model_and_playback_restrictions_apply_in_every_authoring_mode(self):
        for mode in edits.Mode:
            with self.subTest(mode=mode):
                apex = edits.EditPolicy(rules.APEX_PRO_9086, mode)
                vader = edits.EditPolicy(rules.VADER_7228, mode)
                self.assertIn(FEATURE, apex.target_types())
                self.assertNotIn(FEATURE, vader.target_types())
                mapping = self.original.mapping.copy()
                before = bytes(mapping.blob)
                with self.assertRaisesRegex(ValueError, "Vader"):
                    vader.set_activators(mapping, "m1", [indicator(90)])
                with self.assertRaisesRegex(ValueError, "clipped"):
                    apex.set_activators(mapping, "m1", [indicator(129)])
                with self.assertRaisesRegex(ValueError, "repeat"):
                    apex.set_activators(mapping, "m1", [indicator(20, 17)])
                self.assertEqual(mapping.blob, before)
                apex.set_activators(mapping, "m1", [indicator(128)])
                self.assertEqual(layout.parse(mapping.blob).layer(0).entries[0].actions,
                                 bytes.fromhex("00 ee 80 01 00"))
                refusal, = inspection.activation_issues(mapping.blob, rules=rules.VADER_7228)
                self.assertEqual((refusal.handling, refusal.location), (Handling.BLOCK, ("binding", 0, "m1", 0)))
                self.assertEqual(refusal.code, targets.UNSUPPORTED)

    def test_modern_zone_offers_only_declared_wire_kinds(self):
        names = self.policy.target_types(zone=True, v110=True)
        self.assertIn(FEATURE, names)
        self.assertEqual({targets.CATALOG[name].kind for name in names if name != FEATURE},
                         {0, 1, 2, 3, 10, 30, 40, 41, 42, 43, 44, 45, 46})
        mapping = self.original.mapping
        zone = dict(start=12, stop=230, target=indicator(20)["target"])
        self.policy.apply_analog(mapping, lambda m: m.set_trigger_zones("left", [zone]), previous=mapping)
        self.assertEqual(mapping.trigger_zones("left"), [zone])

    def test_loader_checks_zone_and_opaque_macro_targets_on_older_layouts(self):
        mapping = apex_profiles.read_config(FakeApex6()).mapping
        zone = dict(start=12, stop=230, target=indicator(20)["target"])
        policy = edits.EditPolicy(rules.VADER_7228, edits.Mode.DRAFT)
        with self.assertRaisesRegex(ValueError, "Vader"):
            policy.apply_analog(mapping, lambda m: m.set_trigger_zones("left", [zone]), previous=mapping)
        self.assertFalse(mapping.trigger_zones("left"))
        mapping.set_trigger_zones("left", [zone])
        mapping.set_macro(1, [dict(key="a", event=1, delay=0), dict(key="a", event=0, delay=12)])
        parsed = layout.parse(mapping.blob)
        raw = bytearray(parsed.data)
        first = parsed.macros[0][0].start + 6
        raw[first:first + 5] = bytes([255]) + FIRST[1:]
        issues = inspection.activation_issues(layout.pack(raw), rules=rules.VADER_7228)
        self.assertEqual([issue.code for issue in issues], [targets.UNSUPPORTED] * 2)
        self.assertEqual([issue.location for issue in issues],
                         [("macro", 0, 1, 0), ("zone", 0, "left", "trigger", 0)])

    def test_partial_repairs_preserve_survivors_and_ignore_warning_wording(self):
        results = []
        for self.warning in ("Clipped", "Translated"):
            candidate = self.imported()
            mapping = candidate.mapping
            self.policy.set_activators(mapping, "m1", [indicator(130, 2)])
            self.assertEqual(layout.parse(mapping.blob).layer(0).entries[0].actions, SECOND)
            with self.assertRaisesRegex(ValueError, self.warning):
                self.policy.set_activators(mapping, "m1", [indicator(130, 2)] * 2)
            issue, = candidate.playback_issues()
            self.assertIn(self.warning, issue.message)
            results.append((bytes(mapping.blob), issue.identity))
        self.assertEqual(results[0], results[1])

    def test_confirmed_restore_rechecks_exact_occurrences_but_allows_translation(self):
        wanted = self.imported()
        package = self.package(wanted)
        review = preview(package, self.original.freeze())
        self.assertEqual([i.code for i in review.issues], ["indicator_clipped"] * 2)
        self.assertEqual([i.location for i in review.issues], [("binding", 0, "m1", i) for i in (0, 1)])
        self.pad.history = deque()
        for incomplete in ((), review.issues[1:], review.issues[::-1]):
            with self.assertRaisesRegex(ValueError, "playback warnings"):
                self.execute(replace(review, issues=incomplete))
        self.assertFalse(self.copies)
        self.assertTrue(all(cmd not in (0xa4, 0xa2, 0xa7) for cmd, _ in self.pad.history))
        self.warning = "Translated"
        self.assertIn(self.warning, preview(package, self.original.freeze()).issues[0].message)
        verified = self.execute(review)
        # A restore returns a complete live review. Its global bytes
        # belong to the destination and are absent from the package.
        self.assertEqual(verified.blocks(), {1: self.original.observed_global, **wanted.blocks()})
        self.assertEqual(self.pad.ram(1), self.original.observed_global)
        self.assertEqual(self.pad.ram(5), wanted.blocks()[5])
        self.assertEqual([copy.blocks() for copy in self.copies], [self.original.blocks()])

    def test_lost_commit_ack_rolls_back_exact_bytes_without_saving(self):
        wanted = self.imported()
        review = preview(self.package(wanted), self.original.freeze(), save=True)
        send = self.pad.send
        applied = []

        def lost(report, **kwargs):
            result = send(report, **kwargs)
            if report[3] == 0xa4 and report[5] == 2:
                applied.append(self.pad.ram(5))
                if len(applied) == 1:
                    return []
            return result

        self.pad.history = deque()
        with patch.object(self.pad, "send", side_effect=lost), self.assertRaises(gpa6.ReplyTimeout):
            self.execute(review)
        self.assertEqual(applied, [wanted.blocks()[5], self.original.blocks()[5]])
        self.assertEqual(apex_profiles.read_config(self.pad).blocks(), self.original.blocks())
        self.assertFalse(any(cmd == 0xa7 for cmd, _ in self.pad.history))
        self.assertEqual(len(self.copies), 1)

    def test_restricted_target_blocks_older_and_retained_mapping_restore(self):
        with self.install(replace(self.feature, loaders=frozenset({rules.Loader.VADER}))):
            for versions in ((22, 19, 10), NATIVE):
                with self.subTest(versions=versions):
                    pad = FakeApex6(versions=versions)
                    pad.main_firmware = 0x9086
                    current = apex_profiles.read_config(pad)
                    wanted = self.imported(current)
                    self.assertEqual(layout.parse(wanted.mapping.blob).data[4], 9)
                    with self.assertRaisesRegex(gpa6.ProtocolError, "unavailable"):
                        preview(self.package(wanted), current.freeze())

    def test_lighting_save_cannot_persist_an_incompatible_mapping(self):
        with self.install(replace(self.feature, loaders=frozenset({rules.Loader.VADER}))):
            for versions in ((22, 19, 10), NATIVE):
                with self.subTest(versions=versions):
                    pad = FakeApex6(versions=versions)
                    pad.main_firmware = 0x9086
                    pad.configs[0][5] = self.imported(apex_profiles.read_config(pad)).blocks()[5]
                    pad.history = deque()
                    with self.assertRaisesRegex(gpa6.ProtocolError, "unavailable"):
                        apex_profiles.edit_ram(pad, 4, lambda blob: blob, save=True, expected_uid=pad.uid)
                    self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))

    def test_restricted_target_blocks_save_of_retained_mapping(self):
        with self.install(replace(self.feature, loaders=frozenset({rules.Loader.VADER}))):
            pad = FakeApex6(versions=NATIVE)
            pad.main_firmware = 0x9086
            current = self.imported(apex_profiles.read_config(pad))
            with self.assertRaisesRegex(gpa6.ProtocolError, "unavailable"):
                scene = feedback.HapticConfig(current.blocks()[5], current.blocks()[6])
                plans.plan_feedback(scene, current.blocks()[5], current.source, 110, save=True)


if __name__ == "__main__":
    unittest.main()
