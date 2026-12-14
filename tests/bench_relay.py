#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run `python3 tests/bench_relay.py` from the checkout for three paired trials.

This is a manual timing probe, with no speed assertions. It exercises the real
legacy USB/IP feedback worker, DSP and meter, with a stub controller and USB
owner. Each 4 ms sleep is followed by one HID report and four 1 ms audio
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

from flydigi import ds5, dsmode, effects, relay, usbip
from flydigi.runtime import usbip_relay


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

    def complete(ep, data):
        assert len(data) == 64
        reports.append(time.perf_counter())
        return True

    def send(payload, wait):
        assert wait == 0
        triggers.append(bytes(payload))

    device = SimpleNamespace(haptic_urbs=0, first_iso=None, stalls=None)
    server = SimpleNamespace(worker=SimpleNamespace(check=lambda: None), device=device, complete_one=complete)
    pad = SimpleNamespace(lock=threading.RLock(), generation=1, drops=0, motion_on=False, broken=False,
                          ctrl=SimpleNamespace(path="stub", send=send), has_triggers=True, connected=True,
                          reader=SimpleNamespace(path="stub", fileno=lambda: -1), name="stub",
                          open=lambda: (True, None), poll=lambda: False, fds=lambda: [],
                          close=lambda: closed.append(True))

    def virtual(**callbacks):
        vars(device).update(callbacks)
        return device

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
                device.on_output(report(i % 255, 1 if i % 2 else 5))
        device.on_output(report(tick if tick <= 225 else 0, edges.get(tick)))
        for _ in range(4):
            device.on_haptics(pcm if 20 < tick < 220 else silence, ())
            device.haptic_urbs += 1
        intervals.append(1000 * (time.perf_counter() - start))
        return [], [], []

    with patch.object(usbip_relay, "DualSense", virtual), patch.object(usbip, "Server", return_value=server), \
            patch.object(dsmode, "attached", return_value=nullcontext(("mock", None, None))), \
            patch.object(relay, "PadLink", return_value=pad), patch.object(relay, "build_state"), \
            patch.object(effects, "rumble", lambda c, l, r, wait: motors.append((l, r))), \
            patch("select.select", poll):
        start, cpu = time.perf_counter(), time.process_time()
        usbip_relay.serve(args, lambda _: None)
        elapsed, cpu = time.perf_counter() - start, time.process_time() - cpu

    inbox = device.on_output.__self__
    delta = [1000 * (b - a) for a, b in zip(reports, reports[1:])]
    return dict(burst=burst, peak_audio=inbox.peak_audio, peak_edges=inbox.peak_edges,
                stopped=closed == [True] and motors[-1:] == [(0, 0)], sent=len(reports),
                elapsed_ms=round(elapsed * 1000, 1), cpu_ms=round(cpu * 1000, 1),
                period_med_ms=round(median(delta), 3), period_p95_ms=round(quantiles(delta, n=20)[18], 3),
                period_max_ms=round(max(delta), 3), over8ms=sum(d > 8 for d in delta),
                callback_max_ms=round(max(intervals), 3), triggers=len(triggers),
                digest=sha256(b"".join(triggers)).hexdigest()[:10],
                motor_levels=len(motors), received=inbox.reports, audio=device.haptic_urbs)


if __name__ == "__main__":
    for _ in range(3):
        for stress in (False, True):
            print(json.dumps(trial(stress)), flush=True)
