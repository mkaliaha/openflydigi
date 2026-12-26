#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the real shell with temporary DSP files and a harmless child process."""
import json
from pathlib import Path
from threading import Event
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import test_shell as shell
from tests.test_xhaptics_profiles import ProfileFixture
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QWindow
from PySide6.QtTest import QTest
from flydigi import ds5_session, dsmode, games, gpa6, mock
from flydigi import xhaptics_desktop as desktop, xhaptics_games, xhaptics_profiles as profiles
from flydigi.storage import trigger_tuning
from gui.models.xhaptics import edit

shell.QQuickStyle.setStyle("org.kde.desktop")
QT = shell.QApplication.instance() or shell.QApplication([])


class EditorTests(ProfileFixture):
    def test_one_catalog_snapshot_per_operation(self):
        path = self.base.parents[1] / "catalog.json"
        digest = "a" * 64
        package = dict(revision="1", sha256=digest, downloadUrl=f"{xhaptics_games.CDN}42/{digest}/game.zip")
        entry = dict(gid=42, enGameName="Sample", processGameName="Sample",
                     profilePackagesV1={"realtime-audio": package})
        field = "trigger.mix.trigger.gain"
        for action, downloaded in [("load", ""), ("set", ""), ("load", "game")]:
            with self.subTest(action=action, downloaded=downloaded):
                entry["processGameNames"] = [action + downloaded + ".exe"]
                path.write_text(json.dumps(dict(status=0, data=[entry])))
                with patch.object(xhaptics_games, "catalog", wraps=xhaptics_games.catalog) as read, \
                        patch.object(games, "process_index", wraps=games.process_index) as index:
                    data = edit("42", "", action, field, .6, downloaded=downloaded)
                read.assert_called_once()
                index.assert_called_once()
                self.assertEqual(data["aliases"], (action + downloaded,))
                self.assertEqual(data["values"][field], .3 if action == "load" and not downloaded else .6)
                if downloaded:
                    self.assertIn("shared defaults", data["notice"])


