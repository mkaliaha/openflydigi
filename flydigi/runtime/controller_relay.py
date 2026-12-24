# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Controller client lifecycle, report pacing and diagnostics."""
from __future__ import annotations

from contextlib import closing, contextmanager
import select
import time
from typing import Iterator, Protocol

from .. import ds5, evdev, haptics as haptics_dsp
from .relay_client import Client, FeedbackSink
from .relay_protocol import REPORT_INTERVAL
from .relay_workers import RelayWorker


class Haptics:
    """Per-channel peak of the isochronous stream.

    Channel map established by tone probing on real hardware: ch0 headphone,
    ch1 speaker, ch2 left actuator, ch3 right actuator. Measured at the device,
    both actuator channels carry signal and track each other, ch2 often slightly
    stronger; they are summed because the split is by frequency, not by side.
    """

    NAMES = ("ch0 headphone", "ch1 speaker",
             "ch2 left actuator", "ch3 right actuator")

    # A window counts as "active" above this RMS. Chosen well clear of dither
    # and comfortably below anything audible as an effect.
    ACTIVE_RMS = 200

    def __init__(self):
        self.urbs = 0
        self.frames = 0
        self.peaks = [0, 0, 0, 0]
        self._reset_window()

    def _reset_window(self):
        self.sumsq = [0.0, 0.0, 0.0, 0.0]
        self.samples = 0
        self.active = [0, 0, 0, 0]
        self.windows = 0

    def feed(self, data):
        sumsq, peaks, frames = haptics_dsp.channel_energy(data)
        if not frames:
            return
        self.urbs += 1
        self.frames += frames
        self.windows += 1
        self.samples += frames
        for ch in range(4):
            self.sumsq[ch] += sumsq[ch]
            if peaks[ch] > self.peaks[ch]:
                self.peaks[ch] = peaks[ch]
            if (sumsq[ch] / frames) ** 0.5 >= self.ACTIVE_RMS:
                self.active[ch] += 1

    def summary(self):
        """RMS and activity over the window, then reset.

        Peak alone is a trap: a single sample sets it and nothing ever lowers
        it, so a momentary click at stream open looks identical to continuous
        haptics. Activity fraction is what the original hardware measurement
        used -- "ch3 active in 87% of 373 sampled windows".
        """
        if not self.windows:
            return "no isochronous data this window"
        parts = []
        for ch, name in enumerate(self.NAMES):
            rms = (self.sumsq[ch] / max(1, self.samples)) ** 0.5
            pct = 100.0 * self.active[ch] / self.windows
            parts.append(f"{name}: rms={rms:7.1f} active={pct:5.1f}% "
                         f"peak={self.peaks[ch]}")
        out = f"{self.windows} urbs\n       " + "\n       ".join(parts)
        self._reset_window()
        return out


class PadOutput(Protocol):
    worker: RelayWorker

    def status(self) -> str: ...


class PadInput:
    """State and counters shared by the two physical input adapters."""

    def __init__(self, pad, args, feedback):
        self.pad, self.args, self.feedback = pad, args, feedback
        self.state = ds5.InputState()
        self.frames = self.motion_frames = 0
        self.motion_seconds = 0.0

    def read_motion(self):
        started = time.monotonic()
        sample = self.pad.read_motion()
        self.motion_seconds += time.monotonic() - started
        return started, sample

    def pack(self, now):
        return self.state.pack()


@contextmanager
def receive(client: Client, pad, sink: FeedbackSink, log):
    """Receive during discovery and keep the socket through physical cleanup."""
    with closing(pad), client.receive(sink):
        client.check()
        connected, problem = pad.open()
        if connected:
            log(f"input: {pad.name} ({pad.reader.path})")
        if problem:
            log(problem)
        client.check()
        yield


@contextmanager
def running_feedback(output: PadOutput, client: Client) -> Iterator[PadOutput]:
    def stopped():
        # A writer may fail while the input loop is still polling the pad.
        client.port.bind(None)
        client.wake.notify()

    worker = output.worker
    worker.on_exit = stopped
    try:
        worker.start()
        yield output
    finally:
        # Drain callbacks before retiring the writer. Keep the connection
        # and masked handles until physical cleanup finishes.
        client.port.bind(None)
        worker.close()
        worker.check()


