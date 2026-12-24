#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run `python3 tests/bench_relay.py` from the checkout for three paired trials.

This is a manual timing probe, with no speed assertions. It exercises the real
legacy feedback worker, DSP and meter with a stub pad and transport. Each 4 ms sleep is followed by one HID report and four 1 ms audio
blocks. The stress case adds 4096 alternating trigger edges in one poll.
Callbacks run synchronously in that poll to make the cost of the burst visible.
The host scheduler affects timings. No USB, HID, evdev, permissions or services
are touched. This does not measure hardware latency or reconnect feel.
"""
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
from statistics import median, quantiles
from struct import pack
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import ds5, effects, relay
from flydigi.runtime import controller_relay, legacy_relay, relay_client
from flydigi.runtime.legacy_feedback import space_station


def report(level, trigger=None):
    data = bytearray(48)
    data[0] = 2
    data[1] = ds5.FLAG0_MOTOR
    data[3] = data[4] = level
    if trigger:
        data[1] |= ds5.FLAG0_RIGHT_TRIGGER
        data[11] = trigger
        data[12:14] = b"\x08\x22"
    return bytes(data)


def trial(burst):
    args = SimpleNamespace(quiet=True, dump=False, no_motion=True, gain=1.0, gate=0,
                           crossover=120, curve=1.0, motors=True, verify=False,
                           experimental_apex6=False, haptics=True)
    reports, motors, triggers, closed, intervals = [], [], [], [], []

    def complete(data):
        assert len(data) == 64
        reports.append(time.perf_counter())
        return True

    def send(payload, wait):
        assert wait == 0
        triggers.append(bytes(payload))

    port = relay_client.FeedbackPort(meter=True)
    client = SimpleNamespace(selector="mock", nodes=None, port=port, wake=SimpleNamespace(fd=-1, notify=lambda: None),
                             check=lambda: None, send_input=complete, receive=lambda sink: nullcontext(port.bind(sink)))
    pad = SimpleNamespace(lock=threading.RLock(), generation=1, drops=0, motion_on=False, motion_fd=None,
                          broken=False, nodes=None,
                          ctrl=SimpleNamespace(path="stub", send=send), connected=True,
                          reader=SimpleNamespace(path="stub", fileno=lambda: -1), name="stub",
                          open=lambda: (True, None), poll=lambda: False, fds=lambda: [],
                          close=lambda: closed.append(True))

    pcm = pack("<hhhh", 0, 0, 8000, -8000) * 48
    silence = bytes(len(pcm))
    edges = {10: 1, 20: 5, 65: 1, 80: 5, 130: 1, 225: 5}

    def poll(*args):
        tick = len(intervals) + 1
        if tick > 240:
            raise KeyboardInterrupt
        time.sleep(0.004)
        start = time.perf_counter()
        if burst and tick == 125:
            for i in range(4096):
                port.on_output(report(i % 255, 1 if i % 2 else 5), time.monotonic())
        port.on_output(report(tick if tick <= 225 else 0, edges.get(tick)), time.monotonic())
        for _ in range(4):
            port.on_audio(pcm if 20 < tick < 220 else silence, time.monotonic())
        intervals.append(1000 * (time.perf_counter() - start))
        return [], [], []

    writer = space_station(pad, args, lambda _: None)
    with patch.object(relay, "PadLink", return_value=pad), patch.object(relay, "build_state"), \
            patch.object(effects, "rumble", lambda c, l, r, wait: motors.append((l, r))), \
            patch("select.select", poll):
        start, cpu = time.perf_counter(), time.process_time()
        legacy_relay.run(args, lambda _: None, controller_relay.Haptics(), client, None, renderer=lambda *_: writer)
        elapsed, cpu = time.perf_counter() - start, time.process_time() - cpu

    delta = [1000 * (b - a) for a, b in zip(reports, reports[1:])]
    return dict(burst=burst, peak_audio=port.peak_audio, peak_edges=writer.inbox.peak_edges,
                stopped=closed == [True] and motors[-1:] == [(0, 0)], sent=len(reports),
                elapsed_ms=round(elapsed * 1000, 1), cpu_ms=round(cpu * 1000, 1),
                period_med_ms=round(median(delta), 3), period_p95_ms=round(quantiles(delta, n=20)[18], 3),
                period_max_ms=round(max(delta), 3), over8ms=sum(d > 8 for d in delta),
                callback_max_ms=round(max(intervals), 3), triggers=len(triggers),
                digest=sha256(b"".join(triggers)).hexdigest()[:10],
                motor_levels=len(motors), received=port.reports, audio=port.haptic_urbs)


if __name__ == "__main__":
    for _ in range(3):
        for stress in (False, True):
            print(json.dumps(trial(stress)), flush=True)
