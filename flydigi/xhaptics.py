# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Live xHaptics grip and trigger delivery. The Go worker owns DSP and a read-only HID fd."""
from contextlib import contextmanager, nullcontext
import os
import select
import struct
import subprocess
import sys
import time

from . import evdev, gpa6, identity
from .waveform import GripSession, SAMPLES


class FusionSession(GripSession):
    """Apply the 5.0.2.12 output queue rules only to live Fusion playback."""

    PRIME = 24

    def __init__(self, ctrl, *, experimental=False, expected_uid=None, clock=time.monotonic,
                 stream_triggers=False, stream_grips=True):
        super().__init__(ctrl, experimental=experimental, expected_uid=expected_uid, clock=clock,
                         stream_triggers=stream_triggers, stream_grips=stream_grips)
        self.capacity = 200
        self.resyncs = self.idle = 0

    def _prepare_output(self):
        if not self.stream_grips and not self.stream_triggers:
            raise ValueError("no Fusion outputs selected")
        if self.stream_grips:
            super()._prepare_output()
        if self.stream_triggers and not self.info["trigger_haptic"]:
            raise identity.WrongDevice("selected Apex 6 lacks haptic triggers")

    def start(self):
        super().start()
        self.primed = self.starved = False
        return self

    def feed(self, pcm, now=None):
        raise ValueError("Fusion requires 1 kHz motor frames via feed_motor")

    def feed_motor(self, frames, now=None):
        if self.stream_triggers:
            raise ValueError("trigger playback requires routed motor packets")
        super().feed_motor(frames, now)

    def _feed_routed(self, frames):
        if not self.stream_triggers or not self.active:
            raise RuntimeError("no active trigger stream")
        self._enqueue_motor(frames, self.clock())

    def _enqueue_motor(self, frames, now):
        # Native producer f4610 caps the synchronized motor queues at 200.
        self.queue.extend(frames)
        while len(self.queue) > self.capacity:
            self.queue.popleft()
            self.dropped += 1

    def tick(self, now=None):
        if not self.active:
            raise RuntimeError("grip session is not active")
        now = self.clock() if now is None else now
        if now < self.next_packet:
            return False
        try:
            self.ctrl.check_connected()
            # fb068: prime once at 24 ticks. A short queue retains its tail
            # and retries after 1 ms without sending a padded packet.
            depth = len(self.queue)
            self.primed = self.primed or depth >= self.PRIME
            if not self.primed or depth < SAMPLES:
                if self.primed and not self.starved:
                    self.underruns += 1
                    self.starved = True
                self.next_packet = now + 0.001
                return False
            restart = self.starved or self.sent + self.idle == 0
            self.starved = False
            if depth > 80:
                drop = (depth - 32) // SAMPLES * SAMPLES
                for _ in range(drop):
                    self.queue.popleft()
                self.dropped += drop
                self.resyncs += 1
            columns = zip(*(self.queue.popleft() for _ in range(SAMPLES)))
            write = True
            if self.stream_triggers:
                masks, trigger, left, right = columns
                mask = masks[0]
                if any(m != mask for m in masks):
                    raise ValueError("inconsistent channel mask in Fusion packet")
                # Native sender fb8af skips the write when all channels are off.
                write = bool(mask)
                if write:
                    # LT/RT bits 01, 10, 11 select left, right or both.
                    selector = max(0, (mask & 3) - 1)
                    frame = gpa6.waveform(trigger, left, right, selector=selector,
                                          enabled=(mask & 3, mask & 4, mask & 8))
                    self.ctrl.send(self.protocol.layout.wrap(frame), wait=0)
            else:
                self._write_samples(*columns)
            if write:
                self.sent += 1
            else:
                self.idle += 1
            # Keep the 8 ms phase unless the next deadline has already passed.
            finished = max(now, self.clock())
            self.next_packet += self.period
            if restart or self.next_packet <= finished:
                self.next_packet = finished + self.period
            return write
        except BaseException as exc:
            self._stop_after_error(exc)
            raise


_PAIR = struct.Struct("<ff")
_ROUTED = struct.Struct("<4sB24f")


