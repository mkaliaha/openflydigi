#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Self-test for the Forza telemetry parser and rule engine.

Builds synthetic Data Out packets and checks which rules fire. Use --real-data
to exercise the downloaded Flydigi rules with the same packets.

    python3 tests/test_forza.py
"""
import os
import socket
import struct
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flydigi import forza, games  # noqa: E402
from flydigi.cli import forza as cli
from tests import game_data
from tests.fake_pad import FakePad


def make_packet(length=324, **values):
    """Build a Data Out datagram with the given DataPacket fields set."""
    buf = bytearray(length)
    shift = forza.BUFFER_OFFSETS[length]
    values.setdefault("IsRaceOn", 1.0)
    for name, value in values.items():
        kind, offset, shifted = forza.FIELDS[name]
        size, fmt = forza._READERS[kind]
        struct.pack_into(fmt, buf, offset + (shift if shifted else 0), value)
    return bytes(buf)


class Recorder(FakePad):
    """Record both the live effects and acknowledged Normal commands."""

    def __init__(self):
        super().__init__()
        self.sent = []

    def send(self, buf, wait=0.3, until=None):
        self.sent.append((buf[3], buf[6], buf[7], list(buf[8:13])))
        return super().send(buf, wait=wait, until=until)

    def modes(self):
        return [(side, mode) for _cmd, side, mode, _params in self.sent]


def run_case(cfg, name, packets, expect=None, forbid=None):
    """Check that (side, mode) `expect` fires, and/or that `forbid` does not.

    Other rules may legitimately fire alongside -- e.g. the regain-traction rule
    matches whenever slip is near zero -- so cases assert on a specific effect
    rather than on the absence of all output.
    """
    rec = Recorder()
    engine = forza.Engine(cfg, rec)
    for raw in packets:
        parsed = forza.parse(raw)
        assert parsed is not None, "packet failed to parse"
        engine.feed(parsed)
    got = rec.modes()
    ok = True
    if expect is not None:
        ok = ok and expect in got
    if forbid is not None:
        ok = ok and forbid not in got
    print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        print(f"        expected={expect} forbid={forbid} got={got}")
    return ok


def test_menu(cfg):
    for length in (311, 324):
        pad = Recorder()
        engine = forza.Engine(cfg, pad)
        slip = forza.parse(make_packet(length, Gear=3, TireSlipRatioRearRight=0.9))
        brake = forza.parse(make_packet(length, Gear=3, Speed=40, Brake=120, TireSlipRatioRearRight=0.9))
        menu = forza.parse(make_packet(length, IsRaceOn=0, Gear=4, Accelerator=180))
        engine.feed(menu)
        assert not pad.sent
        engine.feed(slip)
        engine.feed(brake)
        engine.feed(menu)
        engine.feed(menu)
        assert pad.live_effects == {1: (0, []), 2: (0, [])}
        # The held brake matches on resume. The next frame reaches the slip rule.
        engine.feed(brake)
        engine.feed(brake)
        assert pad.modes() == [(2, 2), (1, 2), (1, 0), (2, 0), (1, 2), (2, 2)], pad.sent
    print("  PASS  menu releases both sides once and driving resumes with fresh rules")
    return True


def test_delayed_effects():
    cfg = {"actions": [{
        "filters": [{"key": "Brake", "changed": True}],
        "trigger": {"side": "left", "mode": 2},
        "duration": 0.25, "afterTrigger": {"side": "left", "mode": 1},
    }]}
    pad = Recorder()
    engine = forza.Engine(cfg, pad)
    brake = forza.parse(make_packet(Brake=100))
    with patch.object(forza, "monotonic", return_value=0.0) as clock:
        engine.feed(brake)
        assert engine.receive_timeout() == 0.25
        clock.return_value = 0.25
        engine.feed(forza.parse(make_packet(IsRaceOn=0)))
        clock.return_value = 1.0
        engine.flush_pending()
        assert pad.modes() == [(1, 2), (1, 0), (2, 0)]
        engine.feed(brake)
        # A late packet arrives before the socket reports a timeout.
        clock.return_value = 1.6
        engine.feed(brake)
        assert pad.modes()[3:] == [(1, 2), (1, 0), (2, 0), (1, 2)]
        clock.return_value = 1.85
        engine.flush_pending()
        assert pad.modes()[-1] == (1, 1)
    print("  PASS  menu and expiry cancel delayed effects, fresh timers still fire")
    return True


def test_listener(path):
    pad = Recorder()
    drive = make_packet(Gear=3, TireSlipRatioRearRight=0.9)
    menu = make_packet(IsRaceOn=0)
    # None means recvfrom timed out. Junk must neither refresh nor mask expiry.
    events = [(0, None), (1, drive), (1.25, drive), (1.749, b"?"), (1.75, None),
              (2.25, None), (3, drive), (3.5, b"?"), (3.6, drive), (3.7, menu)]

    with patch.object(forza, "monotonic", return_value=0) as clock, \
            patch.object(forza, "listen") as listen, \
            patch.object(cli.registry, "open_capable_pad", return_value=pad) as open_pad, \
            patch.object(cli, "log"):
        def receive(_size):
            waits[clock.return_value] = listen.return_value.settimeout.call_args.args[0]
            try:
                clock.return_value, raw = next(events_left)
            except StopIteration:
                raise KeyboardInterrupt
            if raw is None:
                raise socket.timeout
            return raw, None

        listen.return_value.recvfrom.side_effect = receive
        args = ["--config", str(path), "--quiet"]
        waits = {}
        events_left = iter(events)
        status = cli.main(args)
        assert status == 0
        assert 0 < waits[1.749] < 0.002, waits
        assert waits[1.75] == waits[3.5] == 0.5, waits
        reset = [(1, 0), (2, 0)]
        # Three pauses (silence, junk, menu) plus the independent exit cleanup.
        assert pad.modes() == ([(2, 2)] + reset) * 3 + reset, pad.sent
        open_pad.reset_mock()
        events_left = iter(events)
        status = cli.main(args + ["--dump"])
        assert status == 0
        open_pad.assert_not_called()
    print("  PASS  listener expires at 500 ms despite junk, stays idle and keeps dump read-only")
    return True


def main():
    path = (games.data_path("configs/forza.json") if game_data.use_real_data()
            else game_data.FIXTURES / "synthetic-forza.json")
    cfg = forza.load_config(path)

    results = []

    # Format detection
    assert forza.parse(make_packet(324)) is not None
    assert forza.parse(make_packet(311)) is not None
    assert forza.parse(bytes(232)) is None, "sled format should be ignored"
    assert forza.parse(bytes(99)) is None, "unknown size should be ignored"
    print("  PASS  packet format detection (324 / 311 accept, 232 / junk reject)")
    results.append(True)

    # Field decoding, including the 12-byte shift on 324-byte packets
    p = forza.parse(make_packet(324, Gear=4, Accelerator=200, Speed=42.5))
    assert p["Gear"] == 4, p["Gear"]
    assert p["Accelerator"] == 200
    assert abs(p["Speed"] - 42.5) < 0.01
    p311 = forza.parse(make_packet(311, Gear=6, Speed=10.0))
    assert p311["Gear"] == 6 and abs(p311["Speed"] - 10.0) < 0.01
    print("  PASS  field decoding with buffer offset (324 and 311)")
    results.append(True)

    # Gear shift -> right trigger, mode 2. Needs Gear changed AND Accelerator > 0.
    results.append(run_case(
        cfg, "gear shift fires on right trigger",
        [make_packet(Gear=2, Accelerator=180), make_packet(Gear=3, Accelerator=180)],
        (2, 2),
    ))

    # Same gear change but throttle closed -> the gear-shift effect must not fire.
    results.append(run_case(
        cfg, "gear shift suppressed with throttle closed",
        [make_packet(Gear=2, Accelerator=0), make_packet(Gear=3, Accelerator=0)],
        forbid=(2, 2),
    ))

    # High-speed braking -> left trigger, mode 2 (Speed > 25 and Brake changed).
    results.append(run_case(
        cfg, "high-speed braking fires on left trigger",
        [make_packet(Speed=40.0, Brake=0, Gear=3),
         make_packet(Speed=40.0, Brake=120, Gear=3)],
        (1, 2),
    ))

    # Loss of traction -> right trigger, mode 2, via the 'or' fold across slip fields.
    results.append(run_case(
        cfg, "loss of traction fires on right trigger",
        [make_packet(Gear=3, TireSlipRatioRearRight=0.9)],
        (2, 2),
    ))

    # Effects persist, so an unchanged effect must not be resent.
    rec = Recorder()
    engine = forza.Engine(cfg, rec)
    for _ in range(10):
        engine.feed(forza.parse(make_packet(Gear=3, TireSlipRatioRearRight=0.9)))
    dedup_ok = len(rec.sent) == 1
    print(f"  {'PASS' if dedup_ok else 'FAIL'}  identical effect sent once, not per packet"
          f" ({len(rec.sent)} write(s))")
    results.append(dedup_ok)

    results.append(test_menu(cfg))
    results.append(test_delayed_effects())
    results.append(test_listener(path))

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
