# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Experimental USB DualSense input and feedback for GPA6 controllers.

The output thread owns its HID handle and session claim, including cleanup.
USB callbacks enqueue bounded PCM and latch HID effects per side. Physical
trigger travel comes from raw operator reports while independent scenes play.
"""
from collections import deque
from contextlib import ExitStack
import errno
import math
import os
import select
import struct
import threading
import time

from . import (ds5, ds5_rotary, ds5_session, ds5_trigger_waveform, dsmode, evdev,
               gpa6, haptics, identity, registry, relay, usbip, waveform)
from .device import DeviceBusy, DeviceNotFound
from .domain.devices import Driver, Operation
from .runtime.relay_workers import RelayWorker, Wakeup
from .ds5_usbip import DualSense, EP_HID_IN, FEATURE_REPORTS

PCM_WIDTH = 8  # four signed 16-bit channels
PCM_RATE = 48000
MAX_LATENCY = 0.040
MAX_BYTES = int(PCM_RATE * MAX_LATENCY) * PCM_WIDTH
NEUTRAL_GRIP = bytes([128]) * waveform.SAMPLES
MODE_ACK_TIMEOUT = 0.016  # two grip frames, below the audio queue limit
MODE_RETRY_DELAY = 0.125  # allow the firmware's 100 ms duplicate window to expire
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


def _apply_motion(state, sample, now, gyro_scale, accel_scale):
    gyro, accel = sample
    def word(value):
        return round(max(-32768, min(32767, value)))

    state.gyro = [word(_CAL[i] + value * _GYRO_UNIT[i] * gyro_scale)
                  for i, value in enumerate(gyro)]
    state.accel = [word(_ACCEL_CENTER[i] + value * (
        _ACCEL_UNIT[i] if accel_scale is None else accel_scale))
        for i, value in enumerate(accel)]
    state.sensor_timestamp = int(now * 3_000_000) & 0xffffffff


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
            ctrl = stack.enter_context(registry.open_pad(self.path))
            info = identity.require_apex6_info(ctrl)
            if gpa6.Protocol(ctrl).uid() != self.uid:
                raise identity.WrongDevice("selected Apex 6 UUID changed while opening input")
            waveform.verify_output(ctrl, info, self.uid, Operation.RELAY)
            self.forward_motion = self.motion and info["imu"]
            if _needs_raw_input(info, self.motion, self.fusion_triggers) and ctrl.fd is not None:
                # One hidraw open per reader. The motor worker can drain its
                # own ACK queue without consuming this handle's raw input.
                self.ctrl = ctrl
                self.motion_on = True
                stack.pop_all()

    def open(self):
        connected, problem = super().open()
        if not connected and self.ctrl is not None:
            self._close_nodes()
        return connected, problem

    def close(self, restore=False):
        # The feedback session owns the GPA6 routing and motor cleanup.
        super().close(restore=False)

    def read_motion(self):
        if not self.motion_on or self.ctrl is None:
            return None
        latest = None
        for _ in range(64):
            try:
                report = os.read(self.ctrl.fd, 65)
            except BlockingIOError:
                break
            except OSError:
                self.broken = True
                return None
            if not report:
                self.broken = True
                return None
            body = self.ctrl.report_layout.unwrap(report)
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
        # No product/name fallback outside this USB root. Receiver input PIDs
        # need not equal the vendor interface PID.
        path, name = evdev.find_device(vendor=relay.FLYDIGI_VID, axes=True,
                                       usb_root=self.usb_root)
        if not path:
            return self._reader_unavailable(
                "selected Apex 6 has no evdev gamepad; use XInput mode")
        try:
            reader = evdev.Reader(path)
        except OSError as exc:
            return self._reader_unavailable(f"cannot open selected Apex 6 input: {exc}")
        required = (evdev.ABS_X, evdev.ABS_Y, evdev.ABS_RX, evdev.ABS_RY,
                    evdev.ABS_Z, evdev.ABS_RZ, evdev.ABS_HAT0X, evdev.ABS_HAT0Y)
        if not all(axis in reader.abs for axis in required):
            reader.close()
            return self._reader_unavailable(
                "selected input lacks Xbox-style axes; use XInput mode")
        return reader, name, None

    def _reader_unavailable(self, problem):
        # Vendor and input nodes can appear separately. Until both are open,
        # retry the pinned UUID in case it moves to another USB port.
        self.path = self.usb_root = None
        return None, None, problem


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
        self.triggers = ds5_trigger_waveform.TriggerWaveforms()
        self.presets = (None, None)
        self.requested = [None, None]
        self.retry_at = [None, None]
        self.next_mode = 0.0
        self.deferred_side = None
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
            try:
                if not self.protocol.motion_in_use():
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

    def _update_presets(self, now):
        if now + 1e-9 < self.next_mode:
            return
        # Only one 0x53 exchange per output tick. Its status reply carries
        # neither the side nor the mode. Keep playing grips between changes.
        pending = {}
        for side in (0, 1):
            params = ds5_trigger_waveform.preset(self.effects.get(side))
            retry = self.retry_at[side]
            if params != self.requested[side] or (retry is not None and now >= retry):
                pending[side] = params
        if not pending:
            self.deferred_side = None
            return

        # A one-shot (01) needs a crossing after arming. A loop (00) can
        # start under an existing hold. Give a skipped side the next turn
        # if still due, always using its latest request.
        left, right = pending.get(0), pending.get(1)
        if self.deferred_side in pending:
            side = self.deferred_side
        elif left and right and left[0] == 0 and right[0] == 1:
            side = 1
        else:
            side = min(pending)
        params = pending[side]
        self.deferred_side = 1 - side if len(pending) == 2 else None

        # A lost ACK does not mean the write failed. Use raw input for
        # the affected side until a clear is confirmed. A new effect or
        # release supersedes any outstanding retry for this side.
        retrying = self.retry_at[side] is not None and params == self.requested[side]
        self.requested[side] = params
        self.retry_at[side] = None
        mode = 4 if params else 0
        if params:
            self.presets = tuple(params if i == side else old for i, old in enumerate(self.presets))
        label = f"0x53 target={side} mode={mode} params={(params or b'').hex()}"
        try:
            self.protocol.mode(side, mode, params or b"", timeout=MODE_ACK_TIMEOUT)
        except gpa6.ProtocolError as exc:
            if not retrying and (isinstance(exc, gpa6.ReplyTimeout) or not params):
                self.retry_at[side] = self.clock() + MODE_RETRY_DELAY
                self.log(f"Apex 6 {label} failed, retrying after 125 ms: {exc}")
            elif not params:
                # A failed clear could leave the motor armed. Let session
                # cleanup restore the profile before reopening this same mode.
                raise gpa6.ReplyTimeout(f"could not clear {label}: {exc}") from exc
            else:
                self.log(f"Apex 6 {label} unconfirmed, waiting for a new effect: {exc}")
        else:
            if retrying:
                self.log(f"Apex 6 acknowledged {label} after retry")
            if not params:
                self.presets = tuple(None if i == side else old for i, old in enumerate(self.presets))
        self.next_mode = self.clock() + waveform.PERIOD

    def _write_due(self, now, missed):
        trigger, selector = (), 0
        if self.info["trigger_haptic"]:
            if self.stream_triggers:
                trigger, selector = self.triggers.render(self.effects, self.travel, now)
            else:
                self._update_presets(now)
                if not self.info["haptic_grip"]:
                    return
        left, right = (), ()
        if self.info["haptic_grip"]:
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
                self.rotary.write(self.rotary_pcm, self.rumble)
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
        # Validate before the privileged attach or worker starts.
        if not math.isfinite(gain) or not 0 <= gain <= 4:
            raise ValueError("Apex 6 audio gain must be finite and between 0 and 4")
        self.rotary_options = dict(gain=gain, crossover=crossover, gate=gate, curve=curve)
        self.mask = None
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
        self.blocks = deque()
        self.queued_bytes = 0
        self.discontinuity = False
        self.rumble = (0, 0)
        self.effects = {}
        self.travel = (0, 0)
        self.travel_lows = [None, None]
        self.connected = self.accepting = False
        self.epoch = 0
        self.session_epoch = -1
        self.ctrl = self.session = None
        self.next_try = 0.0
        self.dropped_bytes = self.invalid_urbs = self.output_reports = 0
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
                lt, rt = session.presets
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

    def _clear_audio(self):
        self.dropped_bytes += self.queued_bytes
        self.blocks.clear()
        self.queued_bytes = 0
        self.discontinuity = True

    def _clear(self):
        self.raw_travel = None
        self.travel_lows = [None, None]
        self.recovery = None
        self._clear_audio()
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

    def on_output(self, data):
        parsed = ds5.parse_output(data)
        with self.lock:
            self.output_reports += 1
            if not self.accepting:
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

    def on_haptics(self, data, packets):
        if not self.audio:
            return
        now = self.clock()
        with self.lock:
            if not self.accepting:
                return
            # These are OUT submissions. Linux initializes status to -EXDEV
            # and actual_length to zero before handing the URB to USB/IP.
            # Only offset and requested length describe the submitted audio.
            end = total = 0
            for offset, length, _actual, _status in packets:
                if (offset < end or length < 0 or length % PCM_WIDTH
                        or offset + length > len(data)):
                    self.invalid_urbs += 1
                    self._clear_audio()
                    return
                end = offset + length
                total += length
            if total == 0:
                return
            # Preserve each URB as one PCM buffer. Linear pads consume every
            # fresh frame; rotary pads measure the newest complete buffer.
            skip = max(0, total - MAX_BYTES)
            if skip:
                self.dropped_bytes += skip
                self.discontinuity = True
            chunks = []
            for offset, length, _actual, _status in packets:
                trim = min(skip, length)
                skip -= trim
                if length > trim:
                    chunks.append(data[offset + trim:offset + length])
            block = b"".join(chunks)
            self.blocks.append((now, block))
            self.queued_bytes += len(block)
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
            if self.mask:
                cleanup.callback(self.mask.restore)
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
                if (self.recovery is None or self.worker.cancelled.is_set()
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
        if self.mask:
            self.mask.check()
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
                if self.mask:
                    self.mask.hide(self.ctrl.fd)
                self.session_epoch = epoch
                with self.lock:
                    self._clear()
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
            if self.fusion_triggers:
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
            if self.mask:
                self.step()
                if self.session is None and not self.worker.cancelled.is_set():
                    raise RuntimeError(f"Could not open feedback for physical masking: {self._problem}")
            while not self.worker.cancelled.is_set():
                self.step()
                self.worker.cancelled.wait(0.002)
        finally:
            self._disconnect()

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


def run(args, log, diagnostics=None):
    """Run the explicitly selected experimental route without legacy writes."""
    fusion_triggers = getattr(args, "fusion_triggers", False)
    feedback = Feedback(None, motion=not args.no_motion, fusion_triggers=fusion_triggers,
                        audio=args.motors, gain=args.gain, crossover=args.crossover,
                        gate=args.gate, curve=args.curve, log=log)
    # Diagnostics run on the main thread through their own bounded queue.
    meter_lock = threading.Lock()
    meter_blocks = deque(maxlen=8)

    def on_haptics(data, packets):
        feedback.on_haptics(data, packets)
        if diagnostics:
            with meter_lock:
                meter_blocks.append((time.monotonic(), data[-MAX_BYTES:]))

    device = DualSense(on_output=feedback.on_output, on_haptics=on_haptics)
    server = usbip.Server(device)
    with Wakeup() as wake:
        feedback.worker.on_exit = server.worker.on_exit = wake.notify
        with dsmode.attached(server, args, log, route=ds5_session.APEX6) as (selector, publish, mask):
            feedback.mask = mask
            _serve(args, log, diagnostics, feedback, device, server,
                   InputLink(selector, motion=not args.no_motion, fusion_triggers=fusion_triggers,
                             log=log, identified=publish),
                   meter_lock, meter_blocks, wake.fd)


def _serve(args, log, diagnostics, feedback, device, server, pad, meter_lock, meter_blocks, wake_fd=None):
    loopback = None
    state = ds5.InputState()

    def on_frame(reader):
        relay.build_state(reader, state)
        feedback.set_travel(state.l2, state.r2)

    try:
        server.worker.check()
        connected, problem = pad.open()
        if not connected:
            raise RuntimeError(problem)
        feedback.uid = pad.uid
        pad.on_control = feedback.on_control
        feedback.set_connected(True, pad.reader.path)
        on_frame(pad.reader)
        server.worker.check()
        feedback.start()
        log(f"experimental Apex 6 input: {pad.name} ({pad.reader.path}); UUID {pad.uid}")
        log(f"grip audio {'enabled' if args.motors else 'disabled (use --motors)'}; "
            "HID rumble and trigger vibration follow the pad's capabilities")
        if not feedback.mask:
            log("games: set " + dsmode.ignore_devices(ds5_session.APEX6))
        if args.verify:
            select.select([wake_fd] if wake_fd is not None else [], [], [], 1.5)
            server.worker.check()
            feedback.worker.check()
            path, _ = device.gamepad_node()
            if path:
                loopback = evdev.Reader(path)
            else:
                log("verify: virtual DualSense evdev node not found")
        reports = frames = verified = motion_frames = 0
        last_motion = None
        logged_iso = False
        next_report = 0.0
        next_status = time.monotonic() + 10
        while True:
            server.worker.check()
            feedback.worker.check()
            if pad.poll():
                if last_motion is not None:
                    state.sensor_timestamp = int(time.monotonic() * 3_000_000) & 0xffffffff
                last_motion = None
                state.gyro, state.accel = [0] * 3, [0] * 3
                feedback.set_connected(pad.connected, pad.reader.path if pad.connected else None)
                if pad.connected:
                    on_frame(pad.reader)
                else:
                    relay.release(state)
            watch = pad.fds() + ([loopback.fileno()] if loopback else [])
            if wake_fd is not None:
                watch.append(wake_fd)
            ready, _, _ = select.select(watch, [], [], 0.004)
            if wake_fd in ready:
                server.worker.check()
                feedback.worker.check()
            if pad.reader and pad.reader.fileno() in ready and pad.read_input(on_frame=on_frame):
                frames += 1
            if loopback and loopback.fileno() in ready and loopback.read():
                verified += 1
            now = time.monotonic()
            if pad.motion_on and pad.ctrl is not None and pad.ctrl.fd in ready:
                sample = pad.read_motion()
                if sample is not None:
                    feedback.on_motion(pad.raw_travel)
                    if pad.forward_motion:
                        _apply_motion(state, sample, now, args.gyro_scale, args.accel_scale)
                        last_motion = now
                        motion_frames += 1
            if last_motion is not None and now - last_motion > MOTION_TIMEOUT:
                state.gyro, state.accel = [0] * 3, [0] * 3
                state.sensor_timestamp = int(now * 3_000_000) & 0xffffffff
                last_motion = None
            if now >= next_report:
                next_report = now + 0.004
                feedback.apply_travel(state, now)
                reports += bool(server.complete_one(EP_HID_IN, state.pack()))
            if diagnostics:
                with meter_lock:
                    blocks = list(meter_blocks)
                    meter_blocks.clear()
                for stamp, data in blocks:
                    if now - stamp <= MAX_LATENCY:
                        diagnostics.feed(data)
            if now >= next_status:
                next_status = now + 10
                log(f"reports={reports} evdev={frames} motion={motion_frames} out={feedback.output_reports} "
                    f"iso_urbs={device.haptic_urbs} pad={int(pad.connected)} drops={pad.drops} "
                    f"loopback={verified} feedback_ticks={feedback.sent} "
                    f"pcm_dropped={feedback.dropped_bytes} trigger_reports={feedback.trigger_reports} "
                    f"rumble_active_reports={feedback.rumble_active_reports} "
                    f"trigger_active_reports={feedback.trigger_active_reports}")
                session = feedback.session
                if session is not None and session.info["trigger_haptic"]:
                    if not session.stream_triggers:
                        log(f"mode4_requested left={bool(session.requested[0])} "
                            f"right={bool(session.requested[1])} raw_travel={feedback.raw_travel is not None and now < feedback.raw_until}")
                    else:
                        left, right = session.active_trigger_frames
                        log(f"nonneutral_trigger_frames left={left} right={right}")
                if diagnostics:
                    log(diagnostics.summary())
                    if device.first_iso is not None and not logged_iso:
                        log(f"first USB audio descriptors (offset,length,actual,status): "
                            f"{device.first_iso['descriptors']}")
                        logged_iso = True
                    if session is not None and session.info["haptic_grip"]:
                        left, right = session.active_grip_frames
                        log(f"nonneutral_grip_frames left={left} right={right}")
    except KeyboardInterrupt:
        log("stopping")
    finally:
        with ExitStack() as cleanup:
            if loopback:
                cleanup.callback(loopback.close)
            cleanup.callback(pad.close, restore=False)
            feedback.close()
    feedback.worker.check()
    server.worker.check()
