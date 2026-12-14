# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""The input and physical ownership shared by both legacy DualSense transports."""
from contextlib import contextmanager
import time

from .. import ds5, dsmode, motion, relay
from .legacy_feedback import LegacyFeedback, PERIOD


@contextmanager
def connected_input(args, selector, publish, mask, log):
    """Own the handle even across a partial open or virtual-device failure."""
    pad = relay.PadLink(want_ctrl=not args.dump, want_motion=not args.no_motion,
                        log=log, pad=selector, identified=publish, mask=mask)
    try:
        connected, problem = pad.open()
        if not connected:
            raise RuntimeError(problem)
        log(f"input: {pad.name} ({pad.reader.path})")
        if pad.ctrl is not None:
            log(f"controller: {pad.ctrl.path}")
        elif problem:
            log(problem)
        if pad.ctrl is not None and not args.no_motion:
            log(f"motion stream: {'enabled' if pad.motion_on else 'FAILED to enable'}")
        if not mask:
            log(f"games: set {dsmode.IGNORE_DEVICES}")
        yield LegacyInput(pad, args)
    finally:
        pad.close()


@contextmanager
def running_feedback(pad, inbox, wake, log, *, audio=None, period=PERIOD, idle_timeout=0.1):
    """Join output before the input owner releases its controller."""
    feedback = LegacyFeedback(pad, inbox, log=log, audio=audio, period=period, idle_timeout=idle_timeout)
    feedback.worker.on_exit = wake.notify
    try:
        feedback.worker.start()
        yield feedback
    finally:
        feedback.worker.close()
        feedback.worker.check()


class LegacyInput:
    """Fold evdev, motion and battery events into a single virtual pad."""

    def __init__(self, pad, args):
        self.pad = pad
        self.args = args
        self.state = ds5.InputState()
        self.frames = self.motion_frames = 0
        self.motion_seconds = 0.0
        self._next_info = 0.0
        self._last_info = None
        relay.build_state(pad.reader, self.state)

    def poll(self, inbox):
        if not self.pad.poll():
            return False
        if self.pad.connected:
            relay.build_state(self.pad.reader, self.state)
            inbox.changed.set()  # wake the writer to replay the latest triggers
        else:
            relay.release(self.state)
            inbox.disconnect()
        return True

    def read(self, ready, *, emit=None, battery_log=None):
        """UHID reports changes immediately. USB/IP polls the state every 4 ms."""
        pad = self.pad
        if pad.motion_on and pad.ctrl is not None and pad.ctrl.fd in ready:
            started = time.monotonic()
            report = pad.read_motion()
            self.motion_seconds += time.monotonic() - started
            if report and report[0] == "motion":
                _, gyro, accel = report
                self.state.gyro = [v * self.args.gyro_scale for v in gyro]
                self.state.accel = [v * self.args.accel_scale for v in accel]
                self.state.sensor_timestamp += 188
                self.motion_frames += 1
                if emit:
                    emit(self.state.pack())
            elif report and report[0] == "info":
                self._battery(report[1], battery_log)
        if pad.motion_on and time.monotonic() >= self._next_info:
            self._next_info = time.monotonic() + 30.0
            pad.request_info()
        if pad.reader is not None and pad.reader.fileno() in ready and pad.read_input():
            relay.build_state(pad.reader, self.state)
            self.frames += 1
            if emit:
                emit(self.state.pack())

    def _battery(self, info, log):
        level = info["battery_level"]
        if info["charging"]:
            self.state.battery_status = ds5.BATTERY_CHARGING
            self.state.battery_charge = 10
        else:
            self.state.battery_charge = min(10, level * 2)
            self.state.battery_status = (
                ds5.BATTERY_FULL if level >= motion.MAX_LEVEL else ds5.BATTERY_DISCHARGING)
        if log and info != self._last_info:
            self._last_info = info
            log(f"battery {level}/5{' (charging)' if info['charging'] else ''}, {info['connect_type']}")
