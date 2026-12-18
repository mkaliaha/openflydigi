#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Renderer compatibility and application lifetime with no hardware or game."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi.codecs import renderer
from flydigi.runtime import playback
from flydigi import xhaptics, xhaptics_racing
from flydigi.mock.apex6 import FakeApex6
from flydigi import ds5_session, xhaptics_desktop as desktop, xhaptics_diagnostics as diag

PAD = "uid:" + "ab" * 16
GAME = dict(key="42", process="Example.exe")


class RendererTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, XDG_CONFIG_HOME=str(root), XDG_STATE_HOME=str(root)))
        stack.enter_context(patch.object(ds5_session, "_directory", return_value=root / "locks"))

    def test_listing_escaped_labels_and_missing_renderer(self):
        result = subprocess.CompletedProcess([], 0, '52\t"Example"\t"Example"\t"menu\\tgame"\n')
        with patch.object(desktop, "RENDERER", Path(sys.executable)), patch.object(subprocess, "run", return_value=result):
            self.assertEqual(desktop.streams(), [{"serial": "52", "label": "Example · menu\tgame · #52"}])
        with patch.object(desktop, "RENDERER", Path("/no/such/renderer")), self.assertRaisesRegex(ValueError, "make -C"):
            desktop.streams()

    def test_listing_v1_is_opt_in_and_filters_invalid_outputs(self):
        node = {"object.serial": 52, "media.class": "Stream/Output/Audio", "node.name": "音楽",
                "application.name": "音楽", "media.name": "a\tb"}
        result = subprocess.CompletedProcess([], 0, json.dumps({"version": 1, "streams": [node]}))
        with patch.object(desktop, "RENDERER", Path(sys.executable)), patch.object(
                subprocess, "run", return_value=result) as run:
            self.assertEqual(desktop.streams(), [{"serial": "52", "label": "音楽 · a\tb · #52"}])
            self.assertEqual(run.call_args.kwargs["env"][renderer.EVENTS], "1")
        for items in ([node, node], [dict(node, **{"object.serial": True})],
                      [dict(node, **{"media.class": "Stream/Input/Audio"})], None):
            with self.assertRaises(ValueError):
                renderer.listing(json.dumps({"version": 1, "streams": items}))
        with self.assertRaises(ValueError):
            renderer.listing('{"version":2,"streams":[]}')

    def test_fragments_long_lines_and_unicode(self):
        raw = '音楽\nXH_EVENT {"version":1,"event":"startup"}\n'.encode()
        for i in range(len(raw)):
            stream = renderer.Lines()
            lines = list(stream.feed(raw[:i])) + list(stream.feed(raw[i:]))
            self.assertEqual(lines[0], "音楽")
            self.assertEqual(renderer.decode(lines[1]), renderer.Event("startup"))
        stream = renderer.Lines()
        self.assertEqual(list(stream.feed(b"x" * (renderer.LINE_LIMIT + 1))), [])
        self.assertEqual(list(stream.feed(raw)), ["Discarded oversized renderer message", lines[1]])
        self.assertEqual(list(stream.feed(b"end", final=True)), ["end"])

    def test_invalid_or_future_control_records_are_not_ready(self):
        for body in ('{"version":true,"event":"startup"}', '{"version":2,"event":"waiting"}',
                     '{"version":1,"event":"capture_ready","serial":0}', '[]',
                     '{"version":1,"event":"levels","input":NaN,"gripPeak":1,"triggerPeak":1,"voice":false}'):
            with self.assertRaises(ValueError):
                renderer.decode("XH_EVENT " + body)

    def test_auto_exit_after_confirmed_capture_survives_unavailable_logging(self):
        for structured in (False, True):
            with self.subTest(structured=structured), \
                    patch.object(desktop, "titles", return_value=([dict(GAME, label="Example")], [])), \
                    patch.object(desktop, "playback_nodes", return_value=[]), \
                    patch.object(playback, "game_exited", return_value=True) as exited, \
                    patch.object(diag, "Recorder", side_effect=OSError("read only")), \
                    patch("sys.stderr"), playback.control(PAD, "Auto", "42", "34") as control:
                self.assertIsNone(control.recorder)
                if structured:
                    control.receive('XH_EVENT {"version":1,"event":"startup"}')
                    control.receive('XH_EVENT {"version":1,"event":"capture_ready","serial":34}')
                    control.receive('XH_EVENT {"version":1,"event":"failure","code":"capture_ended","message":"EOF"}')
                    control.receive('XH_EVENT {"version":1,"event":"exit","status":1}')
                else:
                    control.receive('XH_STATS {"input":0,"gripPeak":0,"triggerPeak":0,"voice":false}')
                    control.receive("xhaptics-render: playback stream ended")
                self.assertEqual(control.complete(1), 0)
                exited.assert_called_once_with(GAME["process"], ())

    def test_second_stream_cannot_repair_conflicting_capture_evidence(self):
        monitor = playback.Control("34", GAME["process"])
        monitor.receive('XH_EVENT {"version":1,"event":"startup"}')
        for serial in (35, 34):
            monitor.receive(renderer.PREFIX + json.dumps(dict(version=1, event="capture_ready", serial=serial)))
        monitor.receive('XH_EVENT {"version":1,"event":"failure","code":"capture_ended","message":"EOF"}')
        monitor.receive('XH_EVENT {"version":1,"event":"exit","status":1}')
        with patch.object(desktop, "playback_nodes") as probe:
            self.assertEqual(monitor.complete(1), 1)
            probe.assert_not_called()

    def test_control_evidence_must_match_stream_and_failure(self):
        for serial, code in ((34, "renderer"), (35, "capture_ended")):
            monitor = playback.Control("34", "Example.exe")
            monitor.receive(renderer.PREFIX + json.dumps(dict(version=1, event="capture_ready", serial=serial)))
            monitor.receive(renderer.PREFIX + json.dumps(dict(version=1, event="failure", code=code, message="bad")))
            with patch.object(desktop, "playback_nodes") as probe, patch("sys.stderr"):
                monitor.receive("xhaptics-render: pw-record: misleading log")
                self.assertEqual(monitor.complete(1), 1)
                probe.assert_not_called()

    def test_child_reaped_and_final_control_drained_even_on_failed_start(self):
        code = ("import os; assert os.environ['OPENFLYDIGI_XHAPTICS_EVENTS']=='1'; "
                "os.write(2,b'XH_EV'); os.write(2,b'ENT {\"version\":1,\"event\":\"exit\",\"status\":7}'); "
                "raise SystemExit(7)")
        output = Mock()
        monitor = playback.Control()
        with playback.child([sys.executable, "-c", code], output, monitor, stdin=False) as proc:
            self.assertEqual(proc.wait(timeout=2), 7)
        self.assertEqual(monitor.exit_status, 7)
        self.assertFalse(monitor.thread.is_alive())
        output.stop.assert_called_once()
        with patch.object(monitor, "start", side_effect=OSError("thread failed")), \
                self.assertRaisesRegex(OSError, "thread failed"), playback.child(
                    [sys.executable, "-c", "import time; time.sleep(20)"], output, monitor, stdin=False):
            self.fail("failed monitor started a session")
        self.assertEqual(output.stop.call_count, 2)

    def test_incomplete_or_contradictory_capture_failure_cannot_be_a_clean_exit(self):
        for status, reported in ((1, None), (1, 0), (0, 1), (2, 1)):
            monitor = playback.Control("34", GAME["process"])
            monitor.receive('XH_EVENT {"version":1,"event":"startup"}')
            monitor.receive('XH_EVENT {"version":1,"event":"capture_ready","serial":34}')
            monitor.receive('XH_EVENT {"version":1,"event":"failure","code":"capture_ended","message":"EOF"}')
            if reported is not None:
                monitor.receive(renderer.PREFIX + json.dumps(dict(version=1, event="exit", status=reported)))
            with patch.object(desktop, "playback_nodes") as probe:
                self.assertNotEqual(monitor.complete(status), 0)
                probe.assert_not_called()

    def test_closed_terminal_and_unavailable_logging_do_not_break_startup(self):
        with patch.object(diag, "Recorder", side_effect=PermissionError("read only")), \
                patch("sys.stderr") as terminal, patch.object(desktop, "titles", return_value=([], [])):
            terminal.write.side_effect = BrokenPipeError
            with playback.control(PAD, "Manual", "42", "34") as monitor:
                monitor.receive("Capturing Example")
                self.assertEqual(monitor.complete(0), 0)

    def test_fragmented_horizon_record_acknowledged_only_when_complete(self):
        pad = FakeApex6()
        command = r"""
import os, select
wave = bytes([0x84]) + bytes([130,128,128]) * 8
os.write(1, wave[:12])
assert not select.select([0], [], [], .05)[0]
os.write(1, wave[12:] + wave[:4])
assert os.read(0, 1) == b'\x01'
os.write(1, wave[4:])
assert os.read(0, 1) == b'\x01'
"""
        with patch("sys.stderr"):
            result = xhaptics_racing.play(pad, pad.uid, [sys.executable, "-c", command],
                                          experimental=True, grips=True, synchronize=True)
        self.assertEqual(result, 0)
        self.assertEqual(pad.frame_count, 2)
        self.assertIsNone(pad._grip_session)

    def test_renderer_closing_ack_pipe_during_the_final_write_still_requires_a_complete_frame(self):
        for suffix in (b"", b"X"):
            with self.subTest(suffix=suffix), patch("sys.stderr"):
                pad = FakeApex6()
                command = ("import os; os.close(0); "
                           f"os.write(1, bytes([0x84])+bytes([130,128,128])*8+{suffix!r})")

                def play():
                    return xhaptics_racing.play(pad, pad.uid, [sys.executable, "-c", command],
                                                 experimental=True, grips=True, synchronize=True)
                if suffix:
                    with self.assertRaisesRegex(ValueError, "truncated racing"):
                        play()
                else:
                    self.assertEqual(play(), 0)
                self.assertEqual(pad.frame_count, 1)
                self.assertIsNone(pad._grip_session)

    def test_stalled_acknowledgement_is_bounded(self):
        with patch("select.select", return_value=([], [], [])), self.assertRaisesRegex(OSError, "acknowledgements"):
            xhaptics_racing._acknowledge(-1, 1)

    def test_fusion_never_drains_unconfirmed_output_after_stdout_closes(self):
        pad = FakeApex6()
        original = pad.runtime.copy(), pad.trigger_runtime.copy()
        monitor = playback.Control()
        source = """
import os, struct, time
r = struct.pack("<4sB24f", b"XH01", 12, *([0,.5,-.25]*8))
os.write(1, r*5)
os.close(1)
time.sleep(.12)
raise SystemExit(7)
"""
        session = xhaptics.FusionSession(pad, experimental=True, expected_uid=pad.uid)
        with playback.child([sys.executable, "-c", source], session, monitor, stdin=False) as worker:
            self.assertEqual(xhaptics.pump(session, worker), 7)
        self.assertEqual(pad.frame_count, 1)
        self.assertFalse(session.active)
        self.assertEqual(original, (pad.runtime, pad.trigger_runtime))

    def test_incomplete_or_stalled_motor_producer_always_releases_the_pad(self):
        prefix = """import os, struct, time
r = struct.pack("<4sB24f", b"XH01", 12, *([0,.5,-.25]*8))
"""
        for active in (False, True):
            pad = FakeApex6()
            original = pad.runtime.copy(), pad.trigger_runtime.copy()
            session = xhaptics.FusionSession(pad, experimental=True, expected_uid=pad.uid)
            monitor = playback.Control()
            source = prefix + ("os.write(1, r*3)" if active else "os.write(1, r[:5])") + "\ntime.sleep(25)"
            with self.subTest(active=active), patch.object(xhaptics, "START_TIMEOUT", .35), \
                    patch.object(xhaptics, "STALL_TIMEOUT", .12), self.assertRaisesRegex(OSError, "stalled"):
                with playback.child([sys.executable, "-c", source], session, monitor, stdin=False) as worker:
                    xhaptics.pump(session, worker)
            self.assertEqual(bool(pad.frame_count), active)
            self.assertIsNotNone(worker.returncode)
            self.assertFalse(monitor.thread.is_alive())
            self.assertEqual(original, (pad.runtime, pad.trigger_runtime))
            self.assertIsNone(getattr(pad, "_grip_session", None))

    def test_stream_closes_before_game_or_while_game_keeps_running(self):
        alive = {10: (GAME, 2), 11: (GAME, 0)}
        wrapper = {11: (GAME, 0)}
        for exits in (True, False):
            with self.subTest(exits=exits), patch.object(playback, "Scanner") as scanner, \
                    patch.object(desktop, "titles", return_value=([dict(GAME, label="Example")], [])), \
                    patch.object(desktop, "playback_nodes", return_value=[]), \
                    patch.object(time, "monotonic", return_value=10) as clock, \
                    patch.object(time, "sleep") as sleep, patch("sys.stderr"):
                sleep.side_effect = lambda dt: setattr(clock, "return_value", clock.return_value + dt)
                refresh = scanner.return_value.refresh
                refresh.side_effect = [alive] * 12 + [wrapper if exits else alive]
                with playback.control(PAD, "Auto", "42", "34") as log:
                    log.receive('XH_STATS {"input":0.5,"gripPeak":0,"triggerPeak":0,"voice":false}')
                    log.receive("xhaptics-render: pw-record: exit status 1")
                    log.complete(1)
                self.assertEqual(clock.return_value, 13)
                data = diag.latest(PAD)
                self.assertEqual(data["status"], "Stopped" if exits else "Failed")
                self.assertIn("Game exited" if exits else "still running", data["log"])

    def test_auto_exit_checks_the_alternate_executable(self):
        title = dict(GAME, label="Example", processGameNames=("alternate.exe",))
        with patch.object(desktop, "titles", return_value=([title], [])), \
                patch.object(desktop, "playback_nodes", return_value=[]), \
                patch.object(desktop, "GAME_EXIT_GRACE", 0), patch.object(playback, "Scanner") as scanner, \
                playback.control(PAD, "Auto", "42", "34") as control:
            scanner.return_value.refresh.return_value = {11: (title, 2)}
            control.ready = control.capture_ended = True
            self.assertEqual(control.result(1), 1)
            self.assertIn("alternate", scanner.call_args.args[0])

    def test_capture_errors_are_not_game_exits(self):
        with patch.object(desktop, "titles", return_value=([dict(GAME, label="Example")], [])), \
                patch.object(playback, "game_exited") as check, patch("sys.stderr"):
            for mode in ("Manual", "Auto"):
                with playback.control(PAD, mode, "42", "34") as log:
                    log.receive("xhaptics-render: pw-record: exit status 1")
                    self.assertEqual(log.result(1), 1)  # No audio received.
                    log.ready = True
                    with patch.object(desktop, "playback_nodes", return_value=[{"object.serial": 34}]):
                        self.assertEqual(log.result(1), 1)
                    with patch.object(desktop, "playback_nodes", side_effect=OSError("offline")):
                        self.assertEqual(log.result(1), 1)
                    with patch.object(desktop, "playback_nodes", return_value=[]):
                        if mode == "Manual":
                            self.assertEqual(log.result(1), 1)
                        log.capture_ended = False
                        self.assertEqual(log.result(1), 1)
            check.assert_not_called()


if __name__ == "__main__":
    unittest.main()
