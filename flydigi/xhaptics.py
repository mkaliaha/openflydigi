# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Live xHaptics grip delivery. The Go worker owns DSP and a read-only HID fd."""
import os
import select
import struct
import subprocess
import sys
import time

from .waveform import GripSession, SAMPLES


class FusionSession(GripSession):
    """Apply the 5.0.2.12 output queue rules only to live Fusion playback."""

    PRIME = 24

    def __init__(self, ctrl, *, experimental=False, expected_uid=None, clock=time.monotonic):
        super().__init__(ctrl, experimental=experimental, expected_uid=expected_uid, clock=clock)
        self.capacity = 200
        self.resyncs = 0

    def start(self):
        super().start()
        self.primed = self.starved = False
        return self

    def feed(self, pcm, now=None):
        raise ValueError("Fusion requires 1 kHz motor frames via feed_motor")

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
            restart = self.starved or self.sent == 0
            self.starved = False
            if depth > 80:
                drop = (depth - 32) // SAMPLES * SAMPLES
                for _ in range(drop):
                    self.queue.popleft()
                self.dropped += drop
                self.resyncs += 1
            left, right = zip(*(self.queue.popleft() for _ in range(SAMPLES)))
            self._write_samples(left, right)
            self.sent += 1
            # Keep the 8 ms phase unless the next deadline has already passed.
            finished = max(now, self.clock())
            self.next_packet += self.period
            if restart or self.next_packet <= finished:
                self.next_packet = finished + self.period
            return True
        except BaseException as exc:
            self._stop_after_error(exc)
            raise


_PAIR = struct.Struct("<ff")


def pump(session, worker):
    """Read arbitrary pipe fragments and service HID deadlines independently."""
    fd = worker.stdout.fileno()
    partial = b""
    try:
        while True:
            timeout = max(0, session.next_packet - session.clock()) if session.active else None
            if select.select([fd], [], [], timeout)[0]:
                data = os.read(fd, 8192)
                if not data:
                    if partial:
                        raise ValueError("incomplete stereo motor sample at renderer exit")
                    result = worker.wait(timeout=2)
                    if result:
                        return result
                    break
                data = partial + data
                end = len(data) // _PAIR.size * _PAIR.size
                partial = data[end:]
                if end:
                    frames = _PAIR.iter_unpack(data[:end])
                    if not session.active:
                        # Do not suppress game rumble on a worker startup error.
                        session.start()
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


def play(ctrl, uid, command, reader, *, experimental):
    session = FusionSession(ctrl, experimental=experimental, expected_uid=uid)
    with subprocess.Popen(command, pass_fds=(reader,), stdout=subprocess.PIPE) as worker:
        try:
            return pump(session, worker)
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
            print(f"Fusion packets={session.sent} dropped={session.dropped} "
                  f"underruns={session.underruns} resyncs={session.resyncs}", file=sys.stderr)
