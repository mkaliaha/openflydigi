#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Compare game trigger reports with offline xHaptics Engine execution."""
from collections import deque
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import ds5_trigger, gpa6
from flydigi.mock.apex6 import FakeApex6


class TriggerTests(unittest.TestCase):
    def test_native_game_commands(self):
        fixture = json.loads((ROOT / "tests/fixtures/apex6-game-triggers.json").read_text())
        for case in fixture["cases"]:
            with self.subTest(case=case):
                if not case["frames"]:  # malformed enabled input produced no native action
                    with self.assertRaises(ValueError):
                        ds5_trigger.native_mode(case["mode"], case["params"])
                    continue
                pad = FakeApex6()
                protocol = gpa6.Protocol(pad)
                previous_map = pad.ram(6)
                mode, params = ds5_trigger.native_mode(case["mode"], case["params"])
                sides = (0, 1) if case["side"] == 3 else (case["side"] - 1,)
                if case["fault"]:
                    pad.faults[0x53] = deque([case["fault"]])
                self.assertEqual(len(sides), len(case["success"]))
                with patch.object(pad, "send", wraps=pad.send) as send:
                    for side, success in zip(sides, case["success"]):
                        if success:
                            protocol.mode(side, mode, params)
                            self.assertEqual(pad.trigger_runtime[side], (mode, params))
                        else:
                            error = {"write_error": OSError, "drop": gpa6.ReplyTimeout,
                                     "error": gpa6.ProtocolError}[case["fault"]]
                            with self.assertRaises(error):
                                protocol.mode(side, mode, params)
                self.assertEqual([call.args[0][1:].hex() for call in send.call_args_list],
                                 case["frames"])
                if case["fault"] != "write_error":
                    self.assertEqual([{"command": call.args[0][3],
                                       "timeout_ms": round(call.kwargs["wait"] * 1000)}
                                      for call in send.call_args_list], case["waits"])
                self.assertEqual(pad.ram(6), previous_map)

    def test_two_active_sides_and_clear_preserve_peer_grips_and_ram(self):
        for features in (0x77, 0xf7):
            pad = FakeApex6(features=features)
            protocol = gpa6.Protocol(pad)
            grips, ram = pad.runtime.copy(), pad.ram(6)
            left = ds5_trigger.native_mode(2, [4, 7, 10, 9])
            right = ds5_trigger.native_mode(3, [5, 0, 12, 8])
            protocol.mode(0, *left)
            protocol.mode(1, *right)
            self.assertEqual(pad.trigger_runtime, {0: left, 1: right})
            protocol.mode(0, *ds5_trigger.native_mode(1, [64, 96]))
            self.assertEqual(pad.trigger_runtime, {0: (0, b""), 1: right})
            self.assertEqual((pad.runtime, pad.ram(6)), (grips, ram))

    def test_emulator_refuses_unsupported_or_persistent_game_modes(self):
        data = bytes.fromhex("01 40 01 01")
        for features, area, side, params in (
                (0xf7, 0, 0, data), (0xf7, 1, 2, data), (0xf7, 1, 0, data[:3]),
                (0xf7, 1, 1, b"\x02" + data[1:]), (0xe7, 1, 0, data)):
            with self.subTest(features=features, area=area, side=side, params=params):
                pad = FakeApex6(features=features)
                protocol = gpa6.Protocol(pad)
                initial = pad.ram(6), pad.trigger_runtime.copy()
                status = protocol.ask(0x53, 1, bytes((area, side, 4)) + params)
                self.assertNotEqual(status, b"\0")
                with self.assertRaises(ValueError):
                    protocol.configure_trigger(side, 4, params)
                self.assertEqual(len(pad.history), 1)
                self.assertEqual((pad.ram(6), pad.trigger_runtime), initial)


if __name__ == "__main__":
    unittest.main()
