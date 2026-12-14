#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Deterministic Auto polls, helper ownership and failure evidence."""
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import auto_apex5, ds5_session, effects, registry
from flydigi.mock.pad import FakePad
from flydigi.runtime import auto, auto_output, engines, supervisor


FIRST = auto.Target("mock:desk", "uid:" + "ab" * 13)
SECOND = auto.Target("mock:couch", "uid:" + "cd" * 13)
GAME = auto.Choice("g", {"id": "g", "enGameName": "Road", "vibParams": "1,2,3,4"},
                   "telemetry", True, 12)
PRESET = replace(GAME, route="vibration")


class AutoSessions(unittest.TestCase):
    def setUp(self):
        self.stopped = False
        self.events = []
        self.io = Mock()
        self.io.resolve.side_effect = lambda name: SECOND if name == "Couch" else FIRST
        self.io.command.return_value = ["helper"]
        self.io.clear.side_effect = self.clear
        self.io.refresh.side_effect = self.bind
        self.helper = Mock(last_run_seconds=0)
        self.helper.died.return_value = False
        self.helper.start.side_effect = self.start
        self.helper.stop.side_effect = lambda: self.events.append("stop")
        self.engine = auto.Engine(self.io, self.helper, reassert=3.0, log=lambda _: None,
                                  stopping=lambda: self.stopped)
        self.addCleanup(self.engine.close)

    def start(self, game, argv):
        self.events.append(("start", argv[-1]))
        return True

    def clear(self, attempted):
        self.events.append(("clear", frozenset(attempted)))
        return auto.Cleanup(frozenset(), frozenset(item.selector for item in attempted))

    def bind(self, session, nodes, reassert):
        self.events.append(("refresh", reassert))
        if nodes:
            session.attempted.add(FIRST)

    def tick(self, *games, primary=None, now=0, nodes=(auto.Node("mock:desk"),)):
        self.engine.tick(auto.Poll(now, games, primary, nodes))

    def test_closed_stdout_cannot_interrupt_stuck_driver_cleanup(self):
        driver = auto_output.Driver()
        proc = driver.proc = Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("driver", 5), 1]
        self.engine.active = auto.Session(GAME, driver, attempted={FIRST})
        with patch.object(sys, "stdout", Mock(write=Mock(side_effect=BrokenPipeError))):
            self.engine.close()
        proc.kill.assert_called_once()
        self.assertEqual(self.events, [("clear", {FIRST})])

    def test_primary_change_only_affects_next_route(self):
        self.tick(GAME)
        self.engine.reload(preferences=True)
        self.tick(GAME, primary="Couch")
        self.assertEqual(self.events, [("start", FIRST.selector)])
        self.assertEqual(self.engine.active.attempted, {FIRST})
        self.tick(replace(GAME, route="bespoke"), primary="Couch")
        self.assertEqual(self.events[1:], ["stop", ("clear", {FIRST}), ("start", SECOND.selector)])
        self.assertEqual(self.engine.last_cleanup.unresolved, {FIRST.selector})

    def test_confidence_and_catalog_identity_are_independent_of_preference_reload(self):
        self.tick(GAME)
        settings = Mock()
        settings.route.return_value = GAME.route
        settings.auto.return_value = True
        matches = {31: ({"id": "other"}, 0), 77: ({"id": "g"}, 1),
                   23: ({"id": "g", "enGameName": "Replacement"}, 2)}
        desired = auto_apex5.choices(matches, settings, self.engine.active)
        self.assertEqual(desired, (replace(GAME, mapped_pid=23),))
        self.engine.reload(preferences=False)
        self.tick(*desired)
        self.assertEqual(self.events, [("start", FIRST.selector)])
        self.tick()
        self.assertEqual(self.events[-2:], ["stop", ("clear", {FIRST})])

    def test_partial_bind_owns_cleanup_even_after_disappearance(self):
        self.tick(PRESET)
        self.assertEqual(self.engine.active.bound, {})
        self.tick(PRESET, now=2, nodes=())
        self.tick(PRESET, now=3)
        self.tick(replace(PRESET, enabled=False), now=6)
        self.engine.close()
        self.assertEqual(self.events, [("refresh", False), ("refresh", False),
                                      ("refresh", True), ("clear", {FIRST})])

    def test_waiting_without_a_target_leaves_selection_open(self):
        self.tick(PRESET, nodes=())
        self.assertIsNone(self.engine.active)
        self.tick(replace(GAME, route="monitor", mapped_pid=None))
        self.io.resolve.assert_not_called()
        self.tick(GAME)
        self.assertEqual(self.events, [("refresh", False), ("start", FIRST.selector)])

    def test_stop_between_target_resolution_and_start(self):
        def stop(_):
            self.stopped = True
            return FIRST
        self.io.resolve.side_effect = stop
        self.tick(GAME)
        self.assertIsNone(self.engine.active)
        self.helper.start.assert_not_called()

    def test_stop_during_start_still_settles_exactly_once(self):
        def stop(game, argv):
            self.stopped = True
            return self.start(game, argv)
        self.helper.start.side_effect = stop
        self.tick(GAME)
        self.engine.close()
        self.engine.close()
        self.assertEqual(self.events, [("start", FIRST.selector), "stop", ("clear", {FIRST})])

    def test_immediate_deaths_and_launch_failures_have_a_budget(self):
        for launched in (False, True):
            with self.subTest(launched=launched):
                self.helper.start.side_effect = None
                self.helper.start.return_value = launched
                self.helper.died.return_value = True
                self.helper.start.reset_mock()
                for _ in range(12):
                    self.tick(GAME)
                self.assertEqual(self.helper.start.call_count, 4)
                self.assertIsNone(self.engine.active)
                self.tick()
                self.tick(GAME)
                self.assertEqual(self.helper.start.call_count, 5)
                self.tick()


