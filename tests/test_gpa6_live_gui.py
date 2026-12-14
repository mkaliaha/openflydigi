#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the native live controls in the real shell with offline endpoints."""
from threading import Event
import time
import unittest
from unittest.mock import patch

from test_shell import (
    ALL_SECTIONS, STARTED, WARNINGS, QApplication, QMetaObject, QObject, QQuickStyle,
    isolated_pad_bus, load_shell, pump,
)
from test_gpa6_family import VARIANTS


class LiveControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QQuickStyle.setStyle("org.kde.desktop")
        cls.qt = QApplication.instance() or QApplication([])

    def wait(self, condition):
        deadline = time.monotonic() + 4
        while not condition():
            self.assertLess(time.monotonic(), deadline, "Live controls did not settle")
            pump(self.qt, 1)

    def open(self, section):
        self.window.openSection(ALL_SECTIONS.index(section))
        self.wait(lambda: self.window.property("openPageTitle") == section)
        pump(self.qt, 3)

    def item(self, name):
        child = self.window.findChild(QObject, name)
        self.assertIsNotNone(child, name)
        return child

    def invoke(self, name):
        control = self.item(name)
        self.assertTrue(control.property("enabled"), name)
        method = "trigger" if name.endswith("Action") else "click"
        self.assertTrue(QMetaObject.invokeMethod(control, method))
        pump(self.qt, 1)

    def exercise(self, spec):
        with isolated_pad_bus(dict(kind="pad", **spec)):
            previous = len(STARTED)
            warnings = len(WARNINGS)
            try:
                app, engine, self.window = load_shell(self.qt)
                self.window.resize(1020, 1500)
                self.window.show()
                vader = spec["code"] == "f5"
                controller = (app.vader5 if vader else app.profile).native
                self.wait(lambda: controller.editable and controller.ready and not controller.busy)
                self.open("Macros")
                self.record(controller, vader)
                self.open("Vibration")
                self.vibrate(controller, app.navigation)
            finally:
                for app in STARTED[previous:]:
                    app.shutdown()
            self.assertEqual(WARNINGS[warnings:], [])

    def record(self, controller, vader):
        endpoint = "flydigi.vader5_live.record" if vader else "flydigi.drivers.native_live.record_apex"
        macros = controller.profile.macros
        live = controller.live

        def approve():
            self.invoke("nativeRecordMacro")
            self.wait(lambda: self.item("recordDialog").property("visible"))
            self.invoke("recordStartAction")

        started = Event()

        def capture(*args, stop, ready, **kwargs):
            started.set()
            ready()
            if stop.wait(6):
                return [dict(key="a", delay=0, event=1), dict(key="a", delay=20, event=0)]

        with patch(endpoint, side_effect=capture):
            approve()
            self.wait(lambda: started.is_set() and live.ready)
            self.assertEqual(self.item("recordStartAction").property("text"), "Stop")
            self.invoke("recordStartAction")
            self.wait(lambda: not live.running and macros.draftDirty)
            self.assertEqual(macros.stepCount, 2)
            macros.discard()

        self.wait(lambda: not self.item("recordDialog").property("visible"))
        started.clear()

        def preparing(*args, stop, **kwargs):
            started.set()
            stop.wait(6)

        with patch(endpoint, side_effect=preparing) as record:
            approve()
            self.wait(started.is_set)
            self.assertEqual(self.item("recordStartAction").property("text"), "Cancel recording setup")
            self.invoke("recordStartAction")
            self.wait(lambda: not live.running and not self.item("recordDialog").property("visible"))
            self.assertTrue(record.call_args.kwargs["stop"].is_set())
            self.assertFalse(macros.draftDirty)

        # The ID can change without changing the enclosing profile revision.
        with patch(endpoint) as record:
            self.invoke("nativeRecordMacro")
            macros.newId = 42
            self.invoke("recordStartAction")
            self.wait(lambda: not self.item("recordDialog").property("visible"))
            self.assertFalse(live.running)
            record.assert_not_called()

    def vibrate(self, controller, navigation):
        started, stopped = Event(), Event()
        stops = []

        def hold(stop):
            stops.append(stop)
            started.set()
            if stop.wait(6):
                stopped.set()

        # Keep the real queue and stop events. Never open an evdev node.
        with patch("flydigi.vader5_live.test_vibration", side_effect=lambda *a, stop, **kw: hold(stop)), \
                patch("flydigi.drivers.feedback.ProfileVibrationTest"), \
                patch("flydigi.drivers.native_live.refresh_rumble", side_effect=lambda tick, stop, seconds: hold(stop)):
            self.invoke("nativeVibrationTest")
            self.wait(started.is_set)
            self.assertEqual(self.item("nativeVibrationTest").property("text"), "Stop vibration test")
            self.assertFalse(controller.canReload or controller.canSwitch or controller.canWriteProfile)
            self.assertFalse(controller.canWriteLighting or controller.ready)
            self.assertFalse(navigation.requestNativeProfile(controller, 1))
            self.assertFalse(navigation.requestNativeWrite(controller, False, True))
            self.assertFalse(self.item("saveButton").property("enabled"))
            previous = controller.live.operation
            self.invoke("nativeVibrationTest")
            self.wait(lambda: stopped.is_set() and not controller.live.running)
            started.clear()
            stopped.clear()
            self.invoke("nativeVibrationTest")
            self.wait(started.is_set)
            controller.live.stop(previous)
            self.assertFalse(stops[-1].is_set())
            self.assertEqual(controller.live.running, "vibration")
            self.open("Buttons")
            self.wait(lambda: stopped.is_set() and not controller.live.running)

    def test_apex(self):
        self.exercise(VARIANTS[1])

    def test_vader(self):
        self.exercise(VARIANTS[2])


if __name__ == "__main__":
    unittest.main()
