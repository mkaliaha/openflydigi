# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Live xHaptics grip and trigger delivery. The Go worker owns DSP and a read-only HID fd."""
from contextlib import contextmanager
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
    REARM_AFTER = 0.050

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
        self.last_write = None
        return self

    def feed(self, pcm, now=None):
        raise ValueError("Fusion requires 1 kHz motor frames via feed_motor")

    def feed_motor(self, frames, now=None):
        if self.stream_triggers:
            raise ValueError("trigger playback requires routed motor packets")
        super().feed_motor(frames, now)

    def _feed_routed(self, frames):
        if not self.active:
            raise RuntimeError("no active Fusion stream")
        self._queue_routed(frames)

    def _enqueue_motor(self, frames, now):
        self._queue_routed((12, 0, left, right) for left, right in frames)

    def _queue_routed(self, frames):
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
            masks, trigger, left, right = columns
            mask = masks[0]
            if any(m != mask for m in masks):
                raise ValueError("inconsistent channel mask in Fusion packet")
            # Native sender fb8af skips the write when all channels are off.
            write = bool(mask)
            if write:
                # fb91d–fbae8: after a gap, restore the session's configured
                # outputs before sending the current packet's channel mask.
                if self.last_write is not None and now >= self.last_write + self.REARM_AFTER:
                    self._enable_stream()
                # LT/RT bits 01, 10, 11 select left, right or both.
                selector = max(0, (mask & 3) - 1)
                frame = gpa6.waveform(trigger, left, right, selector=selector,
                                      enabled=(mask & 3, mask & 4, mask & 8))
                self.ctrl.send(self.protocol.layout.wrap(frame), wait=0)
                self.sent += 1
            else:
                self.idle += 1
            # Keep the 8 ms phase unless the next deadline has already passed.
            finished = max(now, self.clock())
            if write:
                self.last_write = finished
            self.next_packet += self.period
            if restart or self.next_packet <= finished:
                self.next_packet = finished + self.period
            return write
        except BaseException as exc:
            self._stop_after_error(exc)
            raise


_ROUTED = struct.Struct("<4sB24f")


def _decode_routed(data, session):
    frames = []
    for magic, mask, *samples in _ROUTED.iter_unpack(data):
        if magic != b"XH01" or mask & ~15 or not all(-1 <= v <= 1 for v in samples):
            raise ValueError("invalid routed Fusion packet")
        if not session.stream_triggers and mask & 3:
            raise ValueError("renderer enabled unrequested trigger channels")
        if not session.stream_grips and mask & 12:
            raise ValueError("renderer enabled unrequested grip channels")
        frames.extend((mask, *samples[i:i+3]) for i in range(0, len(samples), 3))
    return frames


@contextmanager
def controller_input(ctrl):
    root = evdev.usb_device_of_hidraw(ctrl.path)
    if not root:
        raise identity.WrongDevice("cannot resolve selected controller's USB device")
    path, _ = evdev.find_device(usb_root=root, axes=True, require_gamepad=True)
    if not path:
        raise identity.WrongDevice("selected controller has no gamepad input node")
    with evdev.Reader(path) as axes:
        if not axes.belongs_to(root):
            raise identity.WrongDevice("gamepad input changed before Fusion playback")
        if not all(code in axes.abs and axes.abs[code].maximum > axes.abs[code].minimum
                   for code in (evdev.ABS_Z, evdev.ABS_RZ)):
            raise identity.WrongDevice("selected input node lacks usable LT/RT axes")
        axes.refresh_keys()
        yield axes


_BUTTONS = (evdev.BTN_SOUTH, evdev.BTN_EAST, evdev.BTN_X, evdev.BTN_Y,
            evdev.BTN_TL, evdev.BTN_TR, evdev.BTN_SELECT, evdev.BTN_START,
            evdev.BTN_THUMBL, evdev.BTN_THUMBR)