class PageTests(ProfileFixture):
    def setUp(self):
        super().setUp()
        shell.WARNINGS.clear()
        for context in (shell.isolated_pad_bus("k6", "k5"),
                        patch.object(ds5_session, "_directory", return_value=self.base.parent / "relays"),
                        patch.object(desktop, "streams", return_value=[
                            dict(serial="12", label="Silent"), dict(serial="34", label="Example")]),
                        patch.object(desktop, "voice_status", return_value="Unavailable")):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.pad = mock.instance("mock:pad0")
        self.app, self.engine, self.window = shell.load_shell(QT)
        self.addCleanup(self.close_shell)
        self.model = self.app.xhaptics
        self.until(lambda: self.app.padReady and self.app.profile.loaded)
        self.open_page()

    def close_shell(self):
        self.app.shutdown()
        # Destroy this window and its popups on the GUI thread before the
        # next test starts processing events with a new QML engine.
        self.engine.deleteLater()
        QT.sendPostedEvents(self.engine, QEvent.Type.DeferredDelete)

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

    def test_game_streams_refresh_and_ignore_late_global_results(self):
        ready, release = Event(), Event()
        firefox = dict(serial="12", label="Firefox")
        game = dict(serial="45", label="Game")
        rows = []

        def scan(process, aliases):
            self.assertEqual(aliases, ())
            if process is None:
                ready.set()
                release.wait(3)
                return [firefox]
            self.assertEqual(process, "Example.exe")
            return list(rows)

        with patch.object(desktop, "streams", side_effect=scan):
            self.model.pollStreams()
            self.assertTrue(ready.wait(1))
            self.change("add", "Example", "Example.exe")
            release.set()
            self.until(lambda: not self.model._scanning)
            picker = self.control("xhStream")
            self.assertEqual(picker.property("count"), 0)
            self.assertFalse(self.control("xhPlay").property("enabled"))
            rows.append(game)
            self.until(lambda: picker.property("currentText") == "Game")
            self.assertEqual(self.model.sources["serial"], "45")
            rows.insert(0, dict(serial="46", label="Other game stream"))
            self.model.pollStreams()
            self.until(lambda: picker.property("count") == 2)
            self.assertEqual(picker.property("currentText"), "Game")
            self.change("select", "default")
            self.until(lambda: picker.property("currentText") == "Firefox")
            self.assertFalse(shell.WARNINGS)

    def test_downloads_reload_catalog_and_protect_telemetry_only_entries(self):
        root = self.base.parents[1]
        tool = root / "tools/fetch-configs"
        tool.parent.mkdir()
        digest = "a" * 64
        package = dict(revision="1", sha256=digest,
                       downloadUrl=f"https://api-web.cdn.flydigi.com/realtime-audio/42/{digest}/game.zip")
        catalog = dict(status=0, data=[
            dict(gid=42, enGameName="Sample", processGameName="Sample", processGameNames=["Alt.exe"],
                 profilePackagesV1={"realtime-audio": package}),
            dict(gid=3230, enGameName="ForzaHorizon6", processGameName="ForzaHorizon6", isRacingTelemetry=1)])
        tool.write_text("import sys, pathlib\n"
                        "if sys.argv[1:] == ['--xhaptics-list']:\n"
                        f"    pathlib.Path({str(root / 'catalog.json')!r}).write_text({json.dumps(catalog)!r})\n"
                        "elif sys.argv[1:] == ['--xhaptics']:\n"
                        "    sys.exit('Offline')\n"
                        "else: assert sys.argv[1:] == ['--xhaptics-game', '42']\n")
        with patch.object(desktop, "ROOT", root):
            dialog = self.control("xhDownloads")
            dialog.open()
            self.until(lambda: dialog.property("visible"))
            warning = self.control("xhDownloadWarning")
            self.until(lambda: warning.property("visible"))
            self.assertEqual(warning.property("text"), self.app.downloadWarning)
            dialog.findChild(shell.QObject, "xhUpdateList").click()
            self.until(lambda: not self.model.editor["busy"])
            self.assertEqual(self.model.editor["catalogCount"], 2)
            self.assertIn("2 games", self.model.editor["notice"])
            self.change("select", "3230")
            self.assertTrue(self.model.editor["telemetry"])
            self.assertFalse(dialog.findChild(shell.QObject, "xhGetGame").property("enabled"))
            self.assertEqual(profiles.Profile("3230").path.name, "3230.json")
            self.model.download("game")
            self.assertFalse(self.model.editor["busy"])
            with patch.object(desktop, "streams", return_value=[]) as streams:
                self.change("select", "42")
                self.until(lambda: not self.model._scanning)
                streams.assert_called_with("Sample", ("alt",))
            self.model.download("game")
            self.until(lambda: not self.model.editor["busy"])
            self.assertIn("shared defaults", self.model.editor["notice"])
            self.model.download("presets")
            self.until(lambda: not self.model.editor["busy"])
            self.assertEqual(self.model.editor["error"], "Offline")
            self.assertEqual(self.model.editor["game"], "42")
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

    def horizon_catalog(self):
        root = self.base.parents[1]
        digest = "a" * 64
        audio = dict(revision="1", sha256=digest,
                     downloadUrl=f"https://api-web.cdn.flydigi.com/realtime-audio/42/{digest}/game.zip")
        racing = dict(revision="2", sha256=digest,
                      downloadUrl="https://api-web.cdn.flydigi.com/pcspacegame/2026/08/02/" + "a"*32 + ".zip")
        (root / "catalog.json").write_text(json.dumps(dict(status=0, data=[
            dict(gid=42, enGameName="Onimusha", profilePackagesV1={"realtime-audio": audio}),
            dict(gid=3230, enGameName="Forza Horizon 6", processGameName="ForzaHorizon6", isRacingTelemetry=1,
                 profilePackages={"racing-telemetry": racing})])))
        return root

    def test_horizon_warning_offers_each_missing_download_and_clears_after_install(self):
        root = self.horizon_catalog()
        tool = root / "tools/fetch-configs"
        tool.parent.mkdir()
        tool.write_text("import sys, pathlib\n"
                        f"folder = pathlib.Path({str(root / 'racing')!r})\n"
                        "folder.mkdir(exist_ok=True)\n"
                        "if sys.argv[1:] == ['--xhaptics']:\n"
                        "    (folder / 'samples.bin').write_bytes(bytes(800))\n"
                        "else:\n"
                        "    assert sys.argv[1:] == ['--xhaptics-game', '3230']\n"
                        "    (folder / '3230.json').touch()\n")
        self.change("select", "3230")
        warning = self.control("xhRacingWarning")
        action = self.control("xhRacingDownload")
        self.assertIn("Horizon 4, 5 and 6", self.control("xhGetPresets").property("description"))
        self.assertIn("Forza Horizon 6 only", self.control("xhGetGame").property("description"))
        with patch.object(desktop, "ROOT", root):
            for kind, label in (("presets", "Download shared presets (61 MB)"), ("game", "Download racing presets")):
                self.assertTrue(warning.property("visible"))
                self.assertIn(self.app.downloadWarning, warning.property("text"))
                self.assertIn("racing presets", warning.property("text"))
                self.assertEqual("shared presets" in warning.property("text"), kind == "presets")
                self.assertEqual(action.property("text"), label)
                self.assertFalse(self.control("xhPlay").property("enabled"))
                self.assertFalse(self.control("xhAuto").property("enabled"))
                action.trigger(warning)
                self.assertEqual(self.model.editor["fetching"], kind)
                self.assertFalse(action.property("enabled"))
                self.until(lambda: not self.model.editor["busy"])
                self.assertFalse(self.model.editor["error"])
        self.assertFalse(warning.property("visible"))
        self.assertTrue(self.control("xhPlay").property("enabled"))
        self.assertTrue(self.control("xhAuto").property("enabled"))
        self.assertFalse(shell.WARNINGS)

    def test_horizon_manual_and_auto_use_the_selected_racing_preset(self):
        root = self.horizon_catalog()
        self.change("select", "3230")
        self.assertEqual(self.model.editor["mode"], "balanced")
        self.assertFalse(self.control("xhStream").property("visible"))
        self.assertFalse(self.control("xhPlay").property("enabled"))
        self.assertTrue(self.control("xhGetGame").property("enabled"))
        (root / "racing").mkdir()
        (root / "racing/3230.json").touch()
        bank = root / "racing/samples.bin"
        self.change("load")
        warning = self.control("xhRacingWarning")
        self.assertIn("shared racing samples are missing", warning.property("text"))
        bank.write_bytes(bytes(704))
        self.change("load")
        self.assertFalse(self.model.editor["racingReady"])
        self.assertTrue(warning.property("visible"))
        self.assertIn("outdated", warning.property("text"))
        self.assertEqual(self.control("xhRacingDownload").property("text"), "Update shared presets (61 MB)")
        self.assertFalse(self.control("xhPlay").property("enabled"))
        self.assertFalse(self.control("xhAuto").property("enabled"))
        self.change("racing", "", "audio")
        self.assertFalse(warning.property("visible"))
        self.change("racing", "", "balanced")
        self.assertTrue(warning.property("visible"))
        bank.write_bytes(bytes(800))
        self.base.unlink()  # UDP works without the shared audio mix.
        self.change("load")
        self.assertFalse(warning.property("visible"))
        self.assertFalse(self.model.editor["error"])
        self.control("xhHorizonMode").activated.emit(1)
        self.until(lambda: self.model.editor["mode"] == "enhanced")
        self.change("auto", "", True)
        selector = self.app.devices.pad
        self.assertIn("3230", desktop.automatic()[selector])
        self.assertEqual(desktop.racing_modes()[selector]["3230"], "enhanced")
        with patch.object(desktop, "command", return_value=[sys.executable, "-c", "import time; time.sleep(20)"]) as cmd:
            self.control("xhPlay").click()
            self.until(lambda: self.model.running)
            cmd.assert_called_once_with(selector, "3230", "enhanced", True, True)
            self.model.stop()
            self.until(lambda: not self.model.running)
        self.change("racing", "", "audio")
        self.assertTrue(self.control("xhStream").property("visible"))
        self.assertIn("fetch-configs", self.model.editor["error"])
        self.assertFalse(shell.WARNINGS)

    def test_base_apex6_manual_uses_triggers_for_udp_and_audio(self):
        root = self.horizon_catalog()
        (root / "racing").mkdir()
        (root / "racing/3230.json").touch()
        (root / "racing/samples.bin").write_bytes(bytes(800))
        self.pad.features &= ~(1 << gpa6.FEATURES.index("haptic_grip"))
        self.app.devices.refresh()
        # A changed actuator set retires the handle even if the UUID is unchanged.
        self.until(lambda: self.app.padReady and not self.control("xhGrips").property("visible"))
        self.change("select", "3230")
        picker = self.control("xhHorizonMode")
        self.assertTrue(picker.property("visible"))
        with patch.object(self.model._process, "start") as launch:
            for index, preset in enumerate(("balanced", "enhanced")):
                picker.activated.emit(index)
                self.until(lambda: not self.model.editor["busy"] and self.model.editor["mode"] == preset)
                self.control("xhPlay").click()
                argv = launch.call_args.args[1]
                self.assertIn("forza-play", argv)
                self.assertEqual(argv[argv.index("--preset") + 1], preset)
                self.assertEqual((self.model.output["grips"], self.model.output["triggers"]), (False, True))
                launch.reset_mock()
            self.change("auto", "", True)
            self.assertEqual(desktop.racing_modes()[self.app.devices.pad]["3230"], "enhanced")
            picker.activated.emit(2)
            self.until(lambda: self.model.editor["mode"] == "audio" and self.control("xhPlay").property("enabled"))
            self.assertTrue(self.control("xhTriggers").property("visible"))
            self.assertFalse(self.control("xhGrips").property("visible"))
            self.control("xhPlay").click()
            argv = launch.call_args.args[1]
            self.assertIn("fusion-play", argv)
            self.assertIn("--no-grips", argv)
            self.assertNotIn("--no-triggers", argv)

    def focus_game(self):
        self.until(lambda: not self.app.thread.worker._pending)
        game = QWindow()
        self.addCleanup(game.close)
        game.show()
        game.requestActivate()
        selection = self.app.selection
        self.until(lambda: selection.nodes_timer.isActive())
        self.assertTrue(self.window.isVisible())
        self.assertFalse(selection.info_timer.isActive() or selection.devices_timer.isActive())
        self.pad.history.clear()

    def focus_app(self):
        self.window.requestActivate()
        selection = self.app.selection
        self.until(lambda: selection.info_timer.isActive() and selection.devices_timer.isActive()
                   and not selection.scan_pending and not self.app.thread.worker._pending)
        self.assertFalse(selection.nodes_timer.isActive())

    def test_unfocused_window_only_watches_nodes_and_refreshes_on_return(self):
        self.window.openSection(shell.ALL_SECTIONS.index("Controller"))
        self.focus_game()
        self.pad.change_profile(1)
        self.pad._info_status = bytes((3, 0, 0, 0))
        selection = self.app.selection
        # A late timer or session notification must not restart a deep scan.
        with patch("flydigi.registry.probe") as probe:
            selection.info_timer.timeout.emit()
            selection.devices_timer.timeout.emit()
            self.app.devices.refresh()
            self.app.pollProfile()
            selection.nodes_timer.timeout.emit()
            self.until(lambda: not selection.scan_pending and not self.app.thread.worker._pending)
            probe.assert_not_called()
        self.assertFalse(self.pad.history)
        self.assertEqual(self.app.profile.cfgId, 0)
        self.focus_app()
        self.assertIn(4, [cmd for cmd, _ in self.pad.history])
        self.assertEqual(self.app.device.battery, 3)
        self.assertEqual(self.app.profile.cfgId, 1)
        self.assertFalse(shell.WARNINGS)

    def test_unfocused_unplug_retires_selection_and_reconnect_verifies_draft(self):
        selector = self.app.devices.pad
        profile = self.app.profile
        profile.gpa6Buttons.addAction()
        draft = profile.gpa6Config.freeze()
        self.focus_game()
        mock.entry_for(self.pad.path)["present"] = False
        self.app.selection.nodes_timer.timeout.emit()
        self.until(lambda: not self.app.padReady and not self.app.thread.worker._pending)
        self.assertEqual(self.app.devices.pad, selector)
        self.assertFalse(profile.canApply)
        mock.entry_for(self.pad.path)["present"] = True
        self.app.selection.nodes_timer.timeout.emit()
        self.until(lambda: not self.app.selection.scan_pending)
        self.assertFalse(self.app.padReady or self.pad.history)
        self.focus_app()
        self.assertTrue(self.app.padReady and profile.dirty and profile.canApply)
        self.assertEqual(self.app.devices.pad, selector)
        self.assertEqual(profile.gpa6Config.freeze(), draft)
        self.assertFalse(shell.WARNINGS)

    def test_capture_refresh_keeps_the_busy_controller_and_stop_action(self):
        picker = self.app.devices
        selector = picker.pad
        controller = self.app.navigation.currentGpa6
        self.app.profile.gpa6Buttons.addAction()
        self.assertTrue(controller.dirty)
        playback = dict(path=self.pad.path, game="default", stream="12",
                        model=picker.currentLabel, features=dict(trigger_haptic=True, haptic_grip=True))
        child = [sys.executable, "-c", "import time; print('Capturing Example', flush=True); time.sleep(20)"]
        # The renderer holds the pad while the HID thread rescans. Only the
        # playback record has the UUID and actuator flags during this scan.
        with patch.object(desktop, "command", return_value=child), \
                ds5_session.claim(selector, route=ds5_session.APEX6, playback=playback), self.pad.claim():
            self.control("xhPlay").click()
            self.until(lambda: picker.entry(0).get("playback") and not self.app.selection.pending_selections)
            self.assertIsNone(picker.entry(0)["device_type"])
            self.assertEqual(picker.pad, selector)
            self.assertTrue(self.model.running)
            self.assertIn("xHaptics", self.window.property("drawerSections").toVariant())
            self.assertIn("DualSense", self.window.property("drawerSections").toVariant())
            self.assertEqual(self.window.property("openPageTitle"), "xHaptics")
            self.assertEqual(self.control("deviceSummary").property("text"), playback["model"])
            self.assertEqual(self.control("batteryLabel").property("text"), "xHaptics active")
            self.assertIs(self.app.navigation.currentGpa6, controller)
            self.assertIsNone(picker.selected_target())
            self.assertFalse(self.app.padReady or controller.canWriteProfile or self.app.dsmode.canStart)
            self.focus_game()
            self.app.selection.nodes_timer.timeout.emit()
            self.until(lambda: not self.app.selection.scan_pending)
            self.focus_app()
            self.assertTrue(self.model.running)
            self.assertFalse(self.pad.history)
            # A second scan can miss the node entirely during shutdown.
            with patch.object(mock, "nodes", return_value=[]):
                picker.refresh()
                self.until(lambda: picker.count == 1 and not self.app.selection.scan_pending)
                self.assertEqual(picker.pad, selector)
                self.assertEqual(self.window.property("openPageTitle"), "xHaptics")
                self.assertIsNone(picker.selected_target())
            play = self.control("xhPlay")
            self.assertTrue(play.property("enabled"))
            self.assertEqual(play.property("text"), "Stop")
            play.click()
        self.until(lambda: not self.model.running and self.app.padReady and controller.ready)
        self.assertEqual(picker.pad, selector)
        self.assertTrue(controller.dirty)
        self.assertNotEqual(self.control("batteryLabel").property("text"), "xHaptics active")
        self.assertEqual(self.window.property("openPageTitle"), "xHaptics")
        self.assertTrue(self.control("xhPlay").property("enabled"))
        self.assertFalse(shell.WARNINGS)

    def test_external_playback_keeps_diagnostics_without_taking_over_the_player(self):
        picker = self.app.devices
        selector = picker.pad
        # A running older helper reports the actuator flags but no model.
        playback = dict(path=self.pad.path, game="3230", stream="UDP 5300")
        with ds5_session.claim(selector, route=ds5_session.APEX6, playback=playback) as publish, self.pad.claim():
            picker.refresh()
            self.until(lambda: picker.capabilities.get("playback") == playback)
            self.assertFalse(self.model.running or self.app.padReady)
            self.assertEqual(self.window.property("openPageTitle"), "xHaptics")
            self.assertFalse(self.control("xhPlay").property("enabled"))
            playback["features"] = dict(trigger_haptic=True, haptic_grip=False)
            publish()
            picker.refresh()
            self.until(lambda: picker.capabilities.get("playback") == playback)
            self.assertTrue(self.control("xhTriggers").property("visible"))
            self.assertFalse(self.control("xhGrips").property("visible"))
            self.app.devices.select(1)
            self.assertNotIn("xHaptics", self.window.property("drawerSections").toVariant())
            self.app.devices.select(0)
            self.assertIn("xHaptics", self.window.property("drawerSections").toVariant())
            self.assertFalse(self.app.padReady)
        picker.refresh()
        self.until(lambda: self.app.padReady and picker.pad == selector)
        self.assertFalse(shell.WARNINGS)

    def test_isolated_mock_bus_does_not_import_host_playback(self):
        playback = dict(path="/dev/hidraw42", game="default", stream="34")
        with ds5_session.claim("uid:" + "ab" * 16, route=ds5_session.APEX6, playback=playback):
            self.app.devices.refresh()
            self.until(lambda: not self.app.selection.scan_pending)
            self.assertEqual(self.app.devices.count, 2)

    def test_dualsense_keeps_both_pages_on_busy_apex6(self):
        self.check_relay(ds5_session.APEX6, self.pad.claim())

    def test_sleeping_apex5_keeps_only_its_own_relay_controls(self):
        self.app.devices.select(1)
        self.until(lambda: self.app.padReady and self.app.profile.loaded and not self.app.switchingPad)
        self.check_relay(ds5_session.LEGACY, patch.object(mock, "nodes", return_value=[]))

    def check_relay(self, route, unavailable):
        picker = self.app.devices
        selector = picker.pad
        controller = self.app.navigation.currentGpa6
        feedback = {"restartable": False, "client_pid": None}

        def sessions():
            return {uid: dict(record, **feedback) for uid, record in ds5_session.active_sessions().items()}

        self.window.openSection(shell.ALL_SECTIONS.index("DualSense"))
        with patch.object(shell.host_client, "sessions", side_effect=sessions), \
                patch.object(dsmode, "restart_controller") as restart, \
                patch.object(shell.host_client, "stop_relay", return_value=True) as stop:
            with ds5_session.claim(selector, route=route, hide_physical=True) as publish, unavailable:
                publish(picker.entry(picker.currentIndex), masked=True)
                picker.refresh()
                self.until(lambda: self.app.dsmode.running and not self.app.padReady
                           and not self.app.selection.scan_pending and not self.app.selection.pending_selections)
                self.assertEqual(picker.pad, selector)
                self.assertIsNone(picker.selected_target())
                self.assertFalse(self.app.dsmode.canStart)
                sections = self.window.property("drawerSections").toVariant()
                self.assertIn("DualSense", sections)
                self.assertEqual(self.window.property("openPageTitle"), "DualSense")
                self.assertEqual("xHaptics" in sections, route is ds5_session.APEX6)
                self.assertIs(self.app.navigation.currentGpa6, controller)
                self.assertEqual(self.control("batteryLabel").property("text"), "DualSense active")
                self.check_feedback_controls(selector, route, feedback, restart)
                stop.assert_not_called()
                if route is ds5_session.APEX6:
                    self.open_page()
                    self.assertFalse(self.control("xhPlay").property("enabled"))
                    self.assertFalse(controller.canWriteProfile)
                    self.window.openSection(shell.ALL_SECTIONS.index("DualSense"))
                toggle = self.control("dsModeToggle")
                self.assertTrue(toggle.property("checked") and toggle.property("enabled"))
                toggle.click()
                self.until(lambda: stop.called and not self.app.dsmode.busy)
                stop.assert_called_once_with(selector)
            picker.refresh()
            self.until(lambda: not self.app.dsmode.running and self.app.padReady)
        self.assertEqual(picker.pad, selector)
        self.assertFalse(shell.WARNINGS)

    def check_feedback_controls(self, selector, route, feedback, restart):
        apply = self.control("dsApply")
        motors = self.control("dsMotorsToggle")
        fusion = self.control("dsFusionTriggersToggle")
        adjustable = self.control("dsAdjustableTriggersToggle")
        tuning = self.control("dsTriggerTuning")
        self.assertFalse(adjustable.property("visible") or tuning.property("visible"))
        mask = self.control("dsHidePhysicalToggle")
        self.assertFalse(motors.property("enabled"))  # An older relay still offers Stop.
        self.assertFalse(fusion.property("enabled"))
        self.assertTrue(self.control("dsFeedbackLocked").property("visible"))
        self.assertFalse(mask.property("enabled"))
        self.assertTrue(mask.property("checked"))
        self.assertTrue(self.control("dsModeToggle").property("enabled"))
        feedback["client_pid"] = 0
        self.app.dsmode.refresh()
        self.until(lambda: self.app.dsmode.waitingForController)
        self.assertIn("Waiting", self.control("dsStatusRow").property("text"))
        hint = self.control("dsFeedbackLocked").property("text")
        self.assertIn(dsmode.attach_command(selector, route), hint)
        self.assertEqual("--experimental-apex6" in hint, route is ds5_session.APEX6)
        self.assertFalse(self.control("dsPadRow").property("visible"))
        self.assertFalse(apply.property("visible"))
        feedback.update(controller_error="Controller exited with status 1.")
        self.app.dsmode.refresh()
        self.until(lambda: "status 1" in self.control("dsFeedbackLocked").property("text"))
        feedback.update(restartable=True, client_pid=42, motors=False, fusion_triggers=False)
        if route is ds5_session.LEGACY:
            feedback["adjustable_triggers"] = False
        self.app.dsmode.refresh()
        self.until(lambda: motors.property("enabled"))
        self.assertFalse(self.control("dsFeedbackLocked").property("visible"))
        self.assertIn("client attached", self.control("dsStatusRow").property("text"))
        self.assertTrue(apply.property("visible"))
        self.assertFalse(apply.property("enabled"))
        self.assertEqual(fusion.property("visible"), route is ds5_session.APEX6)
        self.assertEqual(adjustable.property("visible"), route is ds5_session.LEGACY)
        self.addCleanup(self.app.dsmode._settings.remove, self.app.dsmode._trigger_key)
        if route is ds5_session.APEX6:
            fusion.click()
            options = dict(fusion_triggers=True)
        else:
            adjustable.click()
            self.assertTrue(tuning.property("visible") and apply.property("enabled"))
            adjustable.click()
            self.assertFalse(tuning.property("visible") or apply.property("enabled"))
            adjustable.click()
            options = dict(adjustable_triggers=True)
            editor = self.app.dsmode.triggerTuning
            self.until(lambda: editor.ready)
            self.assertFalse(self.control("dsTuningSave").property("visible"))
            editor.edit("rearm_gap", 12)
            editor.edit("l2_delay_ms", 8)
            editor.edit("r2_delay_ms", 65)
        motors.click()
        restart.assert_not_called()
        self.assertTrue(apply.property("enabled"))
        restart.return_value.poll.return_value = None
        apply.click()
        self.until(lambda: restart.called)
        restart.assert_called_once_with(selector, 42, route, motors=True, **options)
        if route is ds5_session.LEGACY:
            saved = trigger_tuning.load()
            self.assertEqual(saved[0x25].rearm_gap, 12)
            self.assertEqual((saved.l2_delay_ms, saved.r2_delay_ms), (8, 65))
        self.assertFalse(motors.property("enabled") or apply.property("enabled"))
        feedback.update(client_pid=43, motors=True, **options)
        self.app.dsmode.refresh()
        self.until(lambda: not self.app.dsmode.busy)
        self.assertTrue(motors.property("checked"))
        self.assertEqual(tuning.property("visible"), route is ds5_session.LEGACY)
        self.assertTrue(self.app.dsmode._settings.value(self.app.dsmode._trigger_key, False, type=bool))
        self.assertFalse(apply.property("enabled"))
        if route is ds5_session.LEGACY:
            # Tuning alone uses the same Apply action and the new client's PID.
            restart.reset_mock()
            editor.reset(True)
            self.assertTrue(apply.property("enabled"))
            apply.click()
            self.until(lambda: restart.called)
            self.assertEqual(trigger_tuning.load(), trigger_tuning.DEFAULTS)
            restart.assert_called_once_with(selector, 43, route, motors=True, **options)
            feedback.update(client_pid=44)
            self.app.dsmode.refresh()
            self.until(lambda: not self.app.dsmode.busy)
            self.assertFalse(apply.property("enabled"))
        self.assertFalse(mask.property("enabled"))
        self.assertTrue(mask.property("checked") and self.app.dsmode.physicalHidden)

    def test_routing_lifetime_and_switch(self):
        self.assertTrue(self.control("xhConfigurationNotice").property("visible"))
        self.assertTrue(self.control("xhGrips").property("visible"))
        self.pad.features &= ~(1 << gpa6.FEATURES.index("haptic_grip"))
        self.app.devices.refresh()
        # A changed actuator set retires the handle even if the UUID is unchanged.
        self.until(lambda: self.app.padReady and not self.control("xhGrips").property("visible"))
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
            self.until(lambda: any(label.property("visible") for label in
                                   self.window.findChildren(shell.QObject, "xhConfigurationNotice")))
            self.app.devices.select(1)
            self.until(lambda: not self.model.running and self.app.padReady)
            self.assertNotIn("xHaptics", self.window.property("drawerSections").toVariant())
            self.assertFalse(shell.WARNINGS)

    def test_diagnostics_follow_controller_and_retain_summary(self):
        from flydigi import xhaptics_diagnostics as diag
        key = self.app.devices.pad
        argv = desktop.command(key, "default", "34", True, True)
        self.assertEqual(argv[argv.index("--diagnostics") + 1], "Manual")
        with patch.object(diag, "directory", return_value=self.base.parent / "state"):
            with diag.record(key, "Auto", "Example", "34") as log:
                log.data.update(packets=123, input=.75, gripPeak=.2, triggers=False, grips=True, voice=False)
                log.publish()
                self.control("xhTabs").setProperty("currentIndex", 5)
                self.until(lambda: "Running" in self.control("xhSession").property("text"))
                self.assertIn("Packets 123", self.control("xhCounters").property("text"))
                log.event("Fusion packets=123")
            self.until(lambda: "Stopped" in self.control("xhSession").property("text"))
            self.assertIn("Fusion packets=123", self.control("xhLog").property("text"))
            self.control("xhCopyLog").click()
            self.assertEqual(QT.clipboard().text(), self.model.diagnostics["log"])
            self.model.target("uid:" + "ab" * 16, {}, False)
            self.assertEqual(self.model.diagnostics, {})
            self.assertFalse(shell.WARNINGS)

    def test_diagnostics_follow_game_preset_and_new_launch(self):
        from flydigi import xhaptics_diagnostics as diag
        root = self.horizon_catalog()
        key = self.app.devices.pad
        state = root / "state"
        state.mkdir()
        snapshot = state / (key[4:] + ".json")
        # A stopped session from an older helper has only the display name.
        snapshot.write_text(json.dumps(dict(controller=key, game="Onimusha", status="Stopped",
                                            stream="9524", log="previous audio session")))
        with patch.object(diag, "directory", return_value=state):
            self.change("select", "42")
            self.control("xhTabs").setProperty("currentIndex", 5)
            self.until(lambda: self.control("xhLog").property("text") == "previous audio session")
            self.change("select", "3230")
            self.assertFalse(self.control("xhLog").property("visible"))
            self.assertEqual(self.control("xhLog").property("text"), "")
            self.model.pollDiagnostics()
            self.until(lambda: not self.model._reading)
            self.assertFalse(self.model.diagnostics)
            with diag.record(key, "Auto", "3230", "UDP 5300", preset="balanced") as log:
                first = diag.latest(key)
                self.assertEqual((first["gameKey"], first["preset"]), ("3230", "balanced"))
                log.event("balanced drive")
            self.model.pollDiagnostics()
            self.until(lambda: "balanced drive" in self.control("xhLog").property("text"))
            self.change("racing", "", "enhanced")
            self.assertFalse(self.model.diagnostics)
            self.change("racing", "", "audio")
            self.assertFalse(self.model.diagnostics)
            self.change("racing", "", "balanced")
            self.assertTrue(self.model.diagnostics)
            (root / "racing").mkdir()
            (root / "racing/3230.json").touch()
            (root / "racing/samples.bin").write_bytes(bytes(800))
            self.change("load")
            with patch.object(desktop, "command", return_value=[sys.executable, "-c", "import time; time.sleep(20)"]):
                self.model.start("", True, True)
                self.assertTrue(self.model.running)
                self.assertFalse(self.model.diagnostics)
                self.model.pollDiagnostics()
                self.until(lambda: not self.model._reading)
                self.assertFalse(self.model.diagnostics)
                with diag.record(key, "Manual", "3230", "UDP 5300", preset="balanced"):
                    self.model.pollDiagnostics()
                    self.until(lambda: self.model.diagnostics.get("mode") == "Manual")
                    self.assertNotIn("balanced drive", self.control("xhLog").property("text"))
                self.model.stop()
                self.until(lambda: not self.model.running)
        self.assertFalse(shell.WARNINGS)

    def test_structured_capture_and_late_stop(self):
        code = r"""
import os, time
assert os.environ["OPENFLYDIGI_XHAPTICS_EVENTS"] == "1"
os.write(2, b'XH_EVENT {"version":1,"event":"startup"}\nCapturing misleading log\n')
os.write(2, b'XH_EVENT {"version":1,"event":"capture_')
time.sleep(.05)
os.write(2, b'ready","serial":12}\nXH_EVENT {"version":1,"event":"levels","input":0,"gripPeak":1,"triggerPeak":0,"voice":false}\n')
time.sleep(20)
"""
        with patch.object(desktop, "command", return_value=[sys.executable, "-c", code]):
            play = self.control("xhPlay")
            self.assertTrue(play.property("enabled"))
            play.click()
            self.until(lambda: self.model.status == "Capturing stream #12")
            play.click()
            self.until(lambda: not self.model.running)
            self.assertEqual(self.model.status, "Playback stopped")
            play.click()
            self.assertTrue(self.model.running)
            self.assertEqual(play.property("text"), "Stop")
            play.click()
            self.until(lambda: not self.model.running)
            self.assertEqual(self.model.status, "Playback stopped")

    def test_legacy_and_versioned_display_boundaries(self):
        from gui.models.playback_status import PlaybackStatus
        old = PlaybackStatus("12")
        old.receive(b"Capturing Example\n")
        self.assertTrue(old.ready)
        new = PlaybackStatus("12")
        new.receive(b'XH_EVENT {"version":1,"event":"startup"}\nCapturing Example\n')
        new.receive(b'XH_EVENT {"version":1,"event":"capture_ready","serial":34}\n')
        self.assertFalse(new.ready)
        new.receive(b'XH_EVENT {"version":1,"event":"capture_ready","serial":12}\n')
        self.assertFalse(new.ready)
        self.assertIn("different playback stream", new.finished(1))
        failed = PlaybackStatus("12")
        failed.receive(b'XH_EVENT {"version":1,"event":"failure","code":"renderer","message":"lost"}\n')
        failed.receive(b'XH_EVENT {"version":1,"event":"capture_ready","serial":12}', final=True)
        self.assertFalse(failed.ready)
        self.assertEqual(failed.message, "lost")
        self.assertEqual(failed.finished(1), "lost")
        horizon = PlaybackStatus()
        horizon.receive(b'XH_EVENT {"version":1,"event":"waiting"}\n')
        self.assertTrue(horizon.ready)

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
