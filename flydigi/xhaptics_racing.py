# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Horizon Data Out waveform delivery for Apex 6 controllers."""
import os
import select
import subprocess
import sys
import time

from . import gpa6, identity
from .waveform import GripSession


RECORD_SIZE = 25
STOP = bytes(RECORD_SIZE)
QUIET = bytes([1]) + bytes(RECORD_SIZE - 1)
REALTIME = bytes([2]) + bytes(RECORD_SIZE - 1)
NATIVE_WATER = bytes([3]) + bytes(RECORD_SIZE - 1)
WAITING = bytes([4]) + bytes(RECORD_SIZE - 1)


class RacingSession(GripSession):
    """The renderer owns the 8 ms clock. Follow its selector on every report."""

    driving = False
    mode = REALTIME

    def _prepare_output(self):
        if not self.info["trigger_haptic"]:
            raise identity.WrongDevice("selected Apex 6 lacks haptic triggers")

    def _enable_stream(self):
        linear = self.info["haptic_grip"]
        if self.mode == NATIVE_WATER:
            self.protocol.mode(2, 0, wait_for_ack=False)
            if linear:
                self.protocol.mode(0x12, 0, wait_for_ack=False)
            # Water sets both grip gains even on rotary pads. Replay their
            # individual RAM values on exit if we attempted this write.
            self._restore_grip_modes = True
            self.protocol.mode(0x12, 1, b"\x40", wait_for_ack=False)
        else:
            self.protocol.mode(2, 3, b"\x06\x40", wait_for_ack=False)
            if linear:
                self.protocol.mode(0x12, 2, b"\x40\x00", wait_for_ack=False)

    def stop(self):
        self.driving = False
        super().stop()

    def deliver(self, record):
        if record == STOP:
            self.stop()
            return
        if record in (QUIET, WAITING):
            self.driving = record == QUIET
            return
        if record in (REALTIME, NATIVE_WATER):
            self.driving = True
            self.mode = record
            if self.active:
                self.ctrl.check_connected()
                self._enable_stream()
            else:
                self.start()
            return
        if (len(record) != RECORD_SIZE or record[0] not in (0x80, 0x84, 0x85, 0x86, 0x98, 0x9c, 0x9d, 0x9e)
                or not record[0] & 4 and record[1::3] != b"\x80" * 8):
            raise ValueError("invalid racing waveform")
        if not self.active:
            self.mode = REALTIME
            self.start()
        self.ctrl.check_connected()
        frame = gpa6.frame(0x57, record)
        self.ctrl.send(self.protocol.layout.wrap(frame), wait=0)
        self.sent += 1
        self.driving = True


def play(ctrl, uid, command, *, experimental, grips, diagnostics=None, synchronize=False):
    session = RacingSession(ctrl, experimental=experimental, expected_uid=uid,
                            stream_triggers=True, stream_grips=grips)
    if not grips:
        command = [*command, "-rotary-grips"]
    if synchronize:
        command = [*command, "-motor-ack"]
    with subprocess.Popen(command, stdin=subprocess.PIPE if synchronize else None,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE if diagnostics else None) as worker:
        try:
            if diagnostics:
                diagnostics.start(session, worker.stderr)
            fd = worker.stdout.fileno()
            next_check = time.monotonic() + 1
            while True:
                if not select.select([fd], [], [], 1)[0]:
                    raise OSError("racing renderer stalled")
                # A tick can contain both a setup marker and a waveform.
                data = os.read(fd, RECORD_SIZE * 1024)
                if not data:
                    break
                if len(data) % RECORD_SIZE:
                    raise ValueError("truncated racing waveform")
                was_driving = session.driving
                for start in range(0, len(data), RECORD_SIZE):
                    record = data[start:start + RECORD_SIZE]
                    if (synchronize or start + RECORD_SIZE == len(data)
                            or record in (STOP, REALTIME, NATIVE_WATER)):
                        session.deliver(record)
                    elif record not in (QUIET, WAITING):
                        session.dropped += 1
                if synchronize:
                    # Clock the Go mixer from completed controller writes. A
                    # slow write delays the next decision in Flydigi's loop.
                    try:
                        worker.stdin.write(b"\x01" * (len(data) // RECORD_SIZE))
                        worker.stdin.flush()
                    except BrokenPipeError:
                        break  # The worker may finish its duration during a HID write.
                if was_driving != session.driving:
                    print("Playing Horizon Data Out" if session.driving else "Waiting for Horizon Data Out",
                          file=sys.stderr, flush=True)
                now = time.monotonic()
                if now >= next_check:
                    ctrl.check_connected()  # Also release a disconnected pad while waiting in a menu.
                    next_check = now + 1
            result = worker.wait(timeout=2)
            if diagnostics:
                diagnostics.result = result
            return result
        except subprocess.TimeoutExpired as exc:
            raise OSError("racing renderer did not exit") from exc
        finally:
            try:
                session.stop()
            finally:
                if worker.stdin:
                    try:
                        worker.stdin.close()
                    except BrokenPipeError:
                        pass
                if worker.poll() is None:
                    worker.terminate()
                    try:
                        worker.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        worker.kill()
                        worker.wait()
                summary = f"Horizon packets={session.sent} dropped={session.dropped}"
                print(summary, file=sys.stderr)
                if diagnostics:
                    diagnostics.finish(summary)