_STICKS = ((evdev.ABS_X, 7849), (evdev.ABS_Y, 7849),
           (evdev.ABS_RX, 8689), (evdev.ABS_RY, 8689))


def _active(pad, pressure):
    # Engine 5.0.2.12, RVA 1ced8d. Each stick axis is tested independently.
    return (max(pressure) >= 30 or any(pad.pressed(code) for code in _BUTTONS)
            or any(pad.axes.get(code, 0) for code in (evdev.ABS_HAT0X, evdev.ABS_HAT0Y))
            or any(abs(round(pad.axis(code, -32768, 32767))) >= limit for code, limit in _STICKS))


class _Controls:
    """Coalesce input frames while retaining a tap until the worker sees it."""

    def __init__(self, grips):
        self.grips = grips
        self.pending = self.sent = None

    def update(self, pad):
        pair = bytes(max(0, min(255, round(pad.axis(code) * 255))) for code in (evdev.ABS_Z, evdev.ABS_RZ))
        if self.grips:
            # 1 is held, 2 records the edge back to neutral, 0 is idle.
            state = 0
            if _active(pad, pair):
                state = 1
            elif self.pending and self.pending[2]:
                state = 2
            pair += bytes((state,))
        self.pending = pair

    def send(self, fd):
        os.write(fd, self.pending)
        if self.grips and self.pending[2] == 2:
            self.pending = self.pending[:2] + b"\0"
        self.sent = self.pending


def pump(session, worker, axes=None):
    """Read arbitrary pipe fragments and service HID deadlines independently."""
    fd = worker.stdout.fileno()
    partial = b""
    controls = _Controls(session.stream_grips)
    readers = [fd]
    if axes is not None:
        readers.append(axes)
        control_fd = worker.stdin.fileno()
        os.set_blocking(control_fd, False)
        controls.update(axes)
    try:
        while True:
            timeout = max(0, session.next_packet - session.clock()) if session.active else None
            writers = [control_fd] if axes is not None and controls.pending != controls.sent else []
            ready, writable, _ = select.select(readers, writers, [], timeout)
            if axes is not None and axes in ready:
                axes.read(on_frame=controls.update)
            if writable and controls.pending != controls.sent:
                try:
                    controls.send(control_fd)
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
                end = len(data) // _ROUTED.size * _ROUTED.size
                partial = data[end:]
                if end:
                    frames = _decode_routed(data[:end], session)
                    if not session.active:
                        # Do not suppress game rumble on a worker startup error.
                        session.start()
                    session._feed_routed(frames)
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


def play(ctrl, uid, command, reader, *, experimental, trigger_profile, grips, diagnostics=None):
    triggers = trigger_profile is not None
    session = FusionSession(ctrl, experimental=experimental, expected_uid=uid,
                            stream_triggers=triggers, stream_grips=grips)
    if not grips:
        command = [*command, "-no-grips"]
    if triggers:
        command = [*command, "-trigger-profile", trigger_profile]
    command = [*command, "-controls-stdin" if grips else "-pressure-stdin"]
    options = {}
    if diagnostics:
        options = dict(stderr=subprocess.PIPE, env=dict(os.environ, OPENFLYDIGI_XHAPTICS_STATS="1"))
    with controller_input(ctrl) as axes, \
            subprocess.Popen(command, pass_fds=(reader,), stdout=subprocess.PIPE,
                             stdin=subprocess.PIPE, **options) as worker:
        try:
            if diagnostics:
                diagnostics.start(session, worker.stderr)
            result = pump(session, worker, axes)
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
            summary = (f"Fusion packets={session.sent} idle={session.idle} dropped={session.dropped} "
                       f"underruns={session.underruns} resyncs={session.resyncs}")
            print(summary, file=sys.stderr)
            if diagnostics:
                diagnostics.finish(summary)
    if diagnostics:
        # The monitor has consumed the renderer's final stderr and the motors
        # have stopped. Never wait for game shutdown on the packet path.
        result = diagnostics.result = diagnostics.renderer_result(result)
    return result
