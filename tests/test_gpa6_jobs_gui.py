#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Trace native desktop jobs from Qt submission to verified dispatch."""
from collections import deque
from dataclasses import replace
import json
from threading import Event, get_ident
import unittest
from unittest.mock import patch

from test_apex6_gui import App, MockBusTests, identity, mock, until
from test_gpa6_family import VARIANTS

from flydigi.application.gpa6_profiles import EditorWrite
from flydigi.application.settings import SettingChange
from flydigi.domain.devices import Driver, OperationCancelled
from flydigi.drivers import apex_profiles, vader5
from flydigi.mock.apex6 import build_pad
from flydigi.runtime import gpa6_jobs as jobs
from flydigi.runtime.gpa6_sessions import ApexSession, VaderSession


class SharedJobs(MockBusTests):
    def exercise(self, spec):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [spec]}))
        pad = mock.instance("mock:pad0")
        vader = spec["code"] == "f5"
        driver = Driver.VADER5 if vader else Driver.APEX6
        calls = []
        sessions = set()
        dispatch = jobs.dispatch

        def observe(request, session):
            result = dispatch(request, session)
            calls.append((get_ident(), request, result))
            sessions.add(type(session))
            return result

        app = App()
        self.addCleanup(app.shutdown)
        nav = app.navigation
        editor = app.vader5 if vader else app.profile

        def idle():
            until(lambda: not worker._pending)

        with patch.object(jobs, "dispatch", observe):
            nav.activate()
            app.start()
            worker = app.thread.worker
            until(lambda: editor.editable if vader else editor.canApply and app.lighting.canWrite and app.settings.loaded)
            app.selection.info_timer.stop()
            app.selection.devices_timer.stop()
            idle()
            self.assertTrue(any(isinstance(r.operation, jobs.Read) for _, r, _ in calls))
            calls.clear()
            pad.history = deque()
            app.pollProfile()
            idle()
            self.assertEqual([type(r.operation) for _, r, _ in calls], [jobs.Poll])
            self.assertNotIn(0xa3, [cmd for cmd, _ in pad.history])

            if vader:
                editor.switchSlot(editor.revision, 2)
            else:
                editor.select(1)
            idle()
            self.assertEqual((pad.slot, editor.nativeConfig.cfg_id), (1, 1))
            wanted = not (editor.settings["quick_switch"] if vader else app.settings.quickSwitch)
            if vader:
                editor.writeSetting("quick_switch", wanted)
            else:
                app.settings.quickSwitch = wanted
            idle()
            self.assertEqual(editor.settings["quick_switch"] if vader else app.settings.quickSwitch, wanted)
            before = pad.ram(4), pad.ram(5)
            if vader:
                editor.setLight("mode", 2)
            else:
                app.lighting.effect = 2
            nav.proceed(nav.requestNativeWrite(editor.native, True, False))
            idle()
            self.assertNotEqual(pad.ram(4), before[0])
            self.assertEqual(pad.ram(5), before[1])
            (editor.buttons if vader else editor.nativeButtons).addAction()
            nav.proceed(nav.requestNativeWrite(editor.native, False, True))
            idle()
            self.assertNotEqual(pad.ram(5), before[1])
            commands = [cmd for cmd, _ in pad.history]
            for cmd in (0xa0, 0xa2, 0xa7):
                self.assertEqual(commands.count(cmd), 1, hex(cmd))
            effects = []
            for thread, request, result in calls:
                self.assertNotEqual(thread, get_ident())
                self.assertIsInstance(request, jobs.NativeRequest)
                self.assertEqual((request.driver, request.uid), (driver, pad.uid))
                op = request.operation
                if isinstance(op, jobs.Poll):
                    self.assertIsInstance(result, jobs.Status)
                elif isinstance(op, jobs.Setting):
                    self.assertIsInstance(result, jobs.Observation)
                    self.assertTrue(result.confirmed)
                    effects.append("setting")
                else:
                    self.assertIsInstance(result, jobs.Profile)
                    self.assertEqual(result.snapshot.uid, pad.uid)
                    if isinstance(op, EditorWrite):
                        effects.append((op.lighting, op.save))
                    elif isinstance(op, jobs.Switch):
                        effects.append("switch")
            self.assertEqual(effects, ["switch", "setting", (True, False), (False, True)])

            # Use the production queue and gate. Stub both final effect
            # adapters so no real input device or rumble effect is opened.
            calls.clear()
            capture = "flydigi.vader5_live.record" if vader else "flydigi.drivers.native_live.record_apex"
            rumble = "flydigi.vader5_live.test_vibration" if vader else "flydigi.drivers.feedback.ProfileVibrationTest"
            with patch(capture, return_value=None) as record, patch(rumble) as vibrate, \
                    patch("flydigi.drivers.native_live.refresh_rumble"):
                for action, run in (("record", record), ("vibration", vibrate)):
                    if vader:
                        editor.startLive(editor.revision, action)
                        stop = editor._pending.stop
                    else:
                        stop = Event()
                        selector = "uid:" + pad.uid
                        if action == "record":
                            worker.record_macro(30, selector, pad.slot, stop)
                        else:
                            worker.test_vibration(selector, pad.slot, stop)
                    idle()
                    run.assert_called_once()
                    self.assertIs(run.call_args.args[0], pad)
                    self.assertIs(run.call_args.kwargs["stop"], stop)
            self.assertEqual([type(req.operation) for _, req, _ in calls], [jobs.Record, jobs.Vibration])
            for _, req, result in calls:
                self.assertEqual((req.uid, req.operation.slot), (pad.uid, 1))
                self.assertIsInstance(result, jobs.Effect)
            self.assertEqual(sessions, {VaderSession if vader else ApexSession})

    def test_apex(self):
        self.exercise(VARIANTS[1])

    def test_vader(self):
        self.exercise(VARIANTS[2])

    def test_wrong_driver_and_review_shape_refused_without_io(self):
        for spec in VARIANTS:
            with self.subTest(spec=spec):
                ctrl = build_pad("mock:pad0", 0, spec)
                vader = spec["code"] == "f5"
                driver = Driver.VADER5 if vader else Driver.APEX6
                wrong = Driver.APEX6 if vader else Driver.VADER5
                pad = (vader5.Gpa6Vader5 if vader else apex_profiles.Apex6)(ctrl, ctrl.uid)
                before = pad.read().freeze()
                ctrl.history = deque()
                options = dict(cancelled=Event(), dispatched=Event()) if vader else dict(check_cancelled=lambda: None)
                adapter = VaderSession if vader else ApexSession
                session = adapter(pad, publish_recovery=lambda _: self.fail("unexpected recovery"), **options)
                # Keep the correct session, driver and full UID but supply
                # a pad with the opposite implementation on the same handle.
                other_pad = (apex_profiles.Apex6 if vader else vader5.Gpa6Vader5)(ctrl, ctrl.uid)
                mismatched = replace(session, pad=other_pad)
                for op in (jobs.Poll(), jobs.Read(), jobs.Switch(before, 2)):
                    with self.assertRaises(identity.WrongDevice):
                        jobs.dispatch(jobs.NativeRequest(driver, ctrl.uid, op), mismatched)
                    with self.assertRaises(identity.WrongDevice):
                        jobs.dispatch(jobs.NativeRequest(wrong, ctrl.uid, op), session)
                with self.assertRaises(identity.WrongDevice):
                    jobs.dispatch(jobs.NativeRequest(driver, "aa" * 16, jobs.Poll()), session)
                # Even a matching prefix is not an authority for a poll.
                prefix = ctrl.uid[:-2]
                with self.assertRaises(identity.WrongDevice):
                    jobs.dispatch(jobs.NativeRequest(driver, prefix, jobs.Poll()),
                                  replace(session, pad=type(pad)(ctrl, prefix)))
                change = SettingChange(ctrl.uid, "quick_switch", False)
                wrong_setting = jobs.Setting(change, None if vader else replace(before, uid="aa" * 16))
                settings_session = session if vader else replace(
                    session, cancelled=Event(), dispatched=Event(), check_cancelled=None)
                with self.assertRaises((ValueError, identity.WrongDevice)):
                    jobs.dispatch(jobs.NativeRequest(driver, ctrl.uid, wrong_setting), settings_session)
                # A mixed lifetime would silently ignore one of the
                # retirement checks inside the settings transaction.
                setting = jobs.Setting(change, before) if vader else jobs.CurrentSetting(change)
                with self.assertRaises(ValueError):
                    jobs.dispatch(jobs.NativeRequest(driver, ctrl.uid, setting),
                                  replace(settings_session, check_cancelled=lambda: None))
                if not vader:
                    with self.assertRaises(ValueError):
                        jobs.dispatch(jobs.NativeRequest(driver, ctrl.uid, replace(setting, save=True)),
                                      settings_session)
                    with self.assertRaises(ValueError):
                        jobs.dispatch(jobs.NativeRequest(driver, ctrl.uid, setting),
                                      replace(settings_session, dispatched=None))
                other = replace(before, uid="aa" * 16)
                with self.assertRaises(identity.WrongDevice):
                    jobs.dispatch(jobs.NativeRequest(driver, ctrl.uid, jobs.Switch(other, 2)), session)
                switch = jobs.NativeRequest(driver, ctrl.uid, jobs.Switch(before, 2))
                with self.assertRaises(ValueError):
                    jobs.dispatch(switch, replace(session, publish_recovery=None))
                with self.assertRaises(ValueError):
                    jobs.dispatch(switch, replace(session, check_cancelled=None, cancelled=None))
                settings_session.cancelled.set()
                with self.assertRaises(OperationCancelled):
                    jobs.dispatch(jobs.NativeRequest(driver, ctrl.uid, setting), settings_session)
                self.assertFalse(ctrl.history)


if __name__ == "__main__":
    unittest.main()
