# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 profile feedback, matching web Space Station's controls.

Mapping TLVs hold strengths; area-0 motor commands hold trigger modes. The
editor coordinates them under one claim with fresh state, read-back and guarded
rollback. This is separate from the native engine's area-1 streaming lifecycle.
"""
import contextlib
import select
import threading
import time

from .. import gpa6, identity
from ..application.apex_profiles import plan_feedback
from ..codecs.gpa6.blocks import mapping_header
from ..codecs.gpa6.feedback import HapticConfig
from ..codecs.gpa6.motors import SIDES
from . import apex_profiles, gpa6_live
from .gpa6_capture import ReadOnly
from .gpa6_editor import ApexEditor
from .journal import write_profile_steps


def _read(protocol, mapping_version):
    fingerprints = {ram: protocol.ram_info(ram) for ram in (5, 6)}
    if fingerprints[5][0] != fingerprints[6][0]:
        raise gpa6.ProtocolError("profile changed while reading haptic settings")
    blobs = {ram: protocol.read_ram(ram, expected=fingerprints[ram]) for ram in (5, 6)}
    mapping_header(blobs[5], protocol_version=mapping_version)
    if any(protocol.ram_info(ram) != fingerprints[ram] for ram in (5, 6)):
        raise gpa6.ProtocolError("haptic settings changed during read")
    info = protocol.info()
    return HapticConfig(blobs[5], blobs[6], haptic_grip=info["haptic_grip"],
                        trigger_haptic=info["trigger_haptic"], cfg_id=fingerprints[5][0]), info


def read(ctrl, *, expected_uid=None):
    with ctrl.claim(timeout=0):
        protocol = ApexEditor(ctrl, expected_uid)
        uid = protocol.selected_uid
        config, _ = _read(protocol, protocol.formats[1])
        if protocol.uid() != uid or protocol.slot() != config.cfg_id:
            raise gpa6.ProtocolError("device/profile changed during haptic read")
        return config


def edit(ctrl, transform, *, save=False, expected_uid=None, expected_slot=None, publish_recovery=None):
    """Apply a pure HapticConfig edit with verified, reversible ordered writes.

    On failure, restore only when the mapping and motor blocks still match our
    expected state on the same UUID/profile. Concurrent edits are reported,
    never overwritten. Explicit save errors remain outside rollback, like the
    other configuration editors. Applied edits may persist without --save.
    """
    if save or publish_recovery is not None or expected_slot is not None:
        return apex_profiles.edit_feedback(ctrl, transform, expected_uid=expected_uid, expected_slot=expected_slot,
                                           save=save, publish_recovery=publish_recovery)
    with ctrl.claim(timeout=0):
        protocol = ApexEditor(ctrl, expected_uid)
        uid = protocol.selected_uid
        version = protocol.formats[1]
        config, info = _read(protocol, version)
        protocol.expected_slot = config.cfg_id
        expected = {5: bytes(config.mapping.blob), 6: bytes(config.motors.blob)}
        transform(config)
        steps, mapping = plan_feedback(config, expected[5], info, version, save)
        config.mapping.blob[:] = mapping

        def check_identity():
            if protocol.uid() != uid:
                raise identity.WrongDevice("UUID changed during haptic edit")
            state = protocol.config_state()
            if state[0] != config.cfg_id:
                raise gpa6.ProtocolError("profile changed during haptic edit")
            return state

        if steps:
            write_profile_steps(protocol, config.cfg_id, expected, steps,
                check_identity=check_identity, read_ram=protocol.read_ram,
                verify_mapping_crc=protocol.rules.verify_mapping_crc)
        return config


class VibrationTest:
    """Vendor-style test: either trigger above 20% requests ordinary rumble.

    Refresh a 150-ms effect every 50 ms, matching the browser test cadence.
    Use the verified settings snapshot for the entire test. The worker
    watches for disconnects without issuing status queries between holds.
    Closing the output descriptor also removes the effect.
    """

    def __init__(self, ctrl, *, expected_uid=None, stop=None):
        self.ctrl, self.expected_uid = ctrl, expected_uid
        self._requested_stop = stop
        self._stack = None

    def _read_config(self):
        return read(self.ctrl, expected_uid=self.expected_uid)

    def __enter__(self):
        from .. import evdev, evdev_rumble
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(self.ctrl.claim(timeout=0))
            self.config = self._read_config()
            self._enabled = any(self.config.vibration(target)["enabled"] for target in ("grips", *SIDES))
            root = evdev.usb_device_of_hidraw(self.ctrl.path)
            if not root:
                raise gpa6.ProtocolError("cannot resolve selected controller's USB input device")
            path, _ = evdev.find_device(axes=True, usb_root=root, require_gamepad=True)
            if path is None:
                raise gpa6.ProtocolError("selected controller has no gamepad input node")
            self.reader = evdev.Reader(path)
            stack.callback(self.reader.close)
            if not all(code in self.reader.abs for code in (evdev.ABS_Z, evdev.ABS_RZ)):
                raise gpa6.ProtocolError("selected input node has no trigger axes")
            self.output = evdev_rumble.RumbleOutput(path)
            stack.callback(self.output.close)
            # Either path can be recycled on detach. Check all three open
            # descriptors before the output thread can issue any effect.
            if not (evdev.input_belongs_to(self.ctrl.fd, self.ctrl.path, root)
                    and evdev.input_belongs_to(self.reader.fileno(), path, root)
                    and evdev.input_belongs_to(self.output.fd, path, root)):
                raise gpa6.ProtocolError("selected controller changed while opening vibration test")
            self.output.require_gamepad_rumble()
            self._active = False
            self._error = None
            self._reported_error = None
            self._start_output(stack)
            self._stack = stack.pop_all()
            return self
        finally:
            stack.close()

    def _start_output(self, stack):
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._run_output, name="gpa6-vibration-test", daemon=True)
        self._worker.start()
        stack.callback(self._stop_output)

    def tick(self):
        if self._stack is None:
            raise RuntimeError("vibration test is not started")
        error = self._error
        if error is not None:
            self._reported_error = error
            raise error
        return self._active

    def _pressed(self):
        from .. import evdev
        while select.select([self.reader], [], [], 0)[0]:
            if not self.reader.read():
                break
        return any(self.reader.axis(code) > .2 for code in (evdev.ABS_Z, evdev.ABS_RZ))

    def _tick_output(self):
        active = self._pressed() and self._enabled
        if active:
            # The web's dual-rumble request uses max(grip, trigger) on each
            # side, with either enabled trigger setting both request levels.
            self.output.play(65535, 65535, 150)
        elif self._active:
            self.output.stop()
        self._active = active

    def _run_output(self):
        try:
            while not self._stop.is_set() and not (self._requested_stop and self._requested_stop.is_set()):
                start = time.monotonic()
                self.ctrl.check_connected()
                self._tick_output()
                self._stop.wait(max(0, .05 - (time.monotonic() - start)))
        except Exception as exc:
            self._error = exc
        finally:
            try:
                self.output.stop()
            except Exception as exc:
                if self._error is None:
                    self._error = exc
            self._active = False

    def _stop_output(self):
        self._stop.set()
        self._worker.join()

    def __exit__(self, exc_type, exc_value, traceback):
        if self._stack is not None:
            stack, self._stack = self._stack, None
            stack.close()
            # The worker may fail after the last tick, including while
            # stopping output. Inspect its final error only after the join.
            if exc_type is None and self._error is not None and self._error is not self._reported_error:
                raise self._error


class ProfileVibrationTest(VibrationTest):
    """Desktop test bound to the reviewed GPA6 profile on the device worker.

    HID status queries were measured to rearm held rumble on Apex 6 Pro.
    Verify before each hold. Never block release on HID.
    """

    def __init__(self, pad, *, expected_slot, stop):
        super().__init__(pad.ctrl, expected_uid=pad.uid, stop=stop)
        self._pad = pad
        self._target = gpa6_live.Target(pad.uid, expected_slot)

    def _read_config(self):
        config = self._pad.read()
        self._target.check_slot(config.cfg_id)
        return config

    def _start_output(self, stack):
        self._protocol = gpa6.Protocol(ReadOnly(self.ctrl))
        stack.callback(self.output.stop)

    def tick(self):
        # The original fd detects disconnects even if the path is reused.
        # During a hold, do not send status requests to the controller.
        self.ctrl.check_connected()
        if not self._active:
            if not self._enabled or not self._pressed():
                return False
            self._target.verify(self._protocol)
        if not self._requested_stop.is_set():
            # Sample again in case the trigger was released during verification.
            self._tick_output()
        return self._active


def test_vibration(pad, *, expected_slot, stop, seconds=10):
    """Refresh ordinary evdev rumble on the pad bound to this desktop request."""
    if stop.is_set():
        return
    with ProfileVibrationTest(pad, expected_slot=expected_slot, stop=stop) as test:
        gpa6_live.refresh_rumble(test.tick, stop, seconds)