def _loopback(client, log):
    try:
        path, name = client.gamepad_node()
        if not path:
            log("verify: virtual DualSense evdev node not found")
            return None
        reader = evdev.Reader(path)
    except OSError as exc:
        log(f"verify: cannot open virtual input: {exc}")
        return None
    log(f"verify: reading back {name} ({path})")
    return reader


def serve(source, client, meter, log, publish):
    stats = Reports(source, client.port, meter, log, publish)
    try:
        with running_feedback(source.feedback, client):
            _poll(source, client, stats, log)
    except KeyboardInterrupt:
        log("stopping")
    finally:
        stats.finish()


def _poll(source, client, stats, log):
    wake = client.wake.fd
    next_report = 0.0
    # Give hid-playstation time to create evdev without delaying either worker.
    verify_at = time.monotonic() + 1.5 if source.args.verify else None
    loopback = None
    try:
        while True:
            client.check()
            source.feedback.worker.check()
            source.poll()
            watch = source.pad.fds() + [wake]
            if verify_at is not None and time.monotonic() >= verify_at:
                loopback = _loopback(client, log)
                verify_at = None
            if loopback:
                watch.append(loopback.fileno())
            timeout = max(0.0, next_report - time.monotonic())
            ready, _, _ = select.select(watch, [], [], timeout)
            if wake in ready:
                continue  # check worker completion before touching the pad
            started = time.monotonic()
            source.read(ready)
            if loopback and loopback.fileno() in ready:
                try:
                    if loopback.read():
                        stats.verified += 1
                except OSError as exc:
                    log(f"verify: stopped reading virtual input: {exc}")
                    loopback.close()
                    loopback = None
            # Early input keeps the current deadline. After a stall send just
            # the newest state and never burst to catch up on missed reports.
            now = time.monotonic()
            if now >= next_report:
                next_report = now + REPORT_INTERVAL
                if client.send_input(source.pack(now)):
                    stats.sent += 1
            stats.tick(started)
    finally:
        if loopback:
            loopback.close()


class Reports:
    """Optional level metering and status counters on the input thread."""

    def __init__(self, source, port, meter, log, publish):
        self.publish = publish
        self.source = source
        self.port = port
        self.meter = meter
        self.log = log
        self.sent = self.verified = 0
        self._next_status = time.monotonic() + 10.0
        self._worst = self._slow = 0

    def tick(self, started):
        if self.meter:
            for block in self.port.meter_blocks():
                self.meter.feed(block)
        now = time.monotonic()
        elapsed = now - started
        self._worst = max(self._worst, elapsed)
        self._slow += elapsed > 0.010
        if now < self._next_status:
            return
        self._next_status = now + 10.0
        source = self.source
        counters = dict(reports=self.sent, evdev=source.frames, motion=source.motion_frames,
                        out=self.port.reports, iso_urbs=self.port.haptic_urbs,
                        pad=int(source.pad.connected), drops=source.pad.drops)
        if source.args.verify:
            counters["loopback"] = self.verified
        if self.publish is not None:
            try:
                self.publish.applied("stats", counters)
            except OSError as exc:
                self.log(f"could not publish relay counters: {exc}")
        line = " ".join(f"{key}={value}" for key, value in counters.items())
        if self.meter:
            line += f"\n       {self.meter.summary()}"
        line += f"\n       {source.feedback.status()}"
        line += (f"\n       time: motion={source.motion_seconds * 1000:.0f}ms "
                 f"worst_iter={self._worst * 1000:.1f}ms over10ms={self._slow}")
        self._slow = self._worst = 0
        source.motion_seconds = 0.0
        self.log(line)

    def finish(self):
        source, meter, log = self.source, self.meter, self.log
        log(f"{self.sent} input reports sent, {source.frames} evdev frames, "
            f"{source.motion_frames} motion frames, {self.port.reports} output reports, "
            f"{source.pad.drops} pad disconnections ridden out")
        if meter:
            log(f"haptics: {meter.urbs} URBs, {meter.frames} frames")
            log(f"peaks: {meter.summary()}")
