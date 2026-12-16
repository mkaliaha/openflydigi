#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise both GPA6 editors through one ordered desktop job."""
from collections import deque
from dataclasses import replace
from itertools import product
import json
from pathlib import Path
import sys
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_apex6_gui import MockBusTests
from test_gpa6_family import VARIANTS
from flydigi import gpa6 as wire, mock, registry
from flydigi.drivers import bus
from flydigi.application.gpa6_profiles import EditorWrite, draft
from flydigi.application.settings import SettingChange
from flydigi.codecs.gpa6 import feedback, profile
from flydigi.codecs.gpa6.lighting import LightingConfig
from flydigi.domain.devices import Driver
from flydigi.runtime import gpa6_jobs as gpa6
from gui.jobs.requests import Gpa6Job, SettingsRequest, SettingsTarget
from gui.worker import DeviceWorker


class Gpa6QueueTests(MockBusTests):
    def setUp(self):
        super().setUp()
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [VARIANTS[1], VARIANTS[2]]}))
        self.worker = DeviceWorker()
        self.submissions = []
        self.replies = []
        self.worker.submitted.connect(self.submissions.append)
        self.worker.gpa6_finished.connect(lambda *args: self.replies.append(args))
        self.settings = []
        self.worker.settings_finished.connect(self.settings.append)

    def targets(self):
        for index, driver in enumerate((Driver.APEX6, Driver.VADER5)):
            self.path = f"mock:pad{index}"
            self.pad = mock.instance(self.path)
            self.driver = driver
            target = registry.selection_target(registry.probe(self.path, registry.KIND_PAD, deep=True))
            self.worker.select_pad(target.selector, target)
            self.worker.set_pad_ready(True)
            yield driver

    def job(self, operation, **options):
        request = gpa6.Gpa6Request(self.driver, self.pad.uid, operation)
        path = self.path if self.driver is Driver.VADER5 else ""
        return Gpa6Job(request, path=path, **options)

    def perform(self, job):
        self.worker.gpa6_job(job)
        self.assertTrue(job.done.is_set())
        self.assertEqual(len(self.replies), 1)
        returned, result, message, reload_required = self.replies.pop()
        self.assertIs(returned, job)
        return result, message, reload_required

    def read(self, **options):
        result, message, reload_required = self.perform(self.job(gpa6.Read(), **options))
        self.assertFalse(reload_required, message)
        self.assertIsNotNone(result, message)
        return result

    def lights(self, before):
        lights = LightingConfig(before.block(4))
        lights.mode = 2
        return lights

    def setting(self, before, *, uid=None):
        change = SettingChange(uid or before.uid, "quick_switch", not bool(self.pad.ram(1)[6]))
        target = SettingsTarget(before.uid, self.driver)
        return SettingsRequest(target, 1, change.name, change, before)

    def apply_setting(self, request):
        job = self.job(gpa6.Setting(request.change, request.baseline), settings_request=request)
        self.worker.gpa6_job(job)
        reply, = self.settings
        self.settings.clear()
        self.assertIs(reply.request, request)
        self.assertIs(reply.job, job)
        self.assertFalse(self.replies)
        self.assertIs(self.submissions[-1].task.job, job)
        self.assertIs(job.cancelled, request.target.retired)
        self.assertIs(job.setting, request.change)
        self.assertTrue(job.done.is_set())
        if reply.snapshot is not None:
            self.assertEqual(reply.observed["quick_switch"], request.change.value)
        return job, reply.snapshot, reply.error, reply.recovery_path

    def test_only_the_independent_endpoint_can_capture_the_initial_review(self):
        for driver in self.targets():
            before = self.read()
            request = replace(self.setting(before), baseline=None)
            self.pad.history.clear()
            if driver is Driver.APEX6:
                self.worker.settings_job(request)
                reply, = self.settings
                self.settings.clear()
                self.assertIsInstance(reply.job.operation, gpa6.CurrentSetting)
                self.assertIs(reply.request, request)
                self.assertTrue(reply.confirmed, reply.error)
                self.assertIsNone(reply.snapshot)
                self.assertEqual(reply.global_data, self.pad.ram(1))
            else:
                with self.assertRaises(ValueError):
                    self.job(gpa6.CurrentSetting(request.change), settings_request=request)
                self.assertFalse(self.pad.history)

    def test_selected_handle_is_reused_and_closed_on_retirement(self):
        for driver in self.targets():
            with self.subTest(driver=driver), patch.object(bus, "open_gpa6_pad", wraps=bus.open_gpa6_pad) as opened, \
                    patch.object(self.pad, "close", wraps=self.pad.close) as closed:
                self.read()
                self.perform(self.job(gpa6.Poll()))
                self.read()
                opened.assert_called_once_with(self.path)
                self.assertIs(self.worker.executor._ctrl, self.pad)
                closed.assert_not_called()
                self.worker.select_pad("")
                closed.assert_called_once()
                self.assertIsNone(self.worker.executor._ctrl)

    def test_disconnect_retires_settings_and_reopening_checks_the_uuid(self):
        for driver in self.targets():
            before = self.read()
            request = self.setting(before)
            self.pad.history.clear()
            self.pad.present = False
            job, result, message, _ = self.apply_setting(request)
            self.assertIsNone(result)
            self.assertIn("disconnected", message)
            self.assertFalse(job.dispatched.is_set() or self.pad.history)
            self.assertIsNone(self.worker.executor._ctrl)
            # A different controller gets the same path after reconnect.
            self.pad.present = True
            self.pad.uid = "ab" * 13 + "000000"
            self.worker.set_pad_ready(True)
            read = Gpa6Job(gpa6.Gpa6Request(driver, before.uid, gpa6.Read()), path=self.path)
            result, message, _ = self.perform(read)
            self.assertIsNone(result)
            self.assertIn("UUID", message)
            self.assertEqual([cmd for cmd, _ in self.pad.history], [1, 4])

    def test_routine_jobs_reuse_the_open_identity_and_avoid_duplicate_reports(self):
        for driver in self.targets():
            before = self.read()
            self.pad.history = deque()

            def perform(operation):
                self.pad.history.clear()
                result, message, _ = self.perform(self.job(operation))
                self.assertIsNotNone(result, message)
                history = list(self.pad.history)
                self.assertNotIn(4, [cmd for cmd, _ in history])
                self.assertFalse([a for a, b in zip(history, history[1:]) if a == b])
                return result

            perform(gpa6.Poll())
            self.assertEqual([cmd for cmd, _ in self.pad.history], [0xa1])
            before = perform(gpa6.Read())
            applied = perform(EditorWrite.for_lighting(before, self.lights(before).encode(), save=False))
            saved = perform(EditorWrite(applied, applied, lighting=False, save=True))
            with patch("flydigi.runtime.gpa6_sessions.Recovery.publisher") as publish:
                switched = perform(gpa6.Switch(saved, 2))
            publish.assert_not_called()
            self.assertEqual(switched.slot, 2)
            history = list(self.pad.history)
            self.assertEqual(history[0], (0xa2, b"\x02"))
            self.assertTrue(all(cmd == 0xa3 for cmd, _ in history[1:]))
            self.assertCountEqual([body[1] for _, body in history[1:] if body[0] == 1], [1, 4, 5, 6])
            self.assertFalse(any(body[:2] == b"\x00\x01" for _, body in history[1:]))
            self.assertEqual(switched.blocks(), {ram: self.pad.ram(ram) for ram in saved.blocks()})

    def test_routine_saves_use_checksums_and_skip_recovery_even_with_force_write(self):
        def submit(edit, ram):
            self.pad.history.clear()
            result, message, required = self.perform(self.job(edit))
            self.assertIsNotNone(result, message)
            self.assertFalse(required)
            self.assertEqual(result.blocks(), {key: self.pad.ram(key) for key in (1, 4, 5, 6)})
            history = list(self.pad.history)
            # A4 Begin, 16-byte chunks and Commit, plus bounded verification.
            chunks = (len(result.block(ram)) + wire.RAM_CHUNK_SIZE - 1) // wire.RAM_CHUNK_SIZE
            self.assertEqual(sum(cmd == 0xa4 for cmd, _ in history), chunks + 2)
            self.assertEqual(sum(cmd == 0xa7 for cmd, _ in history), int(edit.save))
            self.assertEqual(sum(cmd == 0xa1 for cmd, _ in history), 2 if edit.save else 0)
            commit = next(i for i, (cmd, body) in enumerate(history) if cmd == 0xa4 and body[0] == 2)
            self.assertEqual(history[commit - 2:commit], [(0xa3, b"\x01\x01"), (0xa3, b"\x01\x05")])
            if edit.save:
                self.assertEqual([cmd for cmd, _ in history[-3:]], [0xa1, 0xa7, 0xa1])
            # Lighting also checks its own target beside globals and mapping
            # at Commit. The mapping upload's target is already covered.
            self.assertLessEqual(len(history), chunks + (9 if ram == 4 else 8) + (5 if edit.save else 0))
            self.assertTrue(all(cmd in (0xa1, 0xa4, 0xa7) or (cmd == 0xa3 and body[0] == 1)
                                for cmd, body in history))
            self.assertFalse([a for a, b in zip(history, history[1:]) if a == b])
            return result

        for driver in self.targets():
            before = self.read()
            self.pad.history = deque()
            with self.subTest(driver=driver), patch("flydigi.runtime.gpa6_sessions.Recovery.publisher") as publish:
                for force, brightness, timing in ((False, 50, 341), (True, 37, 342)):
                    lights = self.lights(before)
                    lights.brightness = brightness
                    before = submit(EditorWrite.for_lighting(before, lights.encode(), save=force), 4)
                    candidate = draft(driver, before)
                    if driver is Driver.VADER5:
                        candidate.upgrade_mapping()
                    candidate.mapping.blob[:] = profile.timing(candidate.mapping.blob, double_ms=timing)
                    before = submit(EditorWrite.for_profile(before, candidate.freeze(), save=force), 5)
                    if driver is Driver.VADER5:
                        self.assertEqual(before.captured_mapping, before.block(5))
                publish.assert_not_called()

    def test_replacing_a_scene_sends_one_command_and_can_restore_the_previous_scene(self):
        driver = next(self.targets())
        self.assertIs(driver, Driver.APEX6)

        def scene(before, name, *, force=False):
            candidate = draft(driver, before)
            view = candidate.feedback()
            view.set_trigger_scene("left", name)
            candidate.mapping.blob[:] = view.mapping.blob
            candidate.motors.blob[:] = view.motors.blob
            return self.job(EditorWrite.for_profile(before, candidate.freeze(), save=force))

        before, message, _ = self.perform(scene(self.read(), "sword"))
        self.assertIsNotNone(before, message)
        for name, force in (("submachine-gun", False), ("blade", True)):
            self.pad.history.clear()
            result, message, _ = self.perform(scene(before, name, force=force))
            self.assertIsNotNone(result, message)
            self.assertEqual(result.block(5), before.block(5))
            self.assertEqual(result.block(6), self.pad.ram(6))
            self.assertEqual([body for cmd, body in self.pad.history if cmd == 0x53],
                             [bytes((0, 0, 1)) + feedback.scene_params(name)])
            self.assertEqual([cmd for cmd, _ in list(self.pad.history)[:6]], [0xa3] * 4 + [0x53, 0xa3])
            self.assertEqual({body[1] for _, body in list(self.pad.history)[:4]}, {1, 4, 5, 6})
            self.assertEqual(sum(cmd == 0xa7 for cmd, _ in self.pad.history), int(force))
            self.assertLessEqual(len(self.pad.history), 11 if force else 6)
            before = result

        self.pad.faults[0x53] = deque(["drop"])
        result, message, required = self.perform(scene(before, "sword"))
        self.assertIsNone(result)
        self.assertIn("Original RAM verified", message)
        self.assertFalse(required)
        self.assertEqual(self.pad.ram(6), before.block(6))

    def test_profile_verifies_mapping_and_trigger_edits_together(self):
        for driver in self.targets():
            before = self.read()
            candidate = draft(driver, before)
            if driver is Driver.VADER5:
                candidate.upgrade_mapping()
                candidate.motors.set_trigger("left", 2, feedback.BIND_PARAMS)
            else:
                candidate.motors.set_trigger("left", 1, feedback.scene_params("sword", travel=1))
            candidate.mapping.blob[:] = profile.timing(candidate.mapping.blob, double_ms=341)
            edit = EditorWrite.for_profile(before, candidate.freeze(), save=True)
            self.pad.history = deque()
            result, message, _ = self.perform(self.job(edit))
            self.assertIsNotNone(result, message)
            self.assertEqual(result.blocks(), {key: self.pad.ram(key) for key in (1, 4, 5, 6)})
            history = list(self.pad.history)
            self.assertIn(0x53, [cmd for cmd, _ in history])
            self.assertFalse([body for cmd, body in history if cmd == 0xa3 and body[0] == 0])
            self.assertFalse([a for a, b in zip(history, history[1:]) if a == b])

    def test_changed_slot_or_lighting_while_staging_stops_before_commit(self):
        for driver in self.targets():
            for change_slot in (True, False):
                before = self.read()
                job = self.job(EditorWrite.for_lighting(before, self.lights(before).encode(), save=True))
                other = LightingConfig(before.block(4))
                other.mode = 3
                send = self.pad.send
                self.pad.history = deque()

                def change(report, **kwargs):
                    reply = send(report, **kwargs)
                    if report[3] == 0xa4 and report[5] == 0:
                        if change_slot:
                            self.pad.change_profile((before.slot + 1) % 4)
                        else:
                            self.pad.configs[before.slot][4] = other.encode()
                    return reply

                with self.subTest(driver=driver, slot=change_slot), patch.object(self.pad, "send", change):
                    result, message, required = self.perform(job)
                    self.assertIsNone(result)
                    self.assertTrue(required, message)
                    self.assertFalse(job.dispatched.is_set())
                    self.assertFalse([cmd for cmd, body in self.pad.history
                                      if cmd == 0xa7 or (cmd == 0xa4 and body[0] == 2)])
                    original = before.block(4) if change_slot else other.encode()
                    self.assertEqual(self.pad.configs[before.slot][4], original)

    def test_last_checks_catch_a_changed_slot_setting_or_mapping_before_dispatch(self):
        for driver in self.targets():
            for kind, change in product(("trigger", "lighting", "mapping"), ("global", "mapping", "slot")):
                before = self.read()
                if kind == "lighting":
                    edit = EditorWrite.for_lighting(before, self.lights(before).encode(), save=True)
                else:
                    candidate = draft(driver, before)
                    if kind == "trigger":
                        candidate.set_vibration("left", enabled=not candidate.vibration("left")["enabled"])
                    else:
                        if driver is Driver.VADER5:
                            candidate.upgrade_mapping()
                        candidate.mapping.blob[:] = profile.timing(candidate.mapping.blob, double_ms=341)
                    edit = EditorWrite.for_profile(before, candidate.freeze(), save=True)
                job = self.job(edit)
                send = self.pad.send
                self.pad.history = deque()

                def intervene(report, **kwargs):
                    if report[3] != 0xa3 or report[5:7] != b"\x01\x01":
                        return send(report, **kwargs)
                    if change == "global":
                        self.pad.global_data[6] ^= 1
                    reply = send(report, **kwargs)
                    # The last A3 must still catch a remap or slot shortcut.
                    if change == "mapping":
                        self.pad.configs[before.slot][5] = profile.timing(before.block(5), double_ms=280)
                    elif change == "slot":
                        self.pad.change_profile((before.slot + 1) % 4)
                    return reply

                with self.subTest(driver=driver, kind=kind, change=change), patch.object(self.pad, "send", intervene):
                    result, message, required = self.perform(job)
                    self.assertIsNone(result)
                    self.assertTrue(required, message)
                    self.assertFalse(job.dispatched.is_set())
                    self.assertFalse([cmd for cmd, body in self.pad.history
                                      if cmd in (0x53, 0xa7) or (cmd == 0xa4 and body[0] == 2)])

    def test_post_commit_mismatch_reads_full_bytes_and_preserves_a_new_edit(self):
        for driver in self.targets():
            before = self.read()
            job = self.job(EditorWrite.for_lighting(before, self.lights(before).encode(), save=True))
            other = LightingConfig(before.block(4))
            other.mode = 3
            send = self.pad.send
            self.pad.history = deque()

            def intervene(report, **kwargs):
                reply = send(report, **kwargs)
                if report[3] == 0xa4 and report[5] == 2:
                    self.pad.configs[before.slot][4] = other.encode()
                return reply

            with self.subTest(driver=driver), patch.object(self.pad, "send", intervene):
                result, message, required = self.perform(job)
                self.assertIsNone(result)
                self.assertTrue(required, message)
                self.assertTrue(job.dispatched.is_set())
                self.assertEqual(self.pad.ram(4), other.encode())
                self.assertEqual([cmd for cmd, body in self.pad.history
                                  if cmd == 0xa7 or (cmd == 0xa4 and body[0] == 2)], [0xa4])
                self.assertEqual({body[1] for cmd, body in self.pad.history
                                  if cmd == 0xa3 and body[0] == 0}, {1, 4, 5, 6})

    def test_editor_only_settings_cannot_borrow_the_cached_handle_without_a_review(self):
        for driver in self.targets():
            before = self.read()
            if driver is Driver.APEX6:
                continue
            selected = self.worker.executor._ctrl
            self.assertIs(selected, self.pad)
            request = self.setting(before)
            self.pad.history.clear()
            selected.history.clear()
            with patch.object(self.worker.executor, "_controller") as connect:
                for invalid in (SettingsRequest(request.target, 2), replace(request, baseline=None)):
                    self.worker.settings_job(invalid)
                    reply, = self.settings
                    self.settings.clear()
                    self.assertIs(reply.request, invalid)
                    self.assertTrue(reply.error)
                    self.assertFalse(reply.disconnected or reply.confirmed)
                connect.assert_not_called()
            self.assertIs(self.worker.executor._ctrl, selected)
            self.assertFalse(selected.history or self.pad.history)

    def test_wrong_readback_after_dispatch_keeps_the_original_controller_locked(self):
        for driver in self.targets():
            before = self.read()
            dispatch = gpa6.dispatch

            def swap(*args):
                result = dispatch(*args)
                return replace(result, snapshot=replace(result.snapshot, uid="aa" * 16))

            with patch.object(gpa6, "dispatch", swap):
                job, result, message, recovery = self.apply_setting(self.setting(before))
            self.assertIsNone(result)
            self.assertTrue(job.dispatched.is_set() and not recovery, message)
            self.assertIn(before.uid, self.worker.executor._unverified_profiles)
            self.assertNotIn("aa" * 16, self.worker.executor._unverified_profiles)
            self.assertIsNone(self.worker.executor._ctrl)
            if driver is Driver.APEX6:
                self.worker.set_pad_ready(True)
            self.read()
            self.assertNotIn(before.uid, self.worker.executor._unverified_profiles)

    def test_settings_share_the_editor_task_and_retain_the_original_request(self):
        for driver in self.targets():
            before = self.read()
            original = self.pad.ram(1)
            task = type(self.submissions[-1].task)
            self.pad.history.clear()
            request = self.setting(before)
            with patch.object(gpa6, "dispatch", wraps=gpa6.dispatch) as dispatch:
                job, result, message, recovery = self.apply_setting(request)
                self.assertIsInstance(self.submissions[-1].task, task)
                self.assertEqual(dispatch.call_count, 1)
                self.assertIs(dispatch.call_args.args[0], job.request)
            self.assertEqual(job.action, "setting")
            self.assertIsNone(job.candidate)
            self.assertTrue(job.mutates and job.dispatched.is_set(), message)
            self.assertIsNotNone(result, message)
            self.assertEqual([cmd for cmd, _ in self.pad.history], [0xa3, 0xa0, 0xa3])
            self.assertEqual(self.pad.ram(1)[6], job.setting.value)
            self.assertIs(job.baseline, before)
            self.assertEqual(message, "")
            self.assertEqual(result.block(1), self.pad.ram(1))
            self.assertFalse(recovery)
            self.assertEqual(before.block(1), original)
            self.assertEqual({data[1] for cmd, data in self.pad.history if cmd == 0xa3}, {1})
            self.assertNotIn(0xa1, [cmd for cmd, _ in self.pad.history])

    def test_slot_change_during_a_device_edit_does_not_redirect_the_profile_draft(self):
        for driver in self.targets():
            before = self.read()
            request = self.setting(before)
            send = self.pad.send
            destination = (before.slot + 1) % 4

            def switch(report, **kwargs):
                result = send(report, **kwargs)
                if report[3] == 0xa0:
                    self.pad.change_profile(destination)
                return result

            self.pad.history.clear()
            with patch.object(self.pad, "send", switch):
                _, result, message, _ = self.apply_setting(request)
            self.assertIsNotNone(result, message)
            self.assertEqual(self.pad.slot, destination)
            self.assertEqual(result.slot, before.slot)
            self.assertEqual(result.block(1)[:2], before.block(1)[:2])
            self.assertEqual(result.block(1)[2:], self.pad.ram(1)[2:])
            self.assertEqual([p for c, p in self.pad.history if c == 0xa3], [b"\x01\x01"] * 2)

    def test_a0_ack_without_the_requested_change_falls_back_to_real_bytes(self):
        for driver in self.targets():
            before = self.read()
            send = self.pad.send

            def ignore(report, **kwargs):
                result = send(report, **kwargs)
                if report[3] == 0xa0:
                    self.pad.global_data[6] = before.block(1)[6]
                return result

            self.pad.history.clear()
            with patch.object(self.pad, "send", ignore):
                job, result, message, _ = self.apply_setting(self.setting(before))
            self.assertIsNone(result)
            self.assertIn("read-back differed", message)
            self.assertNotIn(job.uid, self.worker.executor._unverified_profiles)
            self.assertTrue(any(c == 0xa3 and p[:2] == b"\x00\x01" for c, p in self.pad.history))
            self.assertEqual(sum(c == 0xa0 for c, _ in self.pad.history), 1)

    def test_external_setting_after_a0_blocks_rollback_and_profile_writes(self):
        for driver in self.targets():
            before = self.read()
            send = self.pad.send

            def concurrent_edit(report, **kwargs):
                result = send(report, **kwargs)
                if report[3] == 0xa0:
                    self.pad.global_data[-1] ^= 1
                return result

            self.pad.history.clear()
            with patch.object(self.pad, "send", concurrent_edit):
                job, result, message, _ = self.apply_setting(self.setting(before))
            self.assertIsNone(result)
            self.assertIn("rollback incomplete", message)
            self.assertIn(job.uid, self.worker.executor._unverified_profiles)
            self.assertEqual(sum(c == 0xa0 for c, _ in self.pad.history), 1)
            self.assertNotEqual(self.pad.ram(1)[-1], before.block(1)[-1])

    def test_settings_retirement_during_preflight_prevents_first_write(self):
        for driver in self.targets():
            before = self.read()
            original = self.pad.ram(1)
            request = self.setting(before)
            send = self.pad.send

            def retire(report, **kwargs):
                result = send(report, **kwargs)
                if report[3] == 0xa3:
                    request.target.retired.set()
                return result

            self.pad.history.clear()
            with patch.object(self.pad, "send", retire):
                job, result, message, recovery = self.apply_setting(request)
            self.assertTrue(job.cancelled.is_set() and not job.dispatched.is_set(), message)
            self.assertFalse(recovery)
            self.assertIsNone(result)
            self.assertEqual(self.pad.ram(1), original)
            self.assertNotIn(0xa0, [cmd for cmd, _ in self.pad.history])
            self.assertNotIn(job.uid, self.worker.executor._unverified_profiles)

    def test_failed_setting_rollback_fences_writes_until_explicit_reload(self):
        for driver in self.targets():
            before = self.read()
            self.pad.history.clear()
            self.pad.faults[0xa0] = deque(["drop", "packet_error"])
            job, result, message, recovery = self.apply_setting(self.setting(before))
            self.assertTrue(job.dispatched.is_set(), message)
            self.assertIsNone(result)
            self.assertFalse(recovery)
            self.assertIn(job.uid, self.worker.executor._unverified_profiles)
            verified = self.read(background=True)
            refused, result, _, _ = self.apply_setting(self.setting(verified))
            self.assertIsNone(result)
            self.assertFalse(refused.dispatched.is_set())
            save = self.job(EditorWrite(verified, verified, lighting=False, save=True))
            self.assertTrue(self.perform(save)[2])
            self.assertFalse(save.dispatched.is_set())
            self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa0, 0xa7)], [0xa0, 0xa0])
            current = self.read()
            allowed, result, message, _ = self.apply_setting(self.setting(current))
            self.assertTrue(allowed.dispatched.is_set(), message)
            self.assertIsNotNone(result, message)

    def test_settings_reject_a_different_edit_uid_before_dispatch(self):
        for driver in self.targets():
            before = self.read()
            self.pad.history.clear()
            job, result, _, recovery = self.apply_setting(self.setting(before, uid="aa" * 16))
            self.assertIsNone(result)
            self.assertFalse(job.dispatched.is_set() or recovery)
            self.assertNotIn(0xa0, [cmd for cmd, _ in self.pad.history])

    def test_a_request_cannot_waive_the_editor_settings_review(self):
        for driver in self.targets():
            before = self.read()
            request = self.setting(before)
            op = gpa6.Setting(request.change, before)
            self.pad.history.clear()
            with self.assertRaises(ValueError):
                self.job(op)
            with self.assertRaises(ValueError):
                self.job(op, settings_request=replace(request, baseline=replace(before)))
            with self.assertRaises(ValueError):
                self.job(gpa6.CurrentSetting(request.change, before), settings_request=request)
            with self.assertRaises(ValueError):
                self.job(gpa6.Setting(request.change), settings_request=replace(request, baseline=None))
            self.assertEqual(self.pad.ram(1), before.block(1))
            self.assertFalse(self.pad.history)

    def test_mutations_require_the_lifetime_of_the_handle_owner(self):
        for driver in self.targets():
            before = self.read()
            pad = gpa6.PAD_TYPES[driver](self.pad, before.uid)
            session = gpa6.Session(pad, check_cancelled=lambda: None, cancelled=Event(), dispatched=Event(),
                                   publish_recovery=lambda _: self.fail("unexpected recovery"))
            self.pad.history.clear()
            for operation in (gpa6.Switch(before, 2), EditorWrite(before, before, lighting=False, save=True),
                              gpa6.FactoryReset.review(driver, before)):
                for missing in ("cancelled", "dispatched", "check_cancelled"):
                    with self.subTest(driver=driver, operation=type(operation).__name__, missing=missing):
                        with self.assertRaises(ValueError):
                            gpa6.dispatch(self.job(operation).request, replace(session, **{missing: None}))
                        self.assertFalse(self.pad.history)

    def test_one_task_preserves_exact_request_and_marks_real_mutations(self):
        tasks = set()
        for driver in self.targets():
            before = self.read()
            lights = self.lights(before)
            with patch.object(gpa6, "dispatch", wraps=gpa6.dispatch) as dispatch:
                for operation in (gpa6.Poll(), gpa6.Read(), EditorWrite.for_lighting(before, lights.encode(), save=False)):
                    job = self.job(operation)
                    result, message, reload_required = self.perform(job)
                    self.assertIsNotNone(result, message)
                    self.assertFalse(reload_required)
                    self.assertIs(dispatch.call_args.args[0], job.request)
                    self.assertEqual(job.dispatched.is_set(), job.mutates)
                    tasks.add(type(self.submissions[-1].task))
                self.assertEqual(dispatch.call_count, 3)
            self.assertEqual(result.block(4), lights.encode())
            switch = self.job(gpa6.Switch(result, 2))
            after, message, reload_required = self.perform(switch)
            self.assertIsNotNone(after, message)
            self.assertTrue(switch.dispatched.is_set())
            self.assertEqual(after.slot, 2)
            self.assertFalse(reload_required)
            tasks.add(type(self.submissions[-1].task))
        self.assertEqual(len(tasks), 1)

    def test_save_ambiguity_fences_both_drivers_until_explicit_reload(self):
        for driver in self.targets():
            before = self.read()
            self.pad.history = deque()
            self.pad.faults[0xa7] = deque(["drop"])
            save = EditorWrite(before, before, lighting=False, save=True)
            write = self.job(save)
            result, message, reload_required = self.perform(write)
            self.assertIsNone(result)
            self.assertTrue(write.dispatched.is_set() and reload_required, message)
            self.assertIn("Save unconfirmed", message)
            self.assertNotIn("Recovery", message)
            for options in ({"background": True}, {"preserve_edits": True}):
                self.read(**options)
                refused = self.job(save)
                result, message, reload_required = self.perform(refused)
                self.assertIsNone(result)
                self.assertFalse(refused.dispatched.is_set())
                self.assertTrue(reload_required, message)
            self.assertEqual(sum(cmd == 0xa7 for cmd, _ in self.pad.history), 1)
            self.read()
            result, message, reload_required = self.perform(self.job(save))
            self.assertIsNotNone(result, message)
            self.assertFalse(reload_required)

    def test_rejected_switch_and_verified_rollback_allow_a_new_review(self):
        for driver in self.targets():
            before = self.read()
            self.pad.faults[0xa2] = deque(["packet_error"])
            switch = self.job(gpa6.Switch(before, 2))
            result, message, reload_required = self.perform(switch)
            self.assertIsNone(result)
            self.assertTrue(switch.dispatched.is_set())
            self.assertFalse(reload_required, message)
            self.assertEqual(self.pad.slot, before.slot)
            edit = EditorWrite.for_lighting(before, self.lights(before).encode(), save=False)
            job = self.job(edit)
            send, markers = self.pad.send, []

            def lose_commit(report, **kwargs):
                reply = send(report, **kwargs)
                if report[3] == 0xa4 and report[5] in (0, 2):
                    markers.append((report[5], job.dispatched.is_set()))
                    if report[5] == 2 and len(markers) == 2:
                        raise wire.ReplyTimeout("lost commit")
                return reply

            with patch.object(self.pad, "send", lose_commit):
                result, message, reload_required = self.perform(job)
            self.assertEqual(markers, [(0, False), (2, True), (0, True), (2, True)])
            self.assertIsNone(result)
            self.assertIn("Original RAM verified", message)
            self.assertFalse(reload_required)
            self.assertEqual(self.pad.ram(4), before.block(4))
            result, message, _ = self.perform(self.job(edit))
            self.assertIsNotNone(result, message)

    def test_rejection_during_switch_readback_keeps_writes_locked(self):
        for driver in self.targets():
            before = self.read()
            switch = self.job(gpa6.Switch(before, 2))
            send = self.pad.send

            def refuse_readback(report, **kwargs):
                reply = send(report, **kwargs)
                if report[3] == 0xa2:
                    self.pad.faults[0xa3] = deque(["packet_error"])
                return reply

            with patch.object(self.pad, "send", refuse_readback):
                result, message, reload_required = self.perform(switch)
            self.assertIsNone(result)
            self.assertTrue(switch.dispatched.is_set() and reload_required, message)
            self.assertEqual(self.pad.slot, 2)
            current = self.read(background=True)
            refused = self.job(gpa6.Switch(current, 1))
            self.assertTrue(self.perform(refused)[2])
            self.assertFalse(refused.dispatched.is_set())

    def test_unexpected_postdispatch_error_and_cancelled_reload_keep_writes_locked(self):
        for driver in self.targets():
            before = self.read()
            switch = self.job(gpa6.Switch(before, 2))
            dispatch = gpa6.dispatch

            def late_failure(*args):
                dispatch(*args)
                raise ValueError("late failure")

            with patch.object(gpa6, "dispatch", late_failure):
                result, message, reload_required = self.perform(switch)
            self.assertTrue(switch.dispatched.is_set() and reload_required, message)
            self.assertIsNone(result)
            self.assertEqual(self.pad.slot, 2)
            read = self.job(gpa6.Read())

            def retire(*args):
                snapshot = dispatch(*args)
                read.cancelled.set()
                return snapshot

            with patch.object(gpa6, "dispatch", retire):
                result, _, _ = self.perform(read)
            self.assertIsNone(result)
            target = self.read(background=True)
            refused = self.job(gpa6.Switch(target, 1))
            self.assertTrue(self.perform(refused)[2])
            self.assertFalse(refused.dispatched.is_set())
            self.assertEqual(self.pad.slot, 2)

    def test_failed_checks_are_not_interpreted_as_unchanged(self):
        for driver in self.targets():
            with patch.object(gpa6, "dispatch", side_effect=ValueError("check failed")):
                for operation in (gpa6.Poll(), gpa6.Read()):
                    job = self.job(operation, background=True)
                    result, message, reload_required = self.perform(job)
                    self.assertIsNone(result)
                    self.assertTrue(reload_required, message)

    def test_retirement_during_staging_aborts_until_the_actual_commit(self):
        for driver in self.targets():
            before = self.read()
            wanted = self.lights(before).encode()
            edit = EditorWrite.for_lighting(before, wanted, save=True)
            for phase in ("begin", "chunk", "last chunk"):
                with self.subTest(driver=driver, phase=phase):
                    self.pad.history.clear()
                    job = self.job(edit)
                    send = self.pad.send

                    def retire(report, **kwargs):
                        reply = send(report, **kwargs)
                        if report[3] == 0xa4:
                            kind = report[5]
                            end = int.from_bytes(report[6:8], "little") + report[8]
                            if ((phase == "begin" and kind == 0) or (phase == "chunk" and kind == 1)
                                    or (phase == "last chunk" and kind == 1 and end == len(wanted))):
                                job.cancelled.set()
                        return reply

                    with patch.object(self.pad, "send", retire):
                        result, _, _ = self.perform(job)
                    self.assertTrue(job.cancelled.is_set())
                    self.assertFalse(job.dispatched.is_set())
                    self.assertIsNone(result)
                    self.assertEqual(self.pad.ram(4), before.block(4))
                    self.assertEqual([body[0] for cmd, body in self.pad.history
                                      if cmd == 0xa4 and body[0] != 1], [0, 3])
                    self.assertNotIn(0xa7, [cmd for cmd, _ in self.pad.history])
            self.assertIsNotNone(self.perform(self.job(edit))[0])

    def test_stale_write_refusal_can_be_rechecked_without_losing_drafts(self):
        for driver in self.targets():
            before = self.read()
            self.pad.change_profile(1)
            job = self.job(EditorWrite.for_lighting(before, self.lights(before).encode(), save=False))
            result, _, required = self.perform(job)
            self.assertIsNone(result)
            self.assertTrue(required)
            self.assertFalse(job.dispatched.is_set())
            self.pad.change_profile(before.slot)
            verified = self.read(preserve_edits=True)
            self.assertTrue(verified.same_baseline(before))
            result, message, _ = self.perform(self.job(gpa6.Switch(verified, 2)))
            self.assertIsNotNone(result, message)

    def test_cancel_before_dispatch_settles_without_touching_controller(self):
        for driver in self.targets():
            before = self.read()
            self.pad.history = deque()
            job = self.job(gpa6.Switch(before, 2))
            job.cancelled.set()
            result, _, _ = self.perform(job)
            self.assertIsNone(result)
            self.assertFalse(self.pad.history or job.dispatched.is_set())


if __name__ == "__main__":
    unittest.main()
