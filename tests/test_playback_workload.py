#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Replay the Go renderer's synthetic reference streams with no device or audio server."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import xhaptics, xhaptics_racing
from flydigi.mock.apex6 import FakeApex6


GOLDEN = ROOT / "xhaptics/cmd/xhaptics-render/testdata/playback.json"


class PlaybackWorkload(unittest.TestCase):
    def setUp(self):
        self.pad = FakeApex6()
        self.original = self.pad.runtime.copy(), self.pad.trigger_runtime.copy()
        self.packets = json.loads(GOLDEN.read_bytes())

    def tearDown(self):
        self.assertEqual(self.original, (self.pad.runtime, self.pad.trigger_runtime))
        self.assertIsNone(self.pad._grip_session)

    def test_synthetic_fusion_schedule(self):
        """Replay 300 audio hops with an optional 104 ms interruption at hop 96."""
        for pause in (0, 0.104):
            with self.subTest(pause=pause):
                self.replay(pause)

    def replay(self, pause):
        now = 0.0
        high_water = missed = 0
        with xhaptics.FusionSession(self.pad, experimental=True, expected_uid=self.pad.uid,
                                    clock=lambda: now, stream_triggers=True) as session:
            packets = [xhaptics._decode_routed(bytes.fromhex(raw), session)
                       for raw in self.packets["fusion"]]
            expected = [(13, .25, -.5, .75), (14, -.5, .5, -.75),
                        (15, 1, -1, .125), (0, 0, 0, 0)]
            self.assertEqual(packets, [[frame] * 8 for frame in expected])
            self.assertEqual(session.period, .008)

            # A 512-sample hop at 48 kHz produces 10/11/11 ticks, grouped
            # into 1/1/2 whole motor packets. During a pause the producer
            # keeps running. Resume once, without issuing a catch-up burst.
            def send_until(limit):
                nonlocal now, missed
                while session.next_packet <= limit and session.queue:
                    now = max(now, session.next_packet)
                    missed += int((now - session.next_packet) / .008 + 1e-8)
                    session.tick()
                    self.assertGreater(session.next_packet, now)

            for hop in range(300):
                at = hop * 512 / 48000
                if hop == 96 and pause:
                    send_until(at)
                    now = at + pause
                if at >= now:
                    send_until(at)
                for frame in ((0,), (1,), (2, 3))[hop % 3]:
                    session._feed_routed(packets[frame])
                high_water = max(high_water, len(session.queue))
            send_until(4.0)
            measured = (high_water, missed, session.sent, session.idle, session.dropped,
                        session.resyncs, session.underruns)
            self.assertEqual(measured, (120, 12, 292, 97, 88, 1, 0) if pause else (32, 0, 300, 100, 0, 0, 0))
            self.assertFalse(session.queue)
        self.assertFalse(session.active)

    def test_horizon_acknowledges_each_record(self):
        # A mode + waveform pair is two records, even in one pipe write.
        # This producer cannot advance unless Python acknowledged both.
        writer = """
import json, sys
records = [bytes.fromhex(s) for s in json.loads(sys.argv[1])]
for group in [records[:1], records[1:3], records[3:4], records[4:5], records[5:]]:
    sys.stdout.buffer.write(b"".join(group))
    sys.stdout.buffer.flush()
    if sys.stdin.buffer.read(len(group)) != b"\\x01" * len(group):
        raise SystemExit(3)
"""
        result = xhaptics_racing.play(self.pad, self.pad.uid,
                                      [sys.executable, "-c", writer, json.dumps(self.packets["horizon"])],
                                      experimental=True, grips=True, synchronize=True)
        self.assertEqual(result, 0)
        self.assertEqual([data for cmd, data in self.pad.history if cmd == 0x57],
                         [bytes([mask]) + bytes(range(24)) for mask in (0x9d, 0x9e)])


if __name__ == "__main__":
    unittest.main()