def _decode_routed(data, grips):
    frames = []
    for magic, mask, *samples in _ROUTED.iter_unpack(data):
        if magic != b"XH01" or mask & ~15 or not all(-1 <= v <= 1 for v in samples):
            raise ValueError("invalid routed Fusion packet")
        if not grips and mask & 12:
            raise ValueError("renderer enabled unrequested grip channels")
        frames.extend((mask, *samples[i:i+3]) for i in range(0, len(samples), 3))
    return frames


@contextmanager
def trigger_input(ctrl):
    root = evdev.usb_device_of_hidraw(ctrl.path)
    if not root:
        raise identity.WrongDevice("cannot resolve selected controller's USB device")
    path, _ = evdev.find_device(usb_root=root, axes=True, require_gamepad=True)
    if not path:
        raise identity.WrongDevice("selected controller has no gamepad input node")
    with evdev.Reader(path) as axes:
        if not axes.belongs_to(root):
            raise identity.WrongDevice("gamepad input changed before trigger playback")
        if not all(code in axes.abs and axes.abs[code].maximum > axes.abs[code].minimum
                   for code in (evdev.ABS_Z, evdev.ABS_RZ)):
            raise identity.WrongDevice("selected input node lacks usable LT/RT axes")
        yield axes


def _pressure(axes):
    return bytes(max(0, min(255, round(axes.axis(code) * 255))) for code in (evdev.ABS_Z, evdev.ABS_RZ))


def pump(session, worker, axes=None):
    """Read arbitrary pipe fragments and service HID deadlines independently."""
    fd = worker.stdout.fileno()
    partial = b""
    record = _ROUTED if session.stream_triggers else _PAIR
    readers = [fd]
    if axes is not None:
        readers.append(axes)
        pressure_fd = worker.stdin.fileno()
        os.set_blocking(pressure_fd, False)
        pending = _pressure(axes)
        sent = None
    try:
        while True:
            timeout = max(0, session.next_packet - session.clock()) if session.active else None
            writers = [pressure_fd] if axes is not None and pending != sent else []
            ready, writable, _ = select.select(readers, writers, [], timeout)
            if axes is not None and axes in ready and axes.read():
                pending = _pressure(axes)
            if writable and pending != sent:
                try:
                    os.write(pressure_fd, pending)
                    sent = pending
                except BrokenPipeError:
                    # The worker may have finished its timed render.
                    readers.remove(axes)
                    axes = None
            if fd in ready:
                data = os.read(fd, 8192)
                if not data:
                    if partial:
                        raise ValueError("incomplete motor record at renderer exit")
                    result = worker.wait(timeout=2)
                    if result:
                        return result
                    break
                data = partial + data
                end = len(data) // record.size * record.size
                partial = data[end:]
                if end:
                    frames = (_decode_routed(data[:end], session.stream_grips) if session.stream_triggers
                              else _PAIR.iter_unpack(data[:end]))
                    if not session.active:
                        # Do not suppress game rumble on a worker startup error.
                        session.start()
                    if session.stream_triggers:
                        session._feed_routed(frames)
                    else:
                        session.feed_motor(frames)
            if session.active:
                session.tick()
        # A finite render can end between packet boundaries. Finish complete
        # packets only, at their original cadence.
        while session.active and len(session.queue) >= (SAMPLES if session.primed else session.PRIME):
            time.sleep(max(0, session.next_packet - session.clock()))
            session.tick()
        return 0
    finally:
        session.stop()


def play(ctrl, uid, command, reader, *, experimental, trigger_profile, grips):
    triggers = trigger_profile is not None
    session = FusionSession(ctrl, experimental=experimental, expected_uid=uid,
                            stream_triggers=triggers, stream_grips=grips)
    if not grips:
        command = [*command, "-no-grips"]
    if triggers:
        command = [*command, "-trigger-profile", trigger_profile, "-pressure-stdin"]
    with (trigger_input(ctrl) if triggers else nullcontext()) as axes, \
            subprocess.Popen(command, pass_fds=(reader,), stdout=subprocess.PIPE,
                             stdin=subprocess.PIPE if triggers else None) as worker:
        try:
            return pump(session, worker, axes)
        except subprocess.TimeoutExpired as exc:
            raise OSError("renderer did not exit after closing stdout") from exc
        finally:
            if worker.poll() is None:
                worker.terminate()
                try:
                    worker.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
            print(f"Fusion packets={session.sent} idle={session.idle} dropped={session.dropped} "
                  f"underruns={session.underruns} resyncs={session.resyncs}", file=sys.stderr)
