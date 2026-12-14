# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""DualSense USB/IP session ownership, host polling and diagnostics."""
from contextlib import ExitStack
import select
import time

from .. import ds5_apex6, dsmode, evdev, haptics as haptics_dsp, usbip
from ..ds5_usbip import EP_HID_IN, DualSense
from ..relay import best_effort
from .legacy_feedback import Inbox
from .legacy_relay import connected_input, running_feedback
from .relay_workers import Wakeup

# The DualSense's interrupt IN endpoint declares bInterval 6, i.e. 32 microframes
# = 4 ms. Offering a report more often than the host polls just wastes work; a
# parked URB is the only thing that can carry one.
POLL_INTERVAL = 0.004

# How many iterations in a row may fail before the relay gives up and takes the
# pad away. Consecutive, so an intermittent fault is ridden out indefinitely
# while a fault that repeats every 4 ms ends the session in under a tenth of a
# second -- with twenty lines in the log saying what it was.
CRASH_LIMIT = 20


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


def serve(args, log):
    log = best_effort(log)
    meter = Haptics() if args.haptics else None
    if args.experimental_apex6:
        return ds5_apex6.run(args, log, meter)

    inbox = Inbox(meter=args.haptics)
    device = DualSense(on_output=inbox.on_output,
                       on_haptics=inbox.on_haptics if (meter or args.motors) else None)
    server = usbip.Server(device)
    with Wakeup() as wake:
        server.worker.on_exit = wake.notify
        with dsmode.attached(server, args, log) as (selector, publish, mask):
            server.worker.check()
            with connected_input(args, selector, publish, mask, log) as source:
                serve_pad(args, source, server, inbox, wake, meter, log)


def _loopback(session, server, wake, log):
    # Wait for the virtual input nodes, or wake early if the server failed.
    select.select([wake.fd], [], [], 1.5)
    server.worker.check()
    path, name = server.device.gamepad_node()
    if not path:
        log("verify: no 054c:0ce6 input node found -- hid-playstation did not create one")
        return None
    try:
        reader = evdev.Reader(path)
    except OSError as exc:
        log(f"verify: cannot open {path}: {exc}")
        return None
    session.callback(reader.close)
    log(f"verify: reading back {name} ({path})")
    return reader


def serve_pad(args, source, server, inbox, wake, meter, log):
    audio = (haptics_dsp.UsbRumble(gain=args.gain, crossover=args.crossover,
                                   gate=args.gate, curve=args.curve) if args.motors else None)
    with ExitStack() as session:
        loopback = _loopback(session, server, wake, log) if args.verify else None
        server.worker.check()
        stats = None
        try:
            with running_feedback(source.pad, inbox, wake, None if args.quiet else log, audio=audio) as feedback:
                stats = Reports(source, inbox, feedback, server.device, meter, log)
                _poll(source, server, feedback, loopback, wake, stats, log)
        except KeyboardInterrupt:
            log("stopping")
        finally:
            if stats is not None:
                stats.finish()


def _poll(source, server, feedback, loopback, wake, stats, log):
    inbox = feedback.inbox
    next_report = 0.0
    crashes = 0
    while True:
        # Worker failures and reconnection/physical masking errors are
        # terminal. Do not retry a partially established physical session.
        server.worker.check()
        feedback.worker.check()
        source.poll(inbox)
        watch = source.pad.fds() + [wake.fd]
        if loopback:
            watch.append(loopback.fileno())
        try:
            ready, _, _ = select.select(watch, [], [], POLL_INTERVAL)
            if wake.fd in ready:
                continue  # check worker completion outside the retry policy
            started = time.monotonic()
            source.read(ready)
            if loopback and loopback.fileno() in ready and loopback.read():
                stats.verified += 1
            # A parked URB can only carry one report. Retain the established
            # 4 ms pacing independently of how often the motion fd is ready.
            now = time.monotonic()
            if now >= next_report:
                next_report = now + POLL_INTERVAL
                if server.complete_one(EP_HID_IN, source.state.pack()):
                    stats.sent += 1
            stats.tick(started)
            crashes = 0
        except Exception as exc:
            # One bad poll must not take away the game's virtual audio device.
            crashes += 1
            log(f"iteration failed ({crashes}/{CRASH_LIMIT}): {exc!r}")
            if crashes >= CRASH_LIMIT:
                raise


class Reports:
    """Optional level metering and status counters on the input thread."""

    def __init__(self, source, inbox, feedback, device, meter, log):
        self.source = source
        self.inbox = inbox
        self.feedback = feedback
        self.device = device
        self.meter = meter
        self.log = log
        self.sent = self.verified = 0
        self._next_status = time.monotonic() + 10.0
        self._dsp_seconds = 0.0
        self._worst = self._slow = 0

    def tick(self, started):
        if self.meter:
            for block in self.inbox.meter_blocks():
                self.meter.feed(block)
        now = time.monotonic()
        elapsed = now - started
        self._worst = max(self._worst, elapsed)
        self._slow += elapsed > 0.010
        if now < self._next_status:
            return
        self._next_status = now + 10.0
        source, inbox, feedback = self.source, self.inbox, self.feedback
        line = (f"reports={self.sent} evdev={source.frames} motion={source.motion_frames}"
                f" out={inbox.reports} iso_urbs={self.device.haptic_urbs}"
                f" pad={int(source.pad.connected)} drops={source.pad.drops}")
        if source.args.verify:
            line += f" loopback={self.verified}"
        if self.meter:
            line += f"\n       {self.meter.summary()}"
        if feedback.audio:
            line += f"\n       motors={feedback.motors} stale_dropped={inbox.dropped_audio}"
        dsp = feedback.dsp_seconds
        line += (f"\n       time: motion={source.motion_seconds * 1000:.0f}ms "
                 f"dsp={(dsp - self._dsp_seconds) * 1000:.0f}ms worst_iter={self._worst * 1000:.1f}ms over10ms={self._slow} "
                 f"edge_peak={inbox.peak_edges} edge_dropped={inbox.dropped_edges}")
        self._slow = self._worst = 0
        self._dsp_seconds = dsp
        source.motion_seconds = 0.0
        if self.device.stalls:
            line += f"\n       STALLS {self.device.stalls}"
        self.log(line)

    def finish(self):
        source, meter, device, log = self.source, self.meter, self.device, self.log
        log(f"{self.sent} reports served, {source.frames} evdev frames, "
            f"{source.motion_frames} motion frames, {self.inbox.reports} output reports, "
            f"{source.pad.drops} pad disconnections ridden out")
        if meter:
            log(f"haptics: {meter.urbs} URBs, {meter.frames} frames")
            log(f"peaks: {meter.summary()}")
        if device.first_iso:
            info = device.first_iso
            log(f"first iso URB: packets={info['packets']} data_len={info['data_len']} "
                f"sum(length)={info['sum_length']} contiguous={info['tiles']}")
            for desc in info["descriptors"]:
                log(f"  descriptor (offset,len,actual,status): {desc}")
            if info["sum_length"] != info["data_len"]:
                log("  !! descriptors do not account for the data -- unpacking is WRONG, zero peaks mean nothing")
        if device.stalls:
            log(f"stalled endpoints: {device.stalls}")