class VerifiedTriggers(unittest.TestCase):
    def setUp(self):
        self.pad = FakePad()
        self.entry = dict(path=self.pad.path, uid=self.pad.uid)
        self.outputs = auto_output.TriggerOutput(lambda: False)
        self.session = auto.Session(PRESET)
        for hook in [patch.object(registry, "open_device", return_value=self.pad),
                     patch.object(registry, "drivable_pads", return_value=[self.entry]),
                     patch.object(auto_output, "log")]:
            hook.start()
            self.addCleanup(hook.stop)

    def test_invalid_second_side_never_sends_or_registers_an_attempt(self):
        for bad in (dict(vibParamsRight=[1, 2]), dict(vibParamsRight="x"),
                    dict(vibParamsRight="1,2"), dict(vibParamsRight="1,2,-1,4"),
                    dict(vibFilterRight="x"), dict(pwmScalRight=256), dict(vibType=True)):
            with self.subTest(bad=bad), patch.object(effects, "bind_grip") as dispatch:
                session = auto.Session(replace(PRESET, game=dict(PRESET.game, **bad)))
                self.assertIsNone(self.outputs.bind(session, self.entry))
                self.assertFalse(session.attempted)
                dispatch.assert_not_called()

    def test_a_replacement_after_the_first_side_inherits_no_bind_or_cleanup(self):
        target = auto.Target(self.pad.path, "uid:" + self.pad.uid)
        for action in ("bind", "reset"):
            with self.subTest(action=action):
                self.pad.uid = self.entry["uid"]
                def replace_pad(*_args):
                    self.pad.uid = "f1" * 13
                    return True

                if action == "bind":
                    with patch.object(effects, "bind_grip", side_effect=replace_pad) as call:
                        self.assertIsNone(self.outputs.bind(self.session, self.entry))
                    self.assertEqual(self.session.attempted, {target})
                else:
                    with patch.object(effects, "normal", side_effect=replace_pad) as call:
                        result = self.outputs.clear({target})
                    self.assertEqual(result.unresolved, {target.selector})
                    self.assertFalse(result.acknowledged)
                self.assertEqual(call.call_count, 1)


class EngineExtension(unittest.TestCase):
    def test_synthetic_engine_restarts_and_settles_without_touching_other_pad(self):
        # The process group owns this temporary output lock even after its
        # leader crashes. It must be gone before the next start can succeed.
        stopped = Event()
        now = 0
        events = []
        groups = Mock()
        active = {}
        selected = FIRST.selector
        other = SECOND.selector

        def verify_lease():
            with ds5_session.claim(other):
                self.assertIn(selected, ds5_session.playback_sessions())
                with self.assertRaises(ValueError), ds5_session.claim(selected):
                    self.fail("leased output was exposed")

        def start(argv, cwd):
            self.assertEqual(argv, ["synthetic", selected])
            self.assertFalse(active)
            proc = Mock(pid=10 + len(events))
            proc.poll.return_value = None if events else 1
            lease = ExitStack()
            self.addCleanup(lease.close)
            lease.enter_context(ds5_session.claim(argv[1], playback={"path": "mock:desk"}))
            active[proc] = lease
            events.append(("start", now))

            def terminate():
                verify_lease()
                events.append(("terminate", now))

            proc.terminate.side_effect = terminate
            return proc

        def kill(proc):
            verify_lease()
            active.pop(proc).close()
            events.append(("release", now))

        def advance(seconds):
            nonlocal now
            if active:
                verify_lease()
            else:
                with ds5_session.claim(other), ds5_session.claim(selected):
                    pass
            now += seconds
            if now >= 7:
                stopped.set()

        groups.start.side_effect = start
        groups.kill.side_effect = kill
        plugin = engines.Engine(lambda _args: ["synthetic", selected])
        with tempfile.TemporaryDirectory() as root, \
                patch.object(ds5_session, "_directory", return_value=Path(root)), \
                patch.object(stopped, "wait", side_effect=advance), \
                patch.dict(engines.ENGINES, synthetic=plugin), patch.object(supervisor, "log"):
            commands = {"synthetic": engines.ENGINES["synthetic"].command(None)}
            supervisor.supervise(commands, stopped, cwd=root, clock=lambda: now, groups=groups)
            with ds5_session.claim(selected), ds5_session.claim(other):
                self.assertFalse(active)
        self.assertEqual(events, [("start", 0), ("release", 1), ("start", 6),
                                  ("terminate", 7), ("release", 7)])

    def test_stopping_during_launch_prevents_later_engines_starting(self):
        stopped = Event()
        groups, proc = Mock(), Mock()

        def start(argv, cwd):
            stopped.set()
            return proc

        groups.start.side_effect = start
        with patch.object(supervisor, "log"):
            supervisor.supervise({"first": ["first"], "other": ["other"]}, stopped,
                                 cwd="/", groups=groups)
        groups.start.assert_called_once_with(["first"], "/")
        proc.terminate.assert_called_once()
        groups.kill.assert_called_once_with(proc)


if __name__ == "__main__":
    unittest.main()
