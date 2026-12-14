#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Trace GPA6 desktop jobs from Qt submission to verified dispatch."""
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

            owner = nav.currentGpa6
            self.assertIs(owner, editor.gpa6Controller)
            telemetry = []
            app.requestInfo.connect(lambda: telemetry.append("info"))
            app.requestTransport.connect(lambda: telemetry.append("transport"))
            nav.requestProfile(-1)
            idle()
            self.assertEqual(telemetry, [] if vader else ["info", "transport"])
            self.assertIsInstance(calls[-1][1].operation, jobs.Read)
            telemetry.clear()
            owner.switch(1, owner.revision)
            idle()
            self.assertEqual((pad.slot, owner.active_slot, editor.gpa6Config.cfg_id), (1, 1, 1))
            self.assertIsNone(app.profile.slots.stored(1))
            settings = owner.featureProperties("device")["editor"]
            wanted = not settings.values["quick_switch"]
            before_settings = owner.session.baseline
            settings.write("quick_switch", wanted)
            idle()
            self.assertEqual(settings.values["quick_switch"], wanted)
            self.assertEqual(owner.session.baseline.global_data, pad.ram(1))
            before = pad.ram(4), pad.ram(5)
            owner.featureProperties("lighting")["lights"].effect = 2
            nav.proceed(nav.requestGpa6Write(owner, True, False))
            idle()
            self.assertNotEqual(pad.ram(4), before[0])
            self.assertEqual(pad.ram(5), before[1])
            owner.featureProperties("buttons")["editor"].addAction()
            nav.proceed(nav.requestGpa6Write(owner, False, True))
            idle()
            self.assertNotEqual(pad.ram(5), before[1])
            commands = [cmd for cmd, _ in pad.history]
            for cmd in (0xa0, 0xa2, 0xa7):
                self.assertEqual(commands.count(cmd), 1, hex(cmd))
            effects = []
            for thread, request, result in calls:
                self.assertNotEqual(thread, get_ident())
                self.assertIsInstance(request, jobs.Gpa6Request)
                self.assertEqual((request.driver, request.uid), (driver, pad.uid))
                op = request.operation
                if isinstance(op, jobs.Poll):
                    self.assertIsInstance(result, jobs.Status)
                elif isinstance(op, jobs.Setting):
                    self.assertIs(type(op), jobs.Setting)
                    self.assertIs(op.baseline, before_settings)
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
            self.assertFalse(telemetry)

            # Use the production queue and gate. Stub both final effect
            # adapters so no real input device or rumble effect is opened.
            calls.clear()
            capture = "flydigi.vader5_live.record" if vader else "flydigi.drivers.gpa6_live.record_apex"
            rumble = "flydigi.vader5_live.test_vibration" if vader else "flydigi.drivers.feedback.ProfileVibrationTest"
            with patch(capture, return_value=None) as record, patch(rumble) as vibrate, \
                    patch("flydigi.drivers.gpa6_live.refresh_rumble"):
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
                        jobs.dispatch(jobs.Gpa6Request(driver, ctrl.uid, op), mismatched)
                    with self.assertRaises(identity.WrongDevice):
                        jobs.dispatch(jobs.Gpa6Request(wrong, ctrl.uid, op), session)
                with self.assertRaises(identity.WrongDevice):
                    jobs.dispatch(jobs.Gpa6Request(driver, "aa" * 16, jobs.Poll()), session)
                # Even a matching prefix is not an authority for a poll.
                prefix = ctrl.uid[:-2]
                with self.assertRaises(identity.WrongDevice):
                    jobs.dispatch(jobs.Gpa6Request(driver, prefix, jobs.Poll()),
                                  replace(session, pad=type(pad)(ctrl, prefix)))
                change = SettingChange(ctrl.uid, "quick_switch", False)
                wrong_setting = jobs.Setting(change, None if vader else replace(before, uid="aa" * 16))
                settings_session = session if vader else replace(
                    session, cancelled=Event(), dispatched=Event(), check_cancelled=None)
                with self.assertRaises((ValueError, identity.WrongDevice)):
                    jobs.dispatch(jobs.Gpa6Request(driver, ctrl.uid, wrong_setting), settings_session)
                # A mixed lifetime would silently ignore one of the
                # retirement checks inside the settings transaction.
                setting = jobs.Setting(change, before) if vader else jobs.CurrentSetting(change)
                with self.assertRaises(ValueError):
                    jobs.dispatch(jobs.Gpa6Request(driver, ctrl.uid, setting),
                                  replace(settings_session, check_cancelled=lambda: None))
                if not vader:
                    with self.assertRaises(ValueError):
                        jobs.dispatch(jobs.Gpa6Request(driver, ctrl.uid, replace(setting, save=True)),
                                      settings_session)
                    with self.assertRaises(ValueError):
                        jobs.dispatch(jobs.Gpa6Request(driver, ctrl.uid, setting),
                                      replace(settings_session, dispatched=None))
                other = replace(before, uid="aa" * 16)
                with self.assertRaises(identity.WrongDevice):
                    jobs.dispatch(jobs.Gpa6Request(driver, ctrl.uid, jobs.Switch(other, 2)), session)
                switch = jobs.Gpa6Request(driver, ctrl.uid, jobs.Switch(before, 2))
                with self.assertRaises(ValueError):
                    jobs.dispatch(switch, replace(session, publish_recovery=None))
                with self.assertRaises(ValueError):
                    jobs.dispatch(switch, replace(session, check_cancelled=None, cancelled=None))
                settings_session.cancelled.set()
                with self.assertRaises(OperationCancelled):
                    jobs.dispatch(jobs.Gpa6Request(driver, ctrl.uid, setting), settings_session)
                self.assertFalse(ctrl.history)


if __name__ == "__main__":
    unittest.main()
