#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""No bus, processes or audio capture required."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydigi import auto_apex6 as auto, ds5_session, xhaptics_desktop as desktop
from flydigi.runtime.auto_playback import Session

PAD = "uid:" + "ab" * 16
SECOND = "uid:" + "cd" * 16
GAME = dict(key="42", process="Example.exe")


class AutoTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, XDG_CONFIG_HOME=str(root), XDG_STATE_HOME=str(root)))
        stack.enter_context(patch.object(ds5_session, "_directory", return_value=root / "locks"))

    def test_lock_excludes_relays_in_both_directions(self):
        with ds5_session.claim(PAD, route=ds5_session.APEX6, playback={"path": "mock:pad0"}):
            self.assertFalse(ds5_session.current(PAD))
            self.assertEqual(ds5_session.active_sessions(include_hid=True), {})
            self.assertIn(PAD, ds5_session.playback_sessions())
            with self.assertRaises(ValueError), ds5_session.claim(PAD, route=ds5_session.APEX6):
                self.fail()
        with ds5_session.claim(PAD, route=ds5_session.APEX6):
            self.assertEqual(ds5_session.playback_sessions(), {})
            with self.assertRaises(ValueError), ds5_session.claim(PAD, route=ds5_session.APEX6, playback={"path": "other"}):
                self.fail()

    def test_default_off_and_separate_devices(self):
        self.assertEqual(desktop.automatic(), {})
        desktop.set_auto(PAD, "42", True)
        desktop.set_auto(SECOND, "42", True)
        desktop.set_auto(PAD, "42", False)
        self.assertEqual(desktop.automatic(), {SECOND: ["42"]})
        with self.assertRaises(ValueError):
            desktop.set_auto(PAD, "default", True)

    def test_only_gpa6_uuid_candidates_can_launch_or_probe_game_audio(self):
        grants = {s: ["42"] for s in ("uid:" + "ab" * 13, "uid:" + "00" * 16, PAD)}
        with desktop.profiles.editing():
            path = desktop.profiles.directory() / "auto.json"
            path.write_text(json.dumps(grants))
        engine = auto.Engine()
        with patch.object(engine, "candidates", return_value={}) as candidates:
            engine.tick()
        candidates.assert_called_once_with({PAD: {"42": "audio"}})
        self.assertEqual(desktop.automatic(), grants)
        for selector in grants.keys() - {PAD}:
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                desktop.command(selector, "42", "123", True, True)

    def test_switching_selector_case_edits_one_uuid_and_preserves_other_routes(self):
        with desktop.profiles.editing():
            path = desktop.profiles.directory()
            (path / "auto.json").write_text(json.dumps({PAD.upper(): ["42", "future"], SECOND: ["Example"]}))
            (path / "racing.json").write_text(json.dumps({
                PAD.upper(): {"3230": "enhanced"}, SECOND: {"3230": "balanced"}}))
            self.assertEqual(desktop.automatic()[PAD], ["42", "future"])
            self.assertEqual(desktop.racing_modes()[PAD]["3230"], "enhanced")
            desktop.set_auto(PAD, "42", False)
            desktop.set_auto(SECOND.upper(), "Example2", True)
            desktop.set_racing_mode(PAD.upper(), "3230", "audio")
            self.assertEqual(desktop.automatic(), {PAD: ["future"], SECOND: ["Example", "Example2"]})
            self.assertEqual(desktop.racing_modes(), {PAD: {"3230": "audio"}, SECOND: {"3230": "balanced"}})

    def test_ambiguous_routes_fail_closed_without_overwriting_preferences(self):
        with desktop.profiles.editing():
            for name, value, read, modify in (
                ("auto.json", '["42"]', desktop.automatic, lambda: desktop.set_auto(PAD, "42", False)),
                ("racing.json", '{"3230":"enhanced"}', desktop.racing_modes,
                 lambda: desktop.set_racing_mode(PAD, "3230", "audio")),
            ):
                path = desktop.profiles.directory() / name
                for alias in (PAD, PAD.upper()):
                    contents = f'{{"{PAD}": {value}, "{alias}": {value}}}'
                    path.write_text(contents)
                    with self.subTest(name=name, alias=alias):
                        with self.assertRaises(ValueError):
                            read()
                        with self.assertRaises(ValueError):
                            modify()
                        self.assertEqual(path.read_text(), contents)

    def test_native_client_pid_and_running_outputs_only(self):
        client = {"type": "PipeWire:Interface:Client", "id": 8, "info": {"props": {"application.process.id": 13}}}
        def node(state, kind):
            return {"type": "PipeWire:Interface:Node", "info": {"state": state, "props": {
                "media.class": kind, "client.id": 8, "object.serial": 62}}}
        objects = [node("running", "Stream/Output/Audio"), node("idle", "Stream/Output/Audio"),
                   node("running", "Stream/Input/Audio"), client]
        with patch.object(subprocess, "check_output", return_value=json.dumps(objects)):
            self.assertEqual(auto.matching_streams({13: (GAME, 1)}, desktop.playback_nodes()), {"42": ["62"]})

    def test_desktop_game_excludes_other_apps_and_keeps_proton_streams(self):
        nodes = [{"object.serial": 1, "application.name": "Firefox", "application.process.id": 12},
                 {"object.serial": 2, "application.process.binary": r"C:\Games\OnimushaWotS.exe"},
                 {"object.serial": 3, "application.name": "wine", "application.process.id": 13}]
        with patch.object(desktop, "RENDERER", Path(sys.executable)), \
                patch.object(desktop, "playback_nodes", return_value=nodes), \
                patch.object(desktop, "candidate_names", side_effect=lambda pid: {
                    "12": {"firefox"}, "13": {"onimushawots", "onimushawots.exe"}}[pid]):
            self.assertEqual([r["serial"] for r in desktop.streams("OnimushaWotS")], ["2", "3"])
            self.assertEqual([r["serial"] for r in desktop.streams("Another.exe", ("OnimushaWotS.exe",))],
                             ["2", "3"])
            self.assertEqual(desktop.streams("Another.exe"), [])

    def test_pid_and_proton_executable_matching(self):
        nodes = [{"object.serial": 1, "application.process.id": "123"},
                 {"object.serial": 2, "application.process.binary": r"C:\Games\EXAMPLE.EXE"},
                 {"object.serial": 3, "application.name": "Example Launcher"}]
        self.assertEqual(auto.matching_streams({123: (GAME, 2)}, nodes), {"42": ["1", "2"]})
        self.assertEqual(auto.matching_streams({123: (GAME, 0)}, nodes), {})
        self.assertEqual(auto.matching_streams({}, nodes), {})

    def test_detector_allows_shutdown_grace_and_skips_wrapper_only_matches(self):
        desktop.set_auto(PAD, "42", True)
        engine = auto.Engine()
        proc = Mock(poll=Mock(return_value=None))
        engine.sessions.players[PAD] = Session("42", "audio", "1", proc)
        with patch.object(desktop, "titles", return_value=([GAME], [])), \
                patch.object(auto, "Scanner") as scanner, patch.object(desktop, "playback_nodes", return_value=[]):
            refresh = scanner.return_value.refresh
            refresh.return_value = {10: (GAME, 1)}
            engine.tick()
            proc.terminate.assert_not_called()
            refresh.return_value = {11: (GAME, 0)}
            engine.tick()
            proc.terminate.assert_called_once()
            self.assertFalse(engine.sessions.players)

    def test_new_horizon_grant_cannot_start_before_its_selected_mode(self):
        # The desktop writes the preset first, then enables automatic playback.
        # Publish both changes immediately before the engine sees that grant.

        def publish_grant():
            desktop.set_racing_mode(PAD, "3230", "enhanced")
            return {PAD: ["3230"]}

        engine = auto.Engine()
        self.assertEqual(desktop.automatic(), {})
        with patch.object(desktop, "automatic", side_effect=publish_grant), \
                patch.object(engine, "candidates", return_value={}) as candidates:
            engine.tick()
        candidates.assert_called_once_with({PAD: {"3230": "enhanced"}})

    def test_horizon_udp_uses_one_listener_and_follows_game_without_audio(self):
        game = dict(key="3230", process="ForzaHorizon6", racingReady=True)
        engine = auto.Engine()
        for pad, preset in [(PAD, "enhanced"), (SECOND, "balanced")]:
            desktop.set_racing_mode(pad, game["key"], preset)
            desktop.set_auto(pad, game["key"], True)
        with patch.object(desktop, "titles", return_value=([game], [])), \
                patch.object(auto, "Scanner") as scanner, patch.object(desktop, "playback_nodes") as nodes, \
                patch.object(auto, "audible") as audible, patch.object(subprocess, "Popen") as launch:
            matches = scanner.return_value.refresh
            matches.return_value = {10: (game, 0)}
            engine.tick()
            launch.assert_not_called()
            matches.return_value = {10: (game, 2)}
            with ds5_session.claim(PAD, route=ds5_session.APEX6), ds5_session.claim(SECOND, route=ds5_session.APEX6, playback={"path": "mock:pad1"}):
                engine.tick()
                launch.assert_not_called()
            proc = launch.return_value
            proc.poll.return_value = None
            engine.tick()
            argv = launch.call_args.args[0]
            self.assertIn("forza-play", argv)
            self.assertEqual(argv[-8:], ["--game", "3230", "--preset", "enhanced", "--duration", "0s",
                                         "--diagnostics", "Auto"])
            engine.tick()
            self.assertEqual(set(engine.sessions.players), {PAD})
            launch.assert_called_once()
            proc.terminate.assert_not_called()
            proc.poll.return_value = 1  # Disconnected first pad is in retry backoff.
            engine.tick()
            self.assertEqual(set(engine.sessions.players), {SECOND})
            self.assertEqual(engine.sessions.players[SECOND].source, "balanced")
            proc.poll.return_value = None
            matches.return_value = {}
            engine.tick()
            proc.terminate.assert_called_once()
            self.assertFalse(engine.sessions.players)
            nodes.assert_not_called()
            audible.assert_not_called()

    def test_catalog_failure_preserves_eligible_listener_but_cannot_restore_permission(self):
        game = dict(key="3230", process="ForzaHorizon6", racingReady=True)
        desktop.set_racing_mode(PAD, game["key"], "enhanced")
        desktop.set_auto(PAD, game["key"], True)
        desktop.set_auto(SECOND, "42", True)
        engine = auto.Engine()
        with patch.object(desktop, "titles", return_value=([game], [])) as titles, \
                patch.object(auto, "Scanner") as scanner, patch.object(subprocess, "Popen") as launch:
            scanner.return_value.refresh.return_value = {10: (game, 2)}
            proc = launch.return_value
            proc.poll.return_value = None
            engine.tick()
            titles.side_effect = ValueError("unreadable catalog")
            with patch.object(sys, "stdout", Mock(write=Mock(side_effect=ValueError))):
                engine.tick()
            proc.terminate.assert_not_called()
            self.assertIn(PAD, engine.sessions.players)
            desktop.set_auto(PAD, game["key"], False)
            engine.tick()
            proc.terminate.assert_called_once()
            launch.assert_called_once()
            self.assertFalse(engine.sessions.players)

    def test_one_failed_launch_and_missing_audio_tool_preserve_another_uuid(self):
        for selector in (PAD, SECOND):
            desktop.set_auto(selector, "42", True)
        engine = auto.Engine()
        surviving = Mock(poll=Mock(return_value=None))
        with patch.object(engine, "candidates", return_value={("42", "audio"): ["1", "2"]}), \
                patch.object(auto, "audible", return_value=True) as probe, \
                patch.object(subprocess, "Popen", side_effect=[OSError("busy"), surviving]) as launch:
            engine.tick()
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(set(engine.sessions.players), {SECOND})
            probe.side_effect = OSError("no recorder")
            engine.tick()
            self.assertEqual(engine.sessions.players[SECOND].process, surviving)
            self.assertEqual(launch.call_count, 2)
            surviving.terminate.assert_not_called()
            engine.sessions.close()
            surviving.terminate.assert_called_once()

    def test_stop_during_audio_probe_prevents_late_start(self):
        desktop.set_auto(PAD, "42", True)
        stopping = Mock(return_value=False)
        engine = auto.Engine(stopping)

        def stop(_):
            stopping.return_value = True
            return True

        with patch.object(engine, "candidates", return_value={("42", "audio"): ["1"]}), \
                patch.object(auto, "audible", side_effect=stop), \
                patch.object(subprocess, "Popen") as launch:
            engine.tick()
            launch.assert_not_called()

    def test_clean_exit_on_persistent_source_observes_retry_delay(self):
        desktop.set_auto(PAD, "42", True)
        engine = auto.Engine()
        with patch.object(engine, "candidates", return_value={("42", "audio"): ["1"]}), \
                patch.object(auto.time, "monotonic", return_value=0) as now, \
                patch.object(engine.sessions.output, "audible", return_value={"1"}), \
                patch.object(subprocess, "Popen", return_value=Mock(poll=Mock(return_value=0))) as launch:
            engine.tick()
            now.return_value = 1
            engine.tick()
            now.return_value = 5
            engine.tick()
            launch.assert_called_once()
            now.return_value = 6
            engine.tick()
            self.assertEqual(launch.call_count, 2)
            engine.sessions.close()

    def test_silence_recreation_worker_exit_reconnect_and_game_exit(self):
        engine = auto.Engine()
        desktop.set_auto(PAD, "42", True)
        fake = lambda *_: Mock(poll=Mock(return_value=None))
        with patch.object(engine, "candidates", return_value={("42", "audio"): ["1", "2"]}) as candidates, \
                patch.object(auto, "audible", return_value=False) as audible, \
                patch.object(subprocess, "Popen", side_effect=fake) as launch:
            engine.tick()
            launch.assert_not_called()
            audible.side_effect = lambda serial: serial == "2"
            with ds5_session.claim(PAD, route=ds5_session.APEX6):
                engine.tick()
                launch.assert_not_called()
            engine.tick()
            first = engine.sessions.players[PAD].process
            self.assertEqual((engine.sessions.players[PAD].game, engine.sessions.players[PAD].source), ("42", "2"))
            self.assertIn(PAD, launch.call_args.args[0])
            self.assertIn("--watch", launch.call_args.args[0])
            argv = launch.call_args.args[0]
            self.assertEqual(argv[argv.index("--diagnostics") + 1], "Auto")
            audible.side_effect = lambda _: False
            engine.tick()
            first.terminate.assert_not_called()
            audible.side_effect = lambda serial: serial == "1"
            engine.tick()
            first.terminate.assert_called_once()
            self.assertEqual(engine.sessions.players[PAD].source, "1")
            candidates.return_value = {("42", "audio"): ["3"]}
            audible.side_effect = lambda _: True
            engine.tick()
            self.assertEqual(engine.sessions.players[PAD].source, "3")
            engine.sessions.players[PAD].process.poll.return_value = 1
            engine.tick()
            self.assertFalse(engine.sessions.players)
            engine.sessions.retry[PAD] = 0
            engine.tick()
            last = engine.sessions.players[PAD].process
            candidates.return_value = {}
            engine.tick()
            last.terminate.assert_called_once()
            self.assertFalse(engine.sessions.players)


if __name__ == "__main__":
    unittest.main()
