# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 profile feedback, matching web Space Station's controls.

Mapping TLVs hold strengths; area-0 motor commands hold trigger modes. The
editor coordinates them under one claim with fresh state, read-back and guarded
rollback. This is separate from the native engine's area-1 streaming lifecycle.
"""
import contextlib
import select

from .. import gpa6, identity
from ..application.apex_profiles import plan_feedback
from ..codecs.gpa6.blocks import mapping_header
from ..codecs.gpa6.feedback import HapticConfig
from ..codecs.gpa6.motors import SIDES
from . import apex_profiles, gpa6_live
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


class ProfileVibrationTest:
    """One finite evdev rumble effect for the desktop and both GPA6 tools.

    Status queries rearm held rumble on Apex 6 Pro. Verify the slot and UID
    before each hold, then poll only the selected descriptor for disconnects.
    """

    def __init__(self, pad, *, expected_slot, stop):
        self._pad = pad
        self.ctrl = pad.ctrl
        self._target = gpa6_live.Target(pad.uid, expected_slot)
        self._stop = stop

    def __enter__(self):
        from .. import evdev, evdev_rumble
        with contextlib.ExitStack() as stack:
            stack.enter_context(self.ctrl.claim(timeout=0))
            config = self._pad.read()
            self._target.check_slot(config.active_slot())
            self._protocol = self._pad.reader
            self._enabled = any(config.vibration(target)["enabled"] for target in ("grips", *SIDES))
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
            # descriptors before issuing any effect.
            if not (evdev.input_belongs_to(self.ctrl.fd, self.ctrl.path, root)
                    and evdev.input_belongs_to(self.reader.fileno(), path, root)
                    and evdev.input_belongs_to(self.output.fd, path, root)):
                raise gpa6.ProtocolError("selected controller changed while opening vibration test")
            self.output.require_gamepad_rumble()
            self._active = False
            self._stack = stack.pop_all()
            return self

    def _pressed(self):
        from .. import evdev
        while select.select([self.reader], [], [], 0)[0]:
            if not self.reader.read():
                break
        return any(self.reader.axis(code) > .2 for code in (evdev.ABS_Z, evdev.ABS_RZ))

    def tick(self):
        self.ctrl.check_connected()
        active = self._enabled and self._pressed()
        if active and not self._active:
            self._target.verify(self._protocol)
            # The trigger may have been released while waiting for the reply.
            active = self._pressed()
        if self._stop.is_set():
            return False
        if active:
            # The web's dual-rumble request uses max(grip, trigger) on each
            # side, with either enabled trigger setting both request levels.
            self.output.play(65535, 65535, 150)
        elif self._active:
            self.output.stop()
        self._active = active
        return active

    def __exit__(self, exc_type, exc_value, traceback):
        with self._stack:
            try:
                self.output.stop()
            except OSError:
                # A disconnect can fail both the tick and the final stop.
                if exc_type is None:
                    raise


def test_vibration(pad, *, expected_slot, stop, seconds=10):
    """Refresh ordinary evdev rumble on the selected pad and slot."""
    if stop.is_set():
        return
    with ProfileVibrationTest(pad, expected_slot=expected_slot, stop=stop) as test:
        gpa6_live.refresh_rumble(test.tick, stop, seconds)
