# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Stereo PCM -> experimental Apex 6 linear grip output.

This is a sample stream, not the rotary-motor RMS mailbox in haptics.py.
Session is driven from one owning thread; feed/tick accept a fake clock for
deterministic scheduling tests. No audio, HID or timing dependency is required.
"""
from collections import deque
from collections.abc import Iterable
from contextlib import contextmanager
import math
import os
import struct
import time

from . import device, gpa6, identity
from .domain.devices import Observation, Operation, support

RATE = 1000
SAMPLES = 8
PERIOD = SAMPLES / RATE


def verify_output(ctrl, info, uid, operation):
    """Use the current command 1 and 4 replies without repeating either read."""
    device_type = info["device_type"]
    product = info.get("usb_product")
    obs = Observation("pad", ctrl.path, uid=uid, device_type=device_type, usb_product=product,
                      code=identity.code_for(device_type, product), dialect="gpa6", features=info["features_raw"])
    decision = support(obs, operation)
    if not decision.available:
        raise identity.WrongDevice(decision.reason)


@contextmanager
def rumble_reader(ctrl, *, experimental=False, expected_uid):
    """Lend the Fusion worker a read-only hidraw descriptor and report capabilities.

    Keep the owning controller claimed for the entire reporting lifetime.
    A dup would compete with command replies and the waveform writer's drain.
    """
    if not experimental:
        raise ValueError("rumble reporting requires experimental=True")
    protocol = gpa6.Protocol(ctrl)
    with ctrl.claim(timeout=0):
        if getattr(ctrl, "_rumble_reader", False):
            raise device.DeviceBusy("this controller already has a rumble reader")
        info = identity.require_apex6_info(ctrl)
        verify_output(ctrl, info, expected_uid, Operation.LIVE)
        if protocol.uid() != expected_uid:
            raise identity.WrongDevice("expected the selected Apex 6 with waveform actuators")
        if getattr(ctrl, "fd", None) is None:
            raise gpa6.ProtocolError("rumble capture requires a live hidraw device")
        fd = os.open(ctrl.path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            ctrl._rumble_reader = True
            ctrl.check_connected()
            if os.fstat(fd).st_rdev != os.fstat(ctrl.fd).st_rdev:
                raise identity.WrongDevice("rumble reader opened a different HID device")
            try:
                protocol.rumble_reporting(1)
                protocol.rumble_reporting(3)
                yield fd, info
            finally:
                ctrl.check_connected()
                if protocol.uid() != expected_uid:
                    raise identity.WrongDevice("controller changed before rumble cleanup")
                protocol.rumble_reporting(2)
        finally:
            ctrl._rumble_reader = False
            os.close(fd)


# The per-sample Python multiply loop can consume nearly a whole A53
# core at 1 kHz. Keep the same FIR on Python versions before 3.12.
if hasattr(math, "sumprod"):
    from math import sumprod as _dot
else:
    def _dot(values: Iterable[float], taps: Iterable[float], /) -> float:
        return sum(x * t for x, t in zip(values, taps))


class StereoResampler:
    """48 kHz s16le PCM, stereo or DS5 four-channel, to 1 kHz stereo.

    A 769-tap Blackman-windowed sinc (350 Hz cutoff) filters before decimation.
    Its eight millisecond group delay is fixed; byte/frame and filter history
    survive arbitrary input chunk boundaries. Channels never mix.
    """
    def __init__(self, channels=2, gain=1.0):
        if channels not in (2, 4) or not math.isfinite(gain) or not 0 <= gain <= 4:
            raise ValueError("expected 2/4 channels and finite gain from 0 to 4")
        self.channels, self.gain = channels, gain
        taps = []
        for i in range(769):
            x = i - 384
            sinc = 2 * 350 / 48000 if x == 0 else math.sin(2 * math.pi * 350 * x / 48000) / (math.pi * x)
            window = 0.42 - 0.5 * math.cos(2 * math.pi * i / 768) + 0.08 * math.cos(4 * math.pi * i / 768)
            taps.append(sinc * window)
        total = sum(taps)
        self.taps = [t / total for t in taps]
        self.reset()

    def reset(self):
        self.left = deque([0.0] * 769, maxlen=769)
        self.right = deque([0.0] * 769, maxlen=769)
        self.pending = b""
        self.phase = 0

    def feed(self, pcm):
        buf = self.pending + pcm
        width = self.channels * 2
        usable = len(buf) // width * width
        self.pending = buf[usable:]
        result = []
        for samples in struct.iter_unpack("<" + "h" * self.channels, buf[:usable]):
            self.left.append(samples[-2] / 32768.0)
            self.right.append(samples[-1] / 32768.0)
            self.phase += 1
            if self.phase == 48:
                self.phase = 0
                result.append((_dot(self.left, self.taps) * self.gain,
                               _dot(self.right, self.taps) * self.gain))
        return result


class GripSession:
    """Exclusive, UID-bound grip session with disable and replay on every exit.

    By default setup disables triggers. The DualSense relay enables their
    waveform channel on capable pads. Cleanup disables streaming, reads
    current motor RAM and replays the decoded settings without ACKs.
    """
    operation = Operation.LIVE

    def __init__(self, ctrl, *, experimental=False, expected_uid=None,
                 channels=2, gain=1.0, clock=time.monotonic, max_latency=0.040,
                 stream_triggers=False, stream_grips=True):
        if not experimental:
            raise identity.WrongDevice("Apex 6 grip output requires explicit experimental opt-in")
        if not PERIOD <= max_latency <= 0.100 or not math.isfinite(max_latency):
            raise ValueError("max latency must be between 8 and 100 ms")
        self.ctrl, self.protocol = ctrl, gpa6.Protocol(ctrl)
        self.expected_uid, self.clock = expected_uid, clock
        self.resampler = StereoResampler(channels, gain)
        self.max_latency = max_latency
        self.stream_triggers = stream_triggers
        self.stream_grips = stream_grips
        self.period = PERIOD
        self.capacity = int(max_latency * RATE)
        self.queue: deque[tuple[float, float, float]] = deque()
        self.active = self.dirty = False
        self._claim = None
        self.sent = self.dropped = self.underruns = 0
        self.last_feed = None

    def start(self):
        if self._claim is not None:
            raise RuntimeError("grip session already started")
        claim = self.ctrl.claim(timeout=0)
        claim.__enter__()
        if getattr(self.ctrl, "_grip_session", None) is not None:
            claim.__exit__(None, None, None)
            raise device.DeviceBusy("this controller already has a grip session")
        self.ctrl._grip_session = self
        self._claim = claim
        try:
            # Command 1 identifies both the model and its actuators. Some
            # firmware suppresses an immediate duplicate of the same query.
            self.info = identity.require_apex6_info(self.ctrl)
            self.uid = self.protocol.uid()
            if self.expected_uid is not None and self.uid != self.expected_uid:
                raise identity.WrongDevice("selected Apex 6 UUID changed; refusing replacement pad")
            verify_output(self.ctrl, self.info, self.uid, self.operation)
            self.versions = self.protocol.versions()
            self.slot = self.protocol.slot()
            self._restore_grip_modes = self.info["haptic_grip"]
            self._prepare_output()
            # Verify before enabling motor output or taking cleanup ownership.
            if self.protocol.uid() != self.uid:
                raise identity.WrongDevice("selected Apex 6 UUID changed before starting motor output")
            # A partial setup can change the pad even if a later write fails.
            self.dirty = True
            self._enable_stream()
            self.active = True
            self.queue.clear()
            self.resampler.reset()
            self.last_feed = None
            self.next_packet = self.clock()
            return self
        except BaseException as exc:
            self._stop_after_error(exc)
            raise

    def _enable_stream(self):
        self.protocol.grip_stream(True, linear_grips=self.info["haptic_grip"],
                                  triggers=self.stream_triggers and self.info["trigger_haptic"],
                                  grips=self.stream_grips)

    def _prepare_output(self):
        if not self.info["haptic_grip"]:
            raise identity.WrongDevice("this Apex 6 reports rotary grips, not hapticGrip")

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    def feed(self, pcm, now=None):
        if not self.active:
            raise RuntimeError("grip session is not active")
        now = self.clock() if now is None else now
        if self.last_feed is not None and now - self.last_feed > self.max_latency:
            self.dropped += len(self.queue)
            self.queue.clear()
            self.resampler.reset()
        self.last_feed = now
        # Bound both DSP work and queued latency when a caller delivers a large
        # stale backlog. Keep the newest whole PCM frames and reset the filter.
        limit = self.capacity * 48 * self.resampler.channels * 2
        if len(pcm) + len(self.resampler.pending) > limit:
            pcm = self.resampler.pending + pcm
            width = self.resampler.channels * 2
            skip = (len(pcm) - limit) // width * width
            self.dropped += skip // (48 * width) + len(self.queue)
            self.queue.clear()
            self.resampler.reset()
            pcm = pcm[skip:]
        self._enqueue(self.resampler.feed(pcm), now)

    def feed_motor(self, frames, now=None):
        """Queue already limited 1 kHz stereo pairs without PCM resampling."""
        if not self.active:
            raise RuntimeError("grip session is not active")
        now = self.clock() if now is None else now
        frames = list(frames)
        for left, right in frames:
            if not (-1 <= left <= 1 and -1 <= right <= 1):
                raise ValueError("expected finite normalized grip samples")
        self._enqueue_motor(frames, now)

    def _enqueue_motor(self, frames, now):
        if self.last_feed is not None and now - self.last_feed > self.max_latency:
            self.dropped += len(self.queue)
            self.queue.clear()
        self.last_feed = now
        self._enqueue(frames, now)

    def _enqueue(self, frames, now):
        for left, right in frames:
            self.queue.append((now, left, right))
        while len(self.queue) > self.capacity:
            self.queue.popleft()
            self.dropped += 1

    def tick(self, now=None):
        if not self.active:
            raise RuntimeError("grip session is not active")
        now = self.clock() if now is None else now
        if now + 1e-9 < self.next_packet:
            return False
        try:
            # Receiver status queries can block for five packet periods.
            self.ctrl.check_connected()
            now = max(now, self.clock())
            # Do not burst old packets after a scheduler stall.
            missed = int(max(0, now - self.next_packet) / self.period)
            self._write_due(now, missed)
            self.sent += 1
            self.next_packet += (missed + 1) * self.period
            return True
        except BaseException as exc:
            self._stop_after_error(exc)
            raise

    def _stop_after_error(self, exc):
        try:
            self.stop()
        except Exception as cleanup:
            if isinstance(cleanup, (OSError, gpa6.ReplyTimeout)):
                if isinstance(exc, gpa6.ReplyTimeout):
                    raise type(exc)(f"{exc}; cleanup failed: {cleanup}") from exc
                if isinstance(exc, OSError):
                    raise exc from cleanup
            raise gpa6.ProtocolError(f"{exc}; cleanup failed: {cleanup}") from exc

    def _take_samples(self, now, missed):
        for _ in range(min(len(self.queue), missed * SAMPLES)):
            self.queue.popleft()
            self.dropped += 1
        while self.queue and now - self.queue[0][0] > self.max_latency:
            self.queue.popleft()
            self.dropped += 1
        left, right = [], []
        for _ in range(min(SAMPLES, len(self.queue))):
            _, l, r = self.queue.popleft()
            left.append(l)
            right.append(r)
        self.underruns += SAMPLES - len(left)
        return left, right

    def _write_due(self, now, missed):
        self._write_samples(*self._take_samples(now, missed))

    def _write_samples(self, left, right, *, trigger=(), selector=0):
        linear = self.info["haptic_grip"]
        frame = gpa6.waveform(trigger, left, right, selector=selector,
                              enabled=(bool(trigger), linear, linear))
        self.ctrl.send(self.protocol.layout.wrap(frame), wait=0)
        return frame

    def stop(self):
        self.active = False
        self.queue.clear()
        self.resampler.reset()
        if self._claim is None:
            return
        try:
            if self.dirty:
                # Check the session's original target before replaying motor settings.
                self.ctrl.check_connected()
                if self.protocol.uid() != self.uid:
                    raise identity.WrongDevice("selected Apex 6 UUID changed before cleanup")
                self.protocol.grip_stream(False, linear_grips=self.info["haptic_grip"])
                # Native restoration runs only after successful stop writes,
                # always rereads RAM and stops replay at the first write error.
                self.protocol.restore_motors(linear_grips=self._restore_grip_modes)
        finally:
            self.dirty = False
            claim, self._claim = self._claim, None
            self.ctrl._grip_session = None
            claim.__exit__(None, None, None)
