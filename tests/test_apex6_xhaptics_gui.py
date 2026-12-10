#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the real shell with temporary DSP files and a harmless child process."""
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import test_shell as shell
from tests.test_xhaptics_profiles import ProfileFixture
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from flydigi import gpa6, mock, xhaptics_desktop as desktop, xhaptics_profiles as profiles

shell.QQuickStyle.setStyle("org.kde.desktop")
QT = shell.QApplication.instance() or shell.QApplication([])


class PageTests(ProfileFixture):
    def setUp(self):
        super().setUp()
        shell.WARNINGS.clear()
        for context in (shell.isolated_pad_bus("k6", "k5"),
                        patch.object(desktop, "streams", return_value=[
                            dict(serial="12", label="Silent"), dict(serial="34", label="Example")]),
                        patch.object(desktop, "voice_status", return_value="Unavailable")):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.pad = mock.instance("mock:pad0")
        self.app, self.engine, self.window = shell.load_shell(QT)
        self.addCleanup(self.app.shutdown)
        self.model = self.app.xhaptics
        self.until(lambda: self.app.padReady and self.app.profile.loaded)
        self.open_page()

    def until(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            shell.pump(QT, 1)
        self.assertTrue(condition(), str(shell.WARNINGS))

    def open_page(self):
        self.window.openSection(shell.ALL_SECTIONS.index("xHaptics"))
        self.until(lambda: self.model.editor.get("game") and not self.model.editor["busy"]
                   and not self.model.sources["busy"])
        self.assertEqual(self.window.property("openPageTitle"), "xHaptics")
        self.assertFalse(shell.WARNINGS)

    def control(self, name):
        obj = self.window.findChild(shell.QObject, name)
        self.assertIsNotNone(obj, name)
        return obj

    def change(self, action, field="", value=None):
        self.model.change(action, field, value)
        self.until(lambda: not self.model.editor["busy"])

    def test_persistence_validation_and_auto_isolation(self):
        field = "trigger.mix.trigger.gain"
        self.assertFalse(self.control("xhGame").property("wheelEnabled"))
        self.assertEqual(self.model.editor["choices"]["trigger_dsp"], ["trigger_dsp/alternate", "trigger_dsp/test"])
        self.change("add", "Example", "Example.exe")
        self.change("auto", "", True)
        self.control("xhTabs").setProperty("currentIndex", 2)
        switch = self.control("trigger.mix.trigger.enabledSwitch")
        switch.click()
        self.until(lambda: not self.model.editor["busy"])
        self.assertIn("keep at least", self.model.editor["error"])
        self.assertTrue(switch.property("checked"))
        number = self.control(field + "Value")
        number.setProperty("text", "0.6")
        number.editingFinished.emit()
        self.until(lambda: not self.model.editor["busy"])
        self.assertEqual(self.model.editor["values"][field], .6)
        self.change("save", "Night")
        self.change("set", field, -1)
        self.assertIn("invalid", self.model.editor["error"])
        self.assertEqual(self.model.editor["values"][field], .6)
        self.change("reset", field)
        self.assertEqual(self.model.editor["values"][field], .3)
        self.change("restore", "Night")
        self.assertEqual(self.model.editor["values"][field], .6)
        self.change("reset")
        self.assertEqual(desktop.automatic(), {self.app.devices.pad: ["Example"]})
        self.assertEqual(profiles.Profile("default").show(overrides=True), {})
        self.base.unlink()
        self.change("load")
        self.assertIn("fetch-configs", self.model.editor["error"])
        self.assertFalse(self.control("xhPlay").property("enabled"))
        self.assertFalse(shell.WARNINGS)

    def test_slider_drag_and_reset(self):
        field = "trigger.mix.trigger.gain"
        self.control("xhTabs").setProperty("currentIndex", 2)
        shell.pump(QT, 5)
        slider = self.control(field + "Slider")
        self.assertTrue(slider.property("visible"))
        def point(fraction):
            return slider.mapToScene(QPointF(slider.width() * fraction, slider.height() / 2)).toPoint()
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, point(.16))
        QTest.mouseMove(self.window, point(.6))
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, point(.6))
        self.until(lambda: not self.model.editor["busy"])
        self.assertGreater(self.model.editor["values"][field], 1)
        self.control(field + "Reset").click()
        self.until(lambda: not self.model.editor["busy"])
        self.assertEqual(slider.property("value"), .3)

    def test_routing_lifetime_and_switch(self):
        self.assertTrue(self.control("xhGrips").property("visible"))
        self.pad.features &= ~(1 << gpa6.FEATURES.index("haptic_grip"))
        self.app.devices.refresh()
        self.until(lambda: not self.control("xhGrips").property("visible"))
        self.assertTrue(self.control("xhTriggers").property("visible"))
        with patch.object(desktop, "command", return_value=[sys.executable, "-c", "import time; time.sleep(20)"]) as cmd:
            self.model.start("34", True, True)
            cmd.assert_called_once_with(self.app.devices.pad, "default", "34", False, True)
            self.assertTrue(self.model.running)
            self.window.openSection(shell.ALL_SECTIONS.index("Controller"))
            shell.pump(QT, 5)
            self.open_page()
            self.assertEqual(self.control("xhStream").property("currentIndex"), 1)
            self.assertEqual(self.control("xhPlay").property("text"), "Stop")
            self.app.devices.select(1)
            self.until(lambda: not self.model.running and self.app.padReady)
            self.assertNotIn("xHaptics", self.window.property("drawerSections").toVariant())
            self.assertFalse(shell.WARNINGS)

    def test_worker_failure_and_shutdown(self):
        with patch.object(desktop, "command", return_value=[sys.executable, "-c", "raise SystemExit('bad stream')"]):
            self.model.start("12", True, True)
            self.until(lambda: not self.model.running)
            self.assertIn("bad stream", self.model.status)
        with patch.object(desktop, "command", return_value=[sys.executable, "-c", "import time; time.sleep(20)"]):
            self.model.start("12", True, True)
            self.assertTrue(self.model.running)
            self.app.shutdown()
            self.assertFalse(self.model.running)


if __name__ == "__main__":
    unittest.main()
