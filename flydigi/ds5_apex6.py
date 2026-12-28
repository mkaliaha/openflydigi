# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Experimental USB DualSense input and feedback for GPA6 controllers.

The output thread owns its HID handle and session claim, including cleanup.
USB callbacks enqueue bounded PCM and latch HID effects per side. Physical
trigger travel comes from raw operator reports while independent scenes play.
"""
from __future__ import annotations

from collections import deque
from contextlib import ExitStack
from functools import partial
import errno
import math
import os
import struct
import threading
import time

from . import (ds5, ds5_rotary, ds5_session, ds5_trigger_waveform, evdev,
               gpa6, haptics, identity, registry, relay, waveform)
from .device import DeviceBusy, DeviceNotFound
from .domain.devices import Driver, Operation
from .runtime import controller_relay, gpa6_triggers
from .runtime.relay_protocol import MAX_BYTES, MAX_LATENCY
from .runtime.relay_workers import RelayWorker
from .ds5_usb import FEATURE_REPORTS

NEUTRAL_GRIP = bytes([128]) * waveform.SAMPLES
TRAVEL_TIMEOUT = 0.050
MOTION_TIMEOUT = 0.100
MOTION_SILENCE = 0.5
MOTION_RETRY = 3.0
MOTION_REPLY_TIMEOUT = 0.6
HID_RUMBLE_PEAK = 0.45  # fraction of full-scale linear grip waveform

# Encode physical rates and gravity in the calibration advertised on USB.
# Feature 05 contains the gyro biases, +/- rotation references, reference
# speeds, then +/- one-g readings for each accelerometer axis.
_CAL = struct.unpack_from("<17h", FEATURE_REPORTS[0x05])
_GYRO_UNIT = tuple((_CAL[i] - _CAL[i + 1]) / ((_CAL[9] + _CAL[10]) * 16.384)
                   for i in (3, 5, 7))
_ACCEL_UNIT = tuple((_CAL[i] - _CAL[i + 1]) / (2 * 4096) for i in (11, 13, 15))
_ACCEL_CENTER = tuple((_CAL[i] + _CAL[i + 1]) / 2 for i in (11, 13, 15))


def _needs_raw_input(info, motion, fusion_triggers):
    # The same operator report carries pre-conversion LT/RT and IMU data.
    return (motion and info["imu"]) or (info["trigger_haptic"] and not fusion_triggers)


def _sensor_timestamp(now):
    return int(now * 3_000_000) & 0xffffffff


def _apply_motion(state, sample, now, gyro_scale, accel_scale):
    gyro, accel = sample
    def word(value):
        return round(max(-32768, min(32767, value)))

    state.gyro = [word(_CAL[i] + value * _GYRO_UNIT[i] * gyro_scale)
                  for i, value in enumerate(gyro)]
    state.accel = [word(_ACCEL_CENTER[i] + value * (
        _ACCEL_UNIT[i] if accel_scale is None else accel_scale))
        for i, value in enumerate(accel)]
    state.sensor_timestamp = _sensor_timestamp(now)


class InputLink(relay.PadLink):
    """Use only the gamepad underneath the selected GPA6 USB device."""

    DRIVER = Driver.APEX6

    def __init__(self, selector, *, motion=True, fusion_triggers=False, **kwargs):
        if not selector:
            raise ValueError("experimental Apex 6 relay requires --device")
        super().__init__(want_ctrl=False, want_motion=False, pad=selector, **kwargs)
        self.motion = motion
        self.fusion_triggers = fusion_triggers
        self.forward_motion = False
        self.on_control = None
        self.raw_travel = None

    def _verify_input_peer(self):
        with ExitStack() as stack:
            ctrl = stack.enter_context(self.nodes.controller(motion=True) if self.nodes else registry.open_pad(self.path))
            info = identity.require_apex6_info(ctrl)
            if gpa6.Protocol(ctrl).uid() != self.uid:
                raise identity.WrongDevice("selected Apex 6 UUID changed while opening input")
            waveform.verify_output(ctrl, info, self.uid, Operation.RELAY)
            self.forward_motion = self.motion and info["imu"]
            # Separate the motion queue from the writer's command replies.
            if _needs_raw_input(info, self.motion, self.fusion_triggers) and ctrl.fd is not None:
                self._motion_reader = ctrl
                self.motion_on = True
                stack.pop_all()

    def read_motion(self):
        reader = self._motion_reader
        if not self.motion_on or reader is None:
            return None
        latest = None
        for _ in range(64):
            try:
                report = os.read(reader.fd, 65)
            except BlockingIOError:
                break
            except OSError:
                self.broken = True
                return None
            if not report:
                self.broken = True
                return None
            body = reader.report_layout.unwrap(report)
            sample = gpa6.parse_motion(body)
            if sample is not None:
                # Mapped operator reports contain the same digital values
                # as XInput while mode 4 is armed.
                self.raw_travel = None if body[30] & 8 else tuple(body[15:17])
                latest = sample
            elif self.on_control and body[2:3] in (b"\x04", b"\x10"):
                self.on_control(body)
        return latest

    def _open_reader(self):
        reader, name, problem = super()._open_reader()
        if reader is None:
            return None, None, problem
        required = (evdev.ABS_X, evdev.ABS_Y, evdev.ABS_RX, evdev.ABS_RY,
                    evdev.ABS_Z, evdev.ABS_RZ, evdev.ABS_HAT0X, evdev.ABS_HAT0Y)
        if not all(axis in reader.abs for axis in required):
            reader.close()
            return None, None, "selected input lacks Xbox-style axes; use XInput mode"
        return reader, name, None


class DualSenseSession(waveform.GripSession):
    """Send trigger cues and grip feedback to the actuators reported by the pad."""

    operation = Operation.RELAY

    def __init__(self, ctrl, *, input_path, open_rumble, log, rotary_options,
                 motion=True, fusion_triggers=False, **kwargs):
        super().__init__(ctrl, channels=4, stream_triggers=fusion_triggers, **kwargs)
        self.input_path, self.open_rumble, self.log = input_path, open_rumble, log
        self.rotary = None
        self.rotary_pcm = None
        self.rotary_options = rotary_options
        self.ff_output = None
        self.motion = motion
        self.owns_raw_motion = False
        self.rumble = (0, 0)
        self.effects = {}
        self.travel = (0, 0)
        self.triggers = gpa6_triggers.renderer(fusion_triggers, self.protocol, self.clock)
        self.next_rotary = None
        self.active_grip_frames = [0, 0]
        self.active_trigger_frames = [0, 0]

    def _prepare_output(self):
        if not self.info["haptic_grip"]:
            try:
                self.ff_output = self.open_rumble(self.input_path, self.ctrl.path)
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EPERM, errno.EOPNOTSUPP):
                    raise
                self.log(f"Rotary grip rumble unavailable: {exc}")
            else:
                self.rotary = ds5_rotary.RotaryGrips(self.ff_output, **self.rotary_options)
        if _needs_raw_input(self.info, self.motion, self.stream_triggers):
            self._start_raw_motion()

    def _start_raw_motion(self):
        try:
            # A newly reconnected receiver can answer identity before its
            # first transport status arrives. Retry only the initial read.
            for attempt in range(3):
                try:
                    in_use = self.protocol.motion_in_use()
                    break
                except gpa6.ReplyTimeout:
                    if attempt == 2:
                        raise
            if not in_use:
                if self.protocol.uid() != self.uid:
                    raise identity.WrongDevice("selected Apex 6 UUID changed during motion probe")
                # The receiver can accept a command even if its caller
                # sees a transport failure. Remember to undo the attempt.
                self.owns_raw_motion = True
                self.protocol.set_raw_motion(True)
                if not self.protocol.motion_in_use():
                    self.log("Apex 6 motion has not produced any raw reports")
        except (OSError, gpa6.ProtocolError) as exc:
            self.log(f"Apex 6 motion routing unavailable: {exc}")

    def feed(self, pcm, now=None):
        if not self.active:
            raise RuntimeError("grip session is not active")
        if self.info["haptic_grip"]:
            return super().feed(pcm, now)
        # ERMs take one level update from the newest URB at 60 Hz. Bypass
        # the linear actuator's 1 kHz resampler and stereo sample queue.
        stamp = self.clock() if now is None else now
        if self.last_feed is not None and stamp - self.last_feed > self.max_latency:
            self.reset_audio()
        self.last_feed, self.rotary_pcm = stamp, pcm

    def reset_audio(self):
        self.dropped += len(self.queue)
        self.queue.clear()
        self.resampler.reset()
        self.last_feed = self.rotary_pcm = None
        if self.rotary is not None:
            self.rotary.reset_filter()

    def _close_rumble(self):
        if self.ff_output is not None:
            output, self.ff_output = self.ff_output, None
            self.rotary = None
            output.close()

    def _stop_raw_motion(self):
        # Verify the original session target before each cleanup attempt.
        for attempt in range(2):
            try:
                if self.protocol.uid() != self.uid:
                    self.dirty = False
                    self.log("Apex 6 UUID changed before cleanup")
                    return
            except (OSError, gpa6.ProtocolError) as exc:
                if attempt:
                    self.dirty = False
                    self.log(f"Apex 6 cleanup could not verify the controller UUID: {exc}")
                continue
            try:
                self.protocol.set_raw_motion(False)
                return
            except (OSError, gpa6.ProtocolError) as exc:
                if attempt:
                    self.log(f"Apex 6 raw motion cleanup failed: {exc}")

    def stop(self):
        try:
            if self.owns_raw_motion and self._claim is not None:
                self._stop_raw_motion()
        finally:
            self.owns_raw_motion = False
            try:
                self._close_rumble()
            finally:
                super().stop()

    def _linear_samples(self, left, right, now):
        mixed = []
        for values, level, hz in zip((left, right), self.rumble, (80, 160)):
            amplitude = HID_RUMBLE_PEAK * level / 255
            mixed.append([
                (values[i] if i < len(values) else 0.0)
                + amplitude * math.sin(2 * math.pi * hz * (now + i / waveform.RATE))
                for i in range(waveform.SAMPLES)
            ])
        return mixed

    def _write_due(self, now, missed):
        trigger: tuple[float, ...] = ()
        selector = 0
        if self.info["trigger_haptic"]:
            trigger, selector = self.triggers.render(self.effects, self.travel, now)
            if not self.info["haptic_grip"] and not self.stream_triggers:
                return
        left, right = (), ()
        if self.info["haptic_grip"]:
            # A slow HID write can outlast the remaining PCM budget.
            now = max(now, self.clock())
            left, right = self._take_samples(now, missed)
            left, right = self._linear_samples(left, right, now)
        frame = self._write_samples(left, right, trigger=trigger, selector=selector)
        if trigger:
            for side in (0, 1):
                if selector == side or selector == 2:
                    self.active_trigger_frames[side] += 1
        if self.info["haptic_grip"]:
            # Count completed HID writes containing signal per grip. The USB
            # audio meter alone cannot establish what reached the output path.
            for side in (0, 1):
                if frame[6 + side:29:3] != NEUTRAL_GRIP:
                    self.active_grip_frames[side] += 1

    def tick(self, now=None):
        sent = super().tick(now)
        now = self.clock() if now is None else max(now, self.clock())
        if self.rotary is not None and (self.next_rotary is None or now >= self.next_rotary):
            # Rotary grip updates have their own 60 Hz clock, while trigger
            # streams consume eight 1 kHz samples on both controller models.
            if self.next_rotary is None:
                self.next_rotary = now
            overdue = int((now - self.next_rotary) * haptics.RUMBLE_HZ)
            self.next_rotary += (overdue + 1) / haptics.RUMBLE_HZ
            if self.last_feed is not None and now - self.last_feed > self.max_latency:
                self.reset_audio()
            try:
                self.rotary.write(self.rotary_pcm, self.rumble, now)
                self.rotary_pcm = None
            except OSError as exc:
                if exc.errno != errno.ENOSPC:
                    raise
                self._close_rumble()
                self.log(f"Rotary grip rumble unavailable until reconnect: {exc}")
        return sent


def _open_feedback_pad(selector):
    entry = registry.find(selector, registry.KIND_PAD, skip_busy=True)
    ds5_session.require_relay(entry, Driver.APEX6)
    # The session verifies the open handle's GPA6 model, UUID and actuator
    # flags together under its exclusive claim before configuring any motors.
    return registry.open_pad(entry["path"])


class MotionRecovery:
    """One nonblocking exchange at a time, protected by the feedback inbox lock.

    The output handle drains its replies before each waveform write. Read the
    broadcast copy on InputLink instead, so neither loop waits for a reply.
    """

    def __init__(self, uid):
        self.uid = uid
        self.next_try = None
        self.pending = self.reply = None
        self.deadline = 0.0

    def sample(self, now):
        # Only an established stream arms recovery. Every valid sample,
        # including a stationary one, cancels any outstanding exchange.
        self.next_try = now + MOTION_SILENCE
        self.pending = self.reply = None

    def receive(self, body, now):
        if (self.pending is not None and now < self.deadline and len(body) >= 4
                and body[:3] == bytes((0x5a, 0xa5, self.pending))):
            self.reply = body

    def next_command(self, now):
        if self.pending is not None and now >= self.deadline:
            self.pending = self.reply = None
        if self.pending is None:
            if self.next_try is None or now < self.next_try:
                return None
            self.pending = 0x04
            self.next_try = now + MOTION_RETRY
        else:
            if self.reply is None:
                return None
            command, body = self.pending, self.reply
            self.pending = self.reply = None
            if command == 0x04:
                if gpa6.parse_uid_reply(body) != self.uid:
                    raise identity.WrongDevice("Apex 6 UUID changed during motion recovery")
                self.pending = 0x10
            else:
                # Leave a route taken over by another client alone.
                return None if gpa6.parse_motion_status(body) else 0x11
        self.deadline = now + MOTION_REPLY_TIMEOUT
        return self.pending


class Feedback:
    """Bounded cross-thread inbox plus a single-owner session state machine.

    step()/close() run on the output thread (or a test's fake clock). Callbacks
    can run on any thread and never perform HID I/O or DSP. A disconnected
    input link invalidates all pending feedback. Reopening always rechecks UUID.
    """

    def __init__(self, uid, *, audio=True, motion=True, gain=1.0, crossover=haptics.USB_CROSSOVER_HZ,
                 gate=haptics.GATE, curve=haptics.CURVE, clock=time.monotonic,
                 open_pad=None, open_rumble=None, log=None, fusion_triggers=False):
        # The CLI validates before attachment. Also check direct callers.
        if not math.isfinite(gain) or not 0 <= gain <= 4:
            raise ValueError("Apex 6 audio gain must be finite and between 0 and 4")
        self.rotary_options = dict(gain=gain, crossover=crossover, gate=gate, curve=curve)
        self.fusion_triggers = fusion_triggers
        self.raw_travel = None
        self.raw_until = 0.0
        self.uid, self.audio, self.gain = uid, audio, gain
        self.motion = motion
        self.clock, self.open_pad = clock, open_pad or _open_feedback_pad
        self.open_rumble = open_rumble or ds5_rotary.open_rumble
        self.input_path = None
        self.log = relay.best_effort(log)
        self.lock = threading.Lock()
        self.blocks: deque[tuple[float, bytes]] = deque()
        self.queued_bytes = 0
        self.discontinuity = False
        self.rumble = (0, 0)
        self.effects = {}
        self.travel = (0, 0)
        self.travel_lows = [None, None]
        self.connected = self.accepting = False
        self._session_since = 0.0
        self.epoch = 0
        self.session_epoch = -1
        self.ctrl = self.session = None
        self.next_try = 0.0
        self.dropped_bytes = 0
        self.rumble_active_reports = self.trigger_reports = self.trigger_active_reports = 0
        self.sent = 0
        self.worker = RelayWorker("Apex 6 feedback", self._run)
        self._problem = None
        self.recovery = None

    def on_motion(self, travel=None):
        with self.lock:
            if not self.fusion_triggers and self.accepting:
                self.raw_travel = travel
                self.raw_until = self.clock() + TRAVEL_TIMEOUT
            if self.recovery:
                self.recovery.sample(self.clock())

    def apply_travel(self, state, now):
        # Reapply evdev values even without new events when a scene ends
        # or the operator stream times out. Never latch a stale squeeze.
        with self.lock:
            left, right = self.travel
            session = self.session
            if (self.accepting and session and self.raw_travel is not None
                    and now < self.raw_until):
                lt, rt = session.triggers.presets
                if lt:
                    left = self.raw_travel[0]
                if rt:
                    right = self.raw_travel[1]
        state.l2, state.r2 = left, right
        state.set(ds5.L2, 1, left > 0)
        state.set(ds5.R2, 1, right > 0)

    def on_control(self, body):
        with self.lock:
            if self.recovery:
                self.recovery.receive(body, self.clock())

    def _clear(self):
        self.raw_travel = None
        self.travel_lows = [None, None]
        self.recovery = None
        self.dropped_bytes += self.queued_bytes
        self.blocks.clear()
        self.queued_bytes = 0
        self.discontinuity = True
        self.rumble = (0, 0)
        self.effects.clear()

    def set_connected(self, connected, input_path=None):
        with self.lock:
            if connected != self.connected or input_path != self.input_path:
                self.connected = connected
                self.input_path = input_path
                self.epoch += 1
                self.accepting = False
                self.travel = (0, 0)
                self._clear()

    def set_travel(self, left, right):
        with self.lock:
            if self.connected:
                self.travel = (left, right)
                if self.fusion_triggers and self.accepting:
                    # Preserve a release followed by a pull even when both
                    # arrive before the worker takes its next snapshot.
                    now = self.clock()
                    for side, value in enumerate(self.travel):
                        self.travel_lows[side] = ds5_trigger_waveform.lowest_travel(
                            self.travel_lows[side], (value, now))

    def on_output(self, data, received_at=None):
        parsed = ds5.parse_output(data)
        with self.lock:
            if not self.accepting or (received_at is not None and received_at < self._session_since):
                return
            if parsed["rumble"] is not None:
                self.rumble = parsed["rumble"]
                if any(self.rumble):
                    self.rumble_active_reports += 1
            for effect in parsed["effects"]:
                self.trigger_reports += 1
                if effect.type in ds5_trigger_waveform.SUPPORTED_TYPES:
                    target = 0 if effect.side == "left" else 1
                    self.effects[target] = effect
                    if effect.type not in ds5_trigger_waveform.QUIET_TYPES:
                        self.trigger_active_reports += 1

    def on_audio(self, pcm: bytes, received_at: float) -> None:
        with self.lock:
            if not self.accepting or not self.audio or received_at < self._session_since:
                return
            # A full window may be the tail of a larger transfer trimmed by
            # the proxy. Its predecessor is outside the playback budget.
            if len(pcm) >= MAX_BYTES:
                self.discontinuity = True
            self.blocks.append((received_at, pcm))
            self.queued_bytes += len(pcm)
            while self.queued_bytes > MAX_BYTES:
                stamp, oldest = self.blocks.popleft()
                count = min(len(oldest), self.queued_bytes - MAX_BYTES)
                self.queued_bytes -= count
                self.dropped_bytes += count
                self.discontinuity = True
                if count < len(oldest):
                    self.blocks.appendleft((stamp, oldest[count:]))

    def _disconnect(self):
        with self.lock:
            self.accepting = False
            self._clear()
        session, ctrl = self.session, self.ctrl
        self.session = self.ctrl = None
        with ExitStack() as cleanup:
            if ctrl is not None:
                cleanup.callback(ctrl.close)
            if session is not None:
                session.stop()

    def _current(self, epoch, *, active=False):
        with self.lock:
            return (self.connected and self.epoch == epoch and not self.worker.cancelled.is_set()
                    and (not active or self.accepting))

    def _recover_motion(self):
        try:
            with self.lock:
                if (self.recovery is None or self.session is None or self.worker.cancelled.is_set()
                        or not self.accepting or self.session_epoch != self.epoch):
                    return
                command = self.recovery.next_command(self.clock())
            if command == 0x11:
                self.session.protocol.set_raw_motion(True)
                self.log("Apex 6 requested raw motion again after silence")
            elif command is not None:
                self.session.protocol.write(command)
        except (gpa6.ProtocolError, OSError) as exc:
            # An optional motion exchange must not tear down working grips.
            self.log(f"Apex 6 motion recovery unavailable: {exc}")

    def step(self):
        with self.lock:
            connected, epoch, input_path = self.connected, self.epoch, self.input_path
        try:
            if self.session is not None and (not connected or epoch != self.session_epoch):
                self._disconnect()
            if not connected or self.worker.cancelled.is_set():
                return
            if self.session is None:
                if self.clock() < self.next_try:
                    return
                self.ctrl = self.open_pad("uid:" + self.uid)
                # The input may have gone away or the owner stopped while
                # opening the feedback handle. Do not start a retired session.
                if not self._current(epoch):
                    self._disconnect()
                    return
                session = DualSenseSession(
                    self.ctrl, experimental=True, expected_uid=self.uid,
                    input_path=input_path, open_rumble=self.open_rumble, log=self.log,
                    rotary_options=self.rotary_options, motion=self.motion,
                    fusion_triggers=self.fusion_triggers,
                    gain=self.gain, clock=self.clock, max_latency=MAX_LATENCY)
                session.start()
                self.session = session
                if not self._current(epoch):
                    self._disconnect()
                    return
                self.session_epoch = epoch
                with self.lock:
                    self._clear()
                    # The receiver may still be draining pre-setup packets.
                    self._session_since = self.clock()
                    self.accepting = self.connected and self.epoch == epoch and not self.worker.cancelled.is_set()
                    if self.accepting and session.owns_raw_motion:
                        self.recovery = MotionRecovery(self.uid)
                self._problem = None
                grips = "linear" if self.session.info["haptic_grip"] else "rotary"
                self.log(f"Apex 6 feedback connected ({grips} grips, "
                         f"trigger VCMs {'enabled' if self.session.info['trigger_haptic'] else 'unavailable'})")
                # The next step takes only samples received after setup.
                return
            now = self.clock()
            with self.lock:
                if not self.accepting or self.session_epoch != self.epoch:
                    return
                blocks = list(self.blocks)
                self.blocks.clear()
                self.queued_bytes = 0
                reset, self.discontinuity = self.discontinuity, False
                rumble = self.rumble
                effects = self.effects.copy()
                travel = self.travel
                lows, self.travel_lows = self.travel_lows, [None, None]
            fresh = []
            for stamp, data in blocks:
                if now - stamp > MAX_LATENCY:
                    self.dropped_bytes += len(data)
                    reset = True
                else:
                    fresh.append((stamp, data))
            if reset:
                self.session.reset_audio()
            for stamp, data in fresh:
                self.session.feed(data, now=stamp)
            self.session.rumble = rumble
            self.session.effects = effects
            self.session.travel = travel
            self.session.triggers.observe_releases(lows)
            # Feeding PCM can outlive an input generation. Retain the old
            # session only for cleanup, never for a late output tick.
            if not self._current(epoch, active=True):
                return
            if self.session.tick():
                self.sent += 1
            self._recover_motion()
        except (OSError, DeviceNotFound, DeviceBusy, gpa6.ReplyTimeout) as exc:
            try:
                self._disconnect()
            except (OSError, gpa6.ReplyTimeout) as cleanup:
                self.log(f"Apex 6 disconnected; cleanup unavailable: {cleanup}")
            message = str(exc)
            if message != self._problem:
                self.log(f"Apex 6 feedback unavailable: {message}; waiting for UUID {self.uid}")
                self._problem = message
            self.next_try = self.clock() + 1.0

    def _run(self):
        try:
            while not self.worker.cancelled.is_set():
                self.step()
                self.worker.cancelled.wait(0.002)
        finally:
            self._disconnect()

    def status(self) -> str:
        lines = [f"feedback_ticks={self.sent} pcm_dropped={self.dropped_bytes} "
                 f"trigger_reports={self.trigger_reports} rumble_active_reports={self.rumble_active_reports} "
                 f"trigger_active_reports={self.trigger_active_reports}"]
        session = self.session
        if session is not None:
            if session.info["trigger_haptic"]:
                raw = self.raw_travel is not None and self.clock() < self.raw_until
                lines.append(session.triggers.status(raw, session.active_trigger_frames))
            if session.info["haptic_grip"]:
                left, right = session.active_grip_frames
                lines.append(f"nonneutral_grip_frames left={left} right={right}")
        return "\n       ".join(lines)

    @property
    def failed(self):
        return self.worker.failed

    def start(self):
        self.worker.start()

    def close(self):
        if self.worker.started:
            self.worker.close()
        else:
            # Synchronous users exercise the same state machine with step().
            self._disconnect()


class GPA6Input(controller_relay.PadInput):
    """Preserve every evdev trigger edge and apply fresh raw travel at report time."""

    def __init__(self, pad, args, feedback):
        super().__init__(pad, args, feedback)
        self.last_motion = None
        self.state.sensor_timestamp = _sensor_timestamp(time.monotonic())
        pad.on_control = feedback.on_control
        if pad.connected:
            self._connected()

    def _connected(self):
        reader = self.pad.reader
        self.feedback.set_connected(True, reader.path)
        self._on_frame(reader)

    def _on_frame(self, reader):
        relay.build_state(reader, self.state)
        self.feedback.set_travel(self.state.l2, self.state.r2)

    def _clear_motion(self, now):
        if self.last_motion is not None:
            self.state.sensor_timestamp = _sensor_timestamp(now)
            self.last_motion = None
        self.state.gyro, self.state.accel = [0] * 3, [0] * 3

    def poll(self):
        if not self.pad.poll():
            return
        self._clear_motion(time.monotonic())
        if self.pad.connected:
            self._connected()
        else:
            self.feedback.set_connected(False)
            relay.release(self.state)

    def read(self, ready):
        pad = self.pad
        if pad.reader and pad.reader.fileno() in ready and pad.read_input(on_frame=self._on_frame):
            self.frames += 1
        if pad.motion_fd in ready:
            started, sample = self.read_motion()
            if sample is not None:
                self.feedback.on_motion(pad.raw_travel)
                if pad.forward_motion:
                    _apply_motion(self.state, sample, started, self.args.gyro_scale, self.args.accel_scale)
                    self.last_motion = started
                    self.motion_frames += 1

    def pack(self, now):
        if self.last_motion is not None and now - self.last_motion > MOTION_TIMEOUT:
            self._clear_motion(now)
        self.feedback.apply_travel(self.state, now)
        return self.state.pack()


def run(args, log, diagnostics, client, publish):
    """Run the explicitly selected experimental route without legacy writes."""
    feedback = Feedback(client.selector[4:], motion=not args.no_motion,
                        fusion_triggers=getattr(args, "fusion_triggers", False),
                        audio=args.motors, gain=args.gain, crossover=args.crossover,
                        gate=args.gate, curve=args.curve, log=log)
    pad = InputLink(client.selector, motion=feedback.motion, fusion_triggers=feedback.fusion_triggers,
                    log=log, identified=publish, nodes=client.nodes)
    if client.nodes is not None:
        feedback.open_pad = lambda _: client.nodes.controller()
        feedback.open_rumble = partial(ds5_rotary.open_rumble, nodes=client.nodes)
    with controller_relay.receive(client, pad, feedback, log):
        source = GPA6Input(pad, args, feedback)
        controller_relay.serve(source, client, diagnostics, log, publish)
