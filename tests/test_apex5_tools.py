#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exercise the standalone haptics bridge and Steam wrapper on a mixed mock bus."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import signal
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flydigi import effects, games, mock, registry


class Apex5ToolsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bus = self.root / "bus.json"
        self.devices = [{"kind": "pad", "code": code} for code in ("f5", "k5", "k5")]
        self.write_bus()
        mock.reset()
        self.addCleanup(mock.reset)
        context = ExitStack()
        self.addCleanup(context.close)
        context.enter_context(patch.dict(os.environ, {
            mock.ENV: str(self.bus), "PATH": temp.name + os.pathsep + os.environ["PATH"]}))
        context.enter_context(patch.object(games, "DATA_DIR", self.root))
        (self.root / "gamelist.json").write_text(json.dumps({"data": [{
            "id": 1, "enGameName": "Test", "isVibration": True, "vibParams": "10,20,30,40"}]}))
        for sig in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))

    def write_bus(self):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": self.devices}))

    def run_tool(self, name, *args):
        tool = str(ROOT / "tools" / name)
        output = io.StringIO()
        with patch.object(sys, "argv", [tool, *args]), redirect_stdout(output), redirect_stderr(output):
            try:
                runpy.run_path(tool, run_name="__main__")
            except SystemExit as exc:
                return exc.code, output.getvalue()
        return 0, output.getvalue()

    def fake_audio(self):
        (self.root / "audio").write_bytes(struct.pack("<4f", 0, 0, .5, .5) * 240)
        recorder = self.root / "parec"
        recorder.write_text('#!/bin/sh\nexec cat "$(dirname "$0")/audio"\n')
        recorder.chmod(0o755)

    def test_haptics_drives_and_stops_first_apex(self):
        self.fake_audio()
        with patch.object(effects, "rumble", wraps=effects.rumble) as rumble:
            code, output = self.run_tool("flydigi-haptics", "--sink", "test")
        self.assertEqual(code, 0, output)
        writes = [call.args for call in rumble.call_args_list]
        self.assertTrue(any(low or high for _, low, high in writes), output)
        self.assertTrue(all(ctrl.path == "mock:pad1" for ctrl, _, _ in writes))
        self.assertEqual(writes[-1][1:], (0, 0))

    def test_haptics_dump_skips_discovery(self):
        self.fake_audio()
        with patch.object(registry, "open_capable_pad") as opened:
            code, output = self.run_tool("flydigi-haptics", "--sink", "test", "--dump")
        self.assertEqual(code, 0, output)
        opened.assert_not_called()

    def test_wrapper_skips_invalid_preset_without_claim_or_reset(self):
        (self.root / "gamelist.json").write_text(json.dumps({"data": [{
            "id": 1, "enGameName": "Test", "isVibration": True, "vibParams": "1,2,3,4",
            "vibParamsRight": "bad"}]}))
        with patch.object(registry, "open_capable_pad") as opened:
            code, output = self.run_tool("flydigi-run", "Test", "--", sys.executable, "-c", "pass")
        self.assertEqual(code, 0, output)
        self.assertIn("invalid preset", output)
        opened.assert_not_called()

    def test_wrapper_resets_original_pad_after_bus_changes(self):
        # A sleeping Apex appears ahead of the selected pad while the game runs.
        self.devices.insert(0, {"kind": "pad", "code": "k5", "present": False})
        self.write_bus()
        self.devices[0]["present"] = True
        command = [sys.executable, "-c",
                   "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2]); sys.exit(7)",
                   str(self.bus), json.dumps({"hide_real": True, "devices": self.devices})]
        code, output = self.run_tool("flydigi-run", "Test", "--", *command)
        self.assertEqual(code, 7, output)
        self.assertEqual(registry.nodes()[0], "mock:pad0")
        for i in range(len(self.devices)):
            pad = mock.instance(f"mock:pad{i}")
            sides = {1, 2} if i == 2 else set()
            self.assertEqual(set(pad.live_binds), sides, pad.path)
            self.assertEqual({side: mode for side, (mode, _) in pad.live_effects.items()},
                             dict.fromkeys(sides, 0), pad.path)

    def test_wrapper_resets_applied_preset_if_launch_fails(self):
        with self.assertRaises(FileNotFoundError):
            self.run_tool("flydigi-run", "Test", "--", str(self.root / "missing-game"))
        selected = mock.instance("mock:pad1")
        self.assertEqual(set(selected.live_binds), {1, 2})
        self.assertEqual({side: mode for side, (mode, _) in selected.live_effects.items()},
                         {1: 0, 2: 0})

    def test_vader_alone_allows_audio_analysis_and_game_launch(self):
        self.devices = self.devices[:1]
        self.write_bus()
        self.fake_audio()
        with patch.object(effects, "rumble", wraps=effects.rumble) as rumble:
            code, output = self.run_tool("flydigi-haptics", "--sink", "test")
        self.assertEqual(code, 0, output)
        self.assertIn("dump mode", output)
        rumble.assert_not_called()
        code, output = self.run_tool("flydigi-run", "Test", "--", sys.executable, "-c", "raise SystemExit(9)")
        self.assertEqual(code, 9, output)
        vader = mock.instance("mock:pad0")
        self.assertFalse(vader.live_binds or vader.live_effects)


if __name__ == "__main__":
    unittest.main()
