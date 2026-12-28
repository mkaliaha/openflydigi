#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex 6 USB feedback integration without hardware, root or vendor files."""
from collections import deque
from contextlib import nullcontext
from pathlib import Path
import errno
import math
import socket
import struct
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import ds5, ds5_apex6 as bridge, evdev, gpa6, haptics, identity, waveform
from flydigi.ds5_usbip import DualSense, EP_HID_OUT, EP_ISO_OUT
from flydigi.mock.apex6 import FakeApex6
from flydigi.runtime import controller_relay, usbip_relay
from flydigi.runtime.relay_client import FeedbackPort
from flydigi.runtime.relay_proxy import pcm_payload


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def pcm(left=12000, right=-6000, frames=384):
    return struct.pack("<hhhh", 30000, -30000, left, right) * frames


def discovered(pad, path=None):
    return bridge.registry.probe_pad(pad, {"path": path or pad.path, "kind": "pad"}, deep=True)


def rumble(left, right, flags=3):
    report = bytearray(48)
    report[0:5] = bytes((ds5.DS_OUTPUT_REPORT_USB, flags, 0, right, left))
    return bytes(report)


VIBRATION = bytes.fromhex("26 ff 03 ff ff ff 3f 00 00 17 00")
AIM = bytes.fromhex("21 ff 03 49 92 24 09 00 00 00 00")
WEAPON = bytes.fromhex("25 0c 00 02 00 00 00 00 00 00 00")
OFF = bytes([0x05]) + bytes(10)
NEUTRAL = bytes([128] * 8)
# Unnumbered receiver report from a Pro on firmware 9.0.6.8.
CAPTURED_MOTION = bytes.fromhex(
    "5aa5ef020009000200f9ff0000000000000100f5ff0700bbffd0ff17120000a2")


def operator_report(gyro, accel):
    report = bytearray(CAPTURED_MOTION)
    struct.pack_into("<6h", report, 17, *gyro, *accel)
    report[31] = sum(report[2:31]) & 255
    return bytes(report)


def trigger_report(*, left=None, right=None, motors=None):
    report = bytearray(rumble(*motors) if motors is not None else rumble(0, 0, flags=0))
    for effect, flag, offset in ((left, ds5.FLAG0_LEFT_TRIGGER, 22),
                                 (right, ds5.FLAG0_RIGHT_TRIGGER, 11)):
        if effect is not None:
            report[1] |= flag
            report[offset:offset + 11] = effect
    return bytes(report)


def samples(pad, side):
    return pad.frames[-1][6 + side:29:3]


def trigger_samples(pad):
    return pad.frames[-1][5:29:3]


def usb_device(sink, clock):
    def on_haptics(data, packets):
        block = pcm_payload(data, packets)
        if block:
            sink.on_audio(block, clock())

    return DualSense(on_output=lambda data: sink.on_output(data, clock()), on_haptics=on_haptics)


class FeedbackFixture(unittest.TestCase):
    fusion = True

    def setUp(self):
        self.clock = Clock()
        self.pad = FakeApex6()
        self.original = self.pad.runtime.copy()
        self.opener = Mock(return_value=self.pad)
        self.feedback = bridge.Feedback(self.pad.uid, clock=self.clock, open_pad=self.opener,
                                        fusion_triggers=self.fusion)
        self.feedback.set_connected(True)
        self.feedback.step()
        self.port = FeedbackPort()
        self.port.bind(self.feedback)
        self.device = usb_device(self.port, self.clock)

    def tearDown(self):
        self.port.bind(None)
        self.pad.present = True
        self.feedback.close()

    def audio(self, data, packets=None):
        self.device.isochronous(EP_ISO_OUT, data, packets or [(0, len(data), 0, 0)])


class FeedbackTimingTests(FeedbackFixture):
    def test_replacement_client_starts_independent_without_old_grip_audio(self):
        pad = self.pad
        self.feedback.set_travel(255, 0)
        self.device.transfer_out(EP_HID_OUT, trigger_report(left=VIBRATION))
        self.audio(pcm(frames=1920))
        self.feedback.step()
        self.assertNotEqual(trigger_samples(pad), NEUTRAL)
        self.assertTrue(self.feedback.session.queue)
        self.feedback.close()
        self.assertIsNone(pad._grip_session)

        replacement = bridge.Feedback(pad.uid, open_pad=self.opener, clock=self.clock, audio=False)
        self.addCleanup(replacement.close)
        self.port.bind(replacement)
        replacement.set_connected(True)
        replacement.step()
        replacement.step()
        self.assertEqual(pad.trigger_runtime, {0: (0, b""), 1: (0, b"")})
        self.assertEqual(pad.frames[-1][5:29], bytes([128] * 24))
        self.clock.now += waveform.PERIOD
        self.audio(pcm())
        self.assertFalse(replacement.blocks)
        self.device.transfer_out(EP_HID_OUT, trigger_report(right=VIBRATION, motors=(100, 0)))
        replacement.step()
        self.assertEqual(pad.trigger_runtime[1][0], 4)
        self.assertEqual(trigger_samples(pad), NEUTRAL)
        self.assertNotEqual(samples(pad, 0), NEUTRAL)
        self.assertEqual(samples(pad, 1), NEUTRAL)

    def test_delayed_packets_cannot_cross_session_setup(self):
        f, pad = self.feedback, self.pad
        f.set_connected(False)
        f.step()
        self.clock.now += .020
        f.set_connected(True)
        f.step()
        old = self.clock.now - .010
        f.on_audio(pcm(), old)
        f.on_output(trigger_report(left=VIBRATION, motors=(255, 0)), old)
        self.assertFalse(f.blocks or f.effects or any(f.rumble))
        f.on_audio(pcm(), self.clock.now)
        f.step()
        self.assertNotEqual(samples(pad, 0), NEUTRAL)


class IndependentFeedbackTests(FeedbackFixture):
    fusion = False

    def test_expire_grip_samples_during_slow_trigger_write(self):
        f, pad = self.feedback, self.pad
        self.audio(pcm(frames=1920))
        for i in range(4):
            self.clock.now = i * waveform.PERIOD
            f.step()
        self.assertNotEqual(samples(pad, 0), NEUTRAL)
        self.assertEqual(len(f.session.queue), waveform.SAMPLES)
        self.clock.now = 4 * waveform.PERIOD
        f.on_output(trigger_report(left=VIBRATION))
        send = pad.send

        def delayed(report, **kwargs):
            if report[3] == 0x53:
                self.clock.now += .016
            return send(report, **kwargs)

        with patch.object(pad, "send", side_effect=delayed):
            f.step()
        self.assertGreater(self.clock.now, f.session.max_latency)
        self.assertEqual(samples(pad, 0), NEUTRAL)
        self.assertEqual(samples(pad, 1), NEUTRAL)
        self.assertEqual(f.session.dropped, waveform.SAMPLES)

    def test_changing_left_cannot_starve_right_arm_or_clear(self):
        f, pad = self.feedback, self.pad
        pad.history.clear()
        pad.faults[0x53] = deque([None, "drop"])
        # Alternate two different LT presets every tick. RT stays armed
        # through a lost ACK, then needs a clear under the same load.
        right = []
        for tick in range(22):
            self.clock.now = tick * waveform.PERIOD
            f.on_output(trigger_report(left=AIM if tick % 2 else VIBRATION,
                                       right=VIBRATION if tick < 20 else OFF))
            self.audio(pcm())
            f.step()
            commands = [p for c, p in pad.history if c == 0x53]
            self.assertLessEqual(len(commands), 1)
            right.extend((tick, p) for p in commands if p[1] == 1)
            pad.history.clear()
        arm = bytes.fromhex("01 01 04 00 c0 17 20")
        # RT is due on ticks 0 and 20, and wins the next tick each time.
        self.assertEqual(right, [(1, arm), (21, bytes((1, 1, 0)))])
        self.assertEqual(f.session.active_grip_frames, [22, 22])

    def test_independent_deathloop_with_raw_travel_and_stereo(self):
        f, pad = self.feedback, self.pad
        f.set_travel(255, 0)
        f.on_motion((71, 18))
        left = bytes.fromhex("21 ff 03 00 00 00 00 00 00 00 00")
        weapon = bytes.fromhex("25 0c 00 00 00 00 00 00 00 00 00")
        recoil = bytes.fromhex("26 ff 03 24 49 92 24 00 00 17 00")
        f.on_output(trigger_report(left=left, right=weapon))
        self.audio(pcm())
        pad.history.clear()
        for tick in range(2):
            self.clock.now = tick * waveform.PERIOD
            f.step()
            self.assertEqual(sum(cmd == 0x53 for cmd, _ in pad.history), tick + 1)
        self.assertEqual(pad.trigger_runtime, {0: (4, bytes.fromhex("00 20 55 20")),
                                               1: (4, bytes.fromhex("01 0c 01 4d"))})
        self.assertEqual(pad.frames[-1][4], 0x98)
        self.assertEqual(f.session.active_grip_frames, [1, 1])
        state = ds5.InputState()
        f.apply_travel(state, self.clock.now)
        self.assertEqual(state.pack()[5:7], bytes((71, 18)))
        self.assertEqual(state.buttons1 & (ds5.L2 | ds5.R2), ds5.L2 | ds5.R2)
        pad.history.clear()
        for effect in (weapon, recoil, recoil, OFF):
            self.clock.now += waveform.PERIOD
            f.on_output(trigger_report(right=effect))
            f.step()
        self.assertEqual([p for c, p in pad.history if c == 0x53],
                         [bytes.fromhex("01 01 04 00 78 17 20"), bytes((1, 1, 0))])
        f.apply_travel(state, self.clock.now)
        self.assertEqual(state.pack()[5:7], bytes((71, 0)))
        self.assertFalse(state.buttons1 & ds5.R2)
        self.clock.now += bridge.TRAVEL_TIMEOUT
        f.step()
        f.apply_travel(state, self.clock.now)
        self.assertEqual(state.l2, 255)
        self.assertEqual(pad.frames[-1][4], 0x98)
        self.assertEqual(pad.trigger_runtime[0][0], 4)
        f.on_motion((70, 5))
        self.clock.now += waveform.PERIOD
        f.step()
        f.apply_travel(state, self.clock.now)
        self.assertEqual(state.l2, 70)
        self.assertFalse(any(c == 0x53 and p[2] == 3 for c, p in pad.history))

    def test_lost_replies_keep_grips_playing_and_restore_travel_on_clear(self):
        f, pad = self.feedback, self.pad
        self.assertNotIn((0x53, bytes.fromhex("01 02 03 00 40")), pad.history)
        pad.history.clear()
        pad.faults[0x53] = deque(["drop"] * 3)
        f.on_output(trigger_report(left=VIBRATION, right=VIBRATION))
        state = ds5.InputState()
        f.set_travel(255, 0)
        for tick in range(22):
            self.clock.now = tick * waveform.PERIOD
            f.on_motion((85, 0))
            if tick == 3:
                f.on_output(trigger_report(left=OFF))
            self.audio(pcm())
            f.step()
            f.apply_travel(state, self.clock.now)
            self.assertEqual(state.l2, 85 if tick < 3 else 255)
            self.assertEqual(f.session.active_grip_frames, [tick + 1, tick + 1])
        self.assertEqual([p[:3] for cmd, p in pad.history if cmd == 0x53],
                         [bytes((1, 0, 4)), bytes((1, 1, 4)), bytes((1, 0, 0))])

    def test_mode4_arm_and_clear_never_wait_or_retry_without_raw_input(self):
        f, pad = self.feedback, self.pad
        pad.faults[0x53] = deque(["drop", "drop"])
        with patch.object(pad, "send", wraps=pad.send) as send:
            for tick in range(40):
                self.clock.now = tick * waveform.PERIOD
                f.on_output(trigger_report(right=VIBRATION if tick < 20 else OFF))
                f.step()
                self.assertEqual(pad.trigger_runtime[1][0], 4 if tick < 20 else 0)
        writes = [(call.args[0][5:8], call.kwargs["wait"]) for call in send.call_args_list
                  if call.args[0][3] == 0x53]
        self.assertEqual(writes, [(bytes((1, 1, 4)), 0), (bytes((1, 1, 0)), 0)])

    def test_trigger_write_failure_still_stops_the_session(self):
        f, pad = self.feedback, self.pad
        f.on_output(trigger_report(right=VIBRATION))
        f.step()
        self.assertEqual(pad.trigger_runtime[1][0], 4)
        pad.faults[0x53] = deque(["write_error"])
        self.clock.now += waveform.PERIOD
        f.on_output(trigger_report(right=OFF))
        f.step()
        self.assertIsNone(f.session)
        self.assertIsNone(pad._grip_session)
        self.assertEqual(pad.trigger_runtime, {0: (0, b""), 1: (0, b"")})


class FeedbackTests(FeedbackFixture):
    def test_left_updates_do_not_change_right_weapon_velocity(self):
        f = self.feedback
        # Reversed endpoints scale the kick by speed across position 64.
        weapon = bytes.fromhex("02 90 40 00 00 00 00 00 00 00 00")
        f.on_output(trigger_report(right=weapon))

        def sample(ms, left, right, step=True):
            self.clock.now = ms / 1000
            f.set_travel(left, right)
            if step:
                f.step()
            return trigger_samples(self.pad)

        sample(0, 0, 63)
        reference = sample(8, 0, 64)
        self.assertNotEqual(reference, NEUTRAL)
        sample(16, 0, 63)
        sample(23, 100, 63)
        self.assertEqual(sample(24, 100, 64), reference)

        # A true dip between packets sets a new velocity reference.
        # Keep its first timestamp across both input and worker snapshots.
        sample(26, 100, 63)
        reference = sample(32, 100, 64)
        sample(34, 100, 63, step=False)
        sample(36, 150, 63)
        sample(39, 200, 63)
        self.assertEqual(sample(40, 200, 64), reference)

    def test_weapon_uses_release_between_ticks_without_repeating_a_hold(self):
        f, pad = self.feedback, self.pad
        report = trigger_report(right=WEAPON)
        f.on_output(report)
        f.step()
        f.set_travel(0, 230)
        self.clock.now = .008
        f.step()
        kick = trigger_samples(pad)
        self.assertNotEqual(kick, NEUTRAL)
        for low, expected in ((52, NEUTRAL), (51, kick), (60, NEUTRAL), (0, kick)):
            # A release and a pull can arrive together or on different
            # worker iterations before the next 8 ms packet.
            for _ in range(6):
                self.clock.now += waveform.PERIOD
                f.step()
            self.assertEqual(trigger_samples(pad), NEUTRAL)
            self.clock.now += .002
            f.set_travel(0, low)
            if not low:
                f.step()
            self.clock.now += .002
            f.set_travel(0, 230)
            f.on_output(report)
            self.clock.now += .004
            f.step()
            self.assertEqual(trigger_samples(pad), expected, low)

    def test_held_weapon_off_and_reapply_do_not_generate_a_kick(self):
        f, pad = self.feedback, self.pad
        report = trigger_report(left=AIM, right=WEAPON)
        f.on_output(report)
        f.step()
        f.set_travel(0, 230)
        self.clock.now = .008
        f.step()
        self.assertNotEqual(trigger_samples(pad), NEUTRAL)
        for _ in range(6):
            self.clock.now += waveform.PERIOD
            f.step()
        for tick, offset in ((.064, .001), (.072, .0001)):
            self.clock.now = tick - offset
            f.on_output(trigger_report(left=OFF, right=OFF))
            if offset < .000296:
                self.clock.now = tick
                f.step()
                self.assertEqual(trigger_samples(pad), NEUTRAL)
            self.clock.now = tick - offset + .000296
            f.on_output(report)
            self.clock.now = tick + waveform.PERIOD if offset < .000296 else tick
            f.step()
            self.assertEqual(trigger_samples(pad), NEUTRAL)

        # If Off was rendered, a genuine release after the new weapon
        # command still counts before the next packet.
        self.clock.now = .088
        f.on_output(trigger_report(left=OFF, right=OFF))
        f.step()
        f.on_output(report)
        self.clock.now = .090
        f.set_travel(0, 0)
        f.step()
        self.clock.now = .092
        f.set_travel(0, 230)
        self.clock.now = .096
        f.step()
        self.assertNotEqual(trigger_samples(pad), NEUTRAL)

    def test_usb_audio_preserves_all_fresh_buffers_and_stereo(self):
        data = pcm()
        for offset in range(0, len(data), 48 * 8):
            self.audio(data[offset:offset + 48 * 8])
        expected = waveform.StereoResampler(channels=4).feed(data)
        self.feedback.step()
        self.assertEqual(samples(self.pad, 0), bytes(gpa6.quantize(l) for l, _ in expected))
        self.assertEqual(samples(self.pad, 1), bytes(gpa6.quantize(r) for _, r in expected))
        self.assertEqual(self.pad.frames[-1][5:29:3], bytes([128] * 8))
        self.assertEqual(self.feedback.session.active_grip_frames, [1, 1])
        self.assertEqual(self.pad.frames[-1][4], 0x98)
        self.assertEqual(self.feedback.dropped_bytes, 0)

    def test_linux_pending_iso_packets_preserve_stereo_across_padding(self):
        first = pcm(left=12000, right=0, frames=192)
        second = pcm(left=0, right=-9000, frames=192)
        self.audio(first + b"padding!" + second,
                   [(0, len(first), 0, -errno.EXDEV), (1544, len(second), 0, -errno.EXDEV)])
        expected = waveform.StereoResampler(channels=4).feed(first + second)
        self.feedback.step()
        self.assertEqual(samples(self.pad, 0), bytes(gpa6.quantize(l) for l, _ in expected))
        self.assertEqual(samples(self.pad, 1), bytes(gpa6.quantize(r) for _, r in expected))

    def test_hid_rumble_without_audio_and_explicit_stop(self):
        self.device.transfer_out(EP_HID_OUT, rumble(255, 0))
        self.feedback.step()
        self.assertTrue(any(x != 128 for x in samples(self.pad, 0)))
        self.assertEqual(samples(self.pad, 1), bytes([128] * 8))
        self.clock.now += .008
        self.device.transfer_out(EP_HID_OUT, rumble(0, 0))
        self.feedback.step()
        self.assertEqual(samples(self.pad, 0), bytes([128] * 8))
        self.assertEqual(self.feedback.rumble_active_reports, 1)
        self.assertEqual(self.feedback.session.active_grip_frames, [1, 0])

    def test_audio_and_hid_rumble_are_independent_and_additive(self):
        self.device.transfer_out(EP_HID_OUT, rumble(0, 255))
        data = pcm(left=0, right=20000)
        self.audio(data)
        expected = waveform.StereoResampler(channels=4).feed(data)
        self.feedback.step()
        self.assertEqual(samples(self.pad, 0), bytes([128] * 8))
        self.assertEqual(samples(self.pad, 1), bytes(
            gpa6.quantize(r + .45 * math.sin(2 * math.pi * 160 * i / 1000))
            for i, (_, r) in enumerate(expected)))
        self.clock.now += .008
        self.feedback.step()  # audio underrun does not cancel HID rumble
        self.assertTrue(any(x != 128 for x in samples(self.pad, 1)))

    def test_setup_enables_trigger_stream_once_and_releases_gate_each_side(self):
        self.assertIn((0x53, bytes.fromhex("01 02 03 00 40")), self.pad.history)
        self.device.transfer_out(EP_HID_OUT, trigger_report(left=VIBRATION, right=VIBRATION))
        for tick, (travel, control) in enumerate((
            ((0, 0), 0x98), ((255, 0), 0x9c), ((0, 255), 0x9d),
            ((0, 0), 0x98), ((255, 255), 0x9e), ((255, 255), 0x9e),
        )):
            with self.subTest(travel=travel, tick=tick):
                self.clock.now = tick * waveform.PERIOD
                self.feedback.set_travel(*travel)
                self.feedback.step()
                self.assertEqual(self.pad.frames[-1][4], control)
                self.assertEqual(trigger_samples(self.pad) == NEUTRAL, control == 0x98)
        mode_writes = [payload for cmd, payload in self.pad.history if cmd == 0x53]
        self.assertEqual(mode_writes.count(bytes.fromhex("01 02 03 00 40")), 1)
        self.assertFalse(any(payload[2] == 4 for payload in mode_writes))

    def test_duplicate_effects_preserve_phase_and_pads_advance_independently(self):
        other_pad = FakeApex6(uid="ff" * 16)
        other = bridge.Feedback(other_pad.uid, clock=self.clock, open_pad=lambda _: other_pad, fusion_triggers=True)
        self.addCleanup(other.close)
        other.set_connected(True)
        other.set_travel(255, 0)  # initial hold predates output setup
        other.step()
        self.feedback.set_travel(255, 0)
        report = trigger_report(left=VIBRATION)
        self.feedback.on_output(report)
        other.on_output(report)
        frames = []
        for tick in range(12):
            self.clock.now = tick * waveform.PERIOD
            self.device.transfer_out(EP_HID_OUT, report)
            self.feedback.step()
            other.step()  # the reference pad only ever received the first report
            self.assertEqual(self.pad.frames[-1][4], 0x9c)
            self.assertEqual(self.pad.frames[-1], other_pad.frames[-1])
            frames.append(trigger_samples(self.pad))
        self.assertGreater(len(set(frames)), 2)
        other.set_travel(0, 0)
        self.clock.now += waveform.PERIOD
        self.feedback.step()
        other.step()
        self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)
        self.assertEqual(trigger_samples(other_pad), NEUTRAL)

    def test_off_unknown_and_unflagged_effects_remain_independent(self):
        self.feedback.set_travel(255, 255)
        report = trigger_report(left=VIBRATION, right=VIBRATION)
        self.device.transfer_out(EP_HID_OUT, report)
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][4], 0x9e)
        # Fill the unflagged right field with an off effect, as a game may
        # reuse a whole output buffer while updating just the left trigger.
        report = bytearray(trigger_report(left=OFF, right=OFF))
        report[1] &= ~ds5.FLAG0_RIGHT_TRIGGER
        self.device.transfer_out(EP_HID_OUT, bytes(report))
        self.clock.now += waveform.PERIOD
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][4], 0x9d)
        self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)
        self.device.transfer_out(EP_HID_OUT, trigger_report(right=bytes([0xff]) + bytes(10)))
        self.clock.now += waveform.PERIOD
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][4], 0x9d)
        self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)
        self.device.transfer_out(EP_HID_OUT, trigger_report(right=OFF))
        self.clock.now += waveform.PERIOD
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][4], 0x98)
        self.assertEqual(trigger_samples(self.pad), NEUTRAL)

    def test_vibration_mask_uses_the_current_trigger_zone(self):
        # Only the last of the ten travel zones is enabled, at strength 8.
        end_zone = bytes.fromhex("26 00 02 00 00 00 38 00 00 17 00")
        self.device.transfer_out(EP_HID_OUT, trigger_report(right=end_zone))
        for tick, (position, active) in enumerate(((191, False), (250, True), (100, False), (0, False))):
            self.clock.now = tick * waveform.PERIOD
            self.feedback.set_travel(0, position)
            self.feedback.step()
            self.assertEqual(self.pad.frames[-1][4], 0x9d if active else 0x98)
            self.assertEqual(trigger_samples(self.pad) != NEUTRAL, active)

    def test_weapon_break_rearms_on_release_even_with_repeated_usb_reports(self):
        # Weapon starts at zone 2 and breaks at zone 3 with strength 8.
        weapon = bytes.fromhex("25 0c 00 07 00 00 00 00 00 00 00")
        report = trigger_report(right=weapon)
        for tick, (position, active) in enumerate((
                (0, False), (60, False), (255, True), (0, False),
                (255, True), (255, True), (255, True), (255, True), (255, True),
                (255, False), (255, False))):
            self.clock.now = tick * waveform.PERIOD
            self.device.transfer_out(EP_HID_OUT, report)
            self.feedback.set_travel(0, position)
            self.feedback.step()
            self.assertEqual(self.pad.frames[-1][4], 0x9d if active else 0x98)
            self.assertEqual(trigger_samples(self.pad) != NEUTRAL, active)

    def test_deathloop_usb_effects_during_a_pull_and_release(self):
        # Captured on the virtual DualSense while firing the LIMP-10.
        left = bytes.fromhex("21 ff 03 00 00 00 00 00 00 00 00")
        weapon = bytes.fromhex("25 0c 00 00 00 00 00 00 00 00 00")
        recoil = bytes.fromhex("26 ff 03 24 49 92 24 00 00 17 00")

        def step(position, effect):
            self.device.transfer_out(EP_HID_OUT, trigger_report(left=left, right=effect))
            self.feedback.set_travel(180, position)
            self.clock.now += waveform.PERIOD
            self.feedback.step()
            return self.pad.frames[-1]

        self.assertEqual(step(0, weapon)[4], 0x9c)
        step(130, weapon)
        # Both effects contribute to the shared waveform.
        frames = [step(150, recoil) for _ in range(6)]
        self.assertTrue(all(f[4] == 0x9e for f in frames))
        self.assertGreater(max(abs(v - 128) for f in frames for v in f[5:29:3]), 92)
        # Keep the game's recoil command armed across release.
        self.assertEqual(step(0, recoil)[4], 0x9c)
        self.feedback.set_travel(0, 0)
        self.clock.now += waveform.PERIOD
        self.feedback.step()
        self.assertEqual(trigger_samples(self.pad), NEUTRAL)

    def test_simple_and_zoned_reports_drive_equivalent_full_strength_effects(self):
        resistance = bytes.fromhex("21 ff 03 ff ff ff 3f 00 00 00 00")
        weapon = bytes.fromhex("25 0c 00 07 00 00 00 00 00 00 00")
        for index, (simple, zoned) in enumerate((
                (bytes((0x01, 0, 255)) + bytes(8), resistance),
                (bytes((0x06, 23, 255, 0)) + bytes(7), VIBRATION),
                (bytes((0x02, 52, 77, 255)) + bytes(7), weapon))):
            with self.subTest(kind=simple[0]):
                self.clock.now = 2 * index * waveform.PERIOD
                self.feedback.set_travel(0, 0)
                self.device.transfer_out(EP_HID_OUT, trigger_report(left=simple, right=zoned))
                self.feedback.step()
                self.assertEqual(trigger_samples(self.pad), NEUTRAL)
                self.clock.now += waveform.PERIOD
                self.feedback.set_travel(255, 255)
                self.feedback.step()
                self.assertEqual(self.pad.frames[-1][4], 0x9e)
                self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)

    def test_simultaneous_different_strengths_share_the_trigger_column(self):
        # The same 23 Hz signal with every zone at strength 1 instead of 8.
        weak = bytes.fromhex("26 ff 03 00 00 00 00 00 00 17 00")
        self.feedback.set_travel(255, 255)
        for tick, (left, right) in enumerate(((weak, VIBRATION), (VIBRATION, weak))):
            self.clock.now = tick * waveform.PERIOD
            self.device.transfer_out(EP_HID_OUT, trigger_report(left=left, right=right))
            self.feedback.step()
            self.assertEqual(self.pad.frames[-1][4], 0x9e)
            self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)

    def test_stream_write_failure_restores_profile_and_drops_effects_before_retry(self):
        self.pad.maps[0][1:12] = bytes([1]) + bytes(range(10))
        self.pad.maps[0][12:16] = bytes((2, 0, 64, 6))
        profile = bytes(self.pad.maps[0])
        self.feedback.set_travel(255, 0)
        self.feedback.on_output(trigger_report(left=VIBRATION))
        self.pad.faults[0x57] = deque(["write_error"])
        self.feedback.step()
        self.assertFalse(self.feedback.accepting)
        self.assertIsNone(self.pad._grip_session)
        self.assertEqual(self.pad.trigger_runtime, {0: (1, bytes(range(10))), 1: (2, bytes((0, 64, 6)))})
        self.assertEqual(self.pad.runtime, self.original)
        self.assertEqual(bytes(self.pad.maps[0]), profile)
        self.clock.now += 1
        self.feedback.step()
        self.feedback.step()
        self.assertTrue(self.feedback.accepting)
        self.assertEqual(trigger_samples(self.pad), NEUTRAL)

    def test_linear_grips_mix_rumble_and_pcm_while_trigger_output_is_active(self):
        self.feedback.set_travel(255, 0)
        self.device.transfer_out(EP_HID_OUT, trigger_report(left=VIBRATION, motors=(64, 0)))
        data = pcm(left=3500, right=-2000)
        self.audio(data)
        expected_pcm = waveform.StereoResampler(channels=4).feed(data)
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][4], 0x9c)
        self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)
        self.assertEqual(samples(self.pad, 1), bytes(gpa6.quantize(r) for _, r in expected_pcm))
        self.assertEqual(samples(self.pad, 0), bytes(gpa6.quantize(
            l + .45 * 64 / 255 * math.sin(2 * math.pi * 80 * i / waveform.RATE))
            for i, (l, _) in enumerate(expected_pcm)))

    def test_grip_only_pad_ignores_trigger_output(self):
        pad = FakeApex6(features=0x80)
        feedback = bridge.Feedback(pad.uid, clock=self.clock, open_pad=lambda _: pad)
        self.addCleanup(feedback.close)
        feedback.set_connected(True)
        feedback.step()
        feedback.set_travel(255, 255)
        feedback.on_output(trigger_report(left=VIBRATION, right=VIBRATION, motors=(255, 0)))
        feedback.step()
        self.assertNotIn((0x53, bytes.fromhex("01 02 03 00 40")), pad.history)
        self.assertEqual(pad.frames[-1][4], 0x98)
        self.assertEqual(trigger_samples(pad), NEUTRAL)
        self.assertNotEqual(samples(pad, 0), NEUTRAL)

    def test_oversized_and_stale_pcm_are_bounded(self):
        data = pcm(frames=46080) + pcm(left=3000, frames=1920)
        self.audio(data)
        self.assertEqual(self.feedback.queued_bytes, bridge.MAX_BYTES)
        self.assertEqual(self.feedback.blocks[0][1], data[-bridge.MAX_BYTES:])
        self.clock.now = .2
        self.feedback.step()
        self.assertEqual(self.feedback.queued_bytes, 0)
        self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))
        self.assertEqual(self.pad.frame_count, 1)

    def test_trimmed_usb_block_cannot_replay_old_filter_history(self):
        self.audio(pcm(left=24000, right=0, frames=384))
        self.feedback.step()
        self.clock.now += waveform.PERIOD
        self.audio(pcm(left=0, right=0, frames=48_000))
        self.feedback.step()
        self.assertEqual(samples(self.pad, 0), NEUTRAL)

    def test_overflow_resets_filter_and_discards_older_session_samples(self):
        self.audio(pcm(frames=1920))
        self.feedback.step()
        self.assertTrue(self.feedback.session.queue)
        for _ in range(41):
            self.audio(pcm(left=0, right=0, frames=48))
        self.clock.now += .008
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))
        self.assertLessEqual(len(self.feedback.session.queue), 40)

    def test_invalid_audio_does_not_cancel_rumble(self):
        self.feedback.on_output(rumble(255, 0))
        for packets in ([(0, 100000, 0, 0)], [(-8, 8, 0, 0)],
                        [(0, 7, 0, 0)], [(0, 16, 0, 0), (8, 8, 0, 0)]):
            self.audio(pcm(), packets)
        self.assertEqual(self.port.haptic_urbs, 0)
        self.assertEqual(self.feedback.queued_bytes, 0)
        self.feedback.step()
        self.assertTrue(any(x != 128 for x in samples(self.pad, 0)))

    def test_callbacks_do_not_write_or_wait_for_hid_owner(self):
        before = list(self.pad.history)
        finished = threading.Event()

        def callbacks():
            self.feedback.set_travel(255, 0)
            self.audio(pcm())
            self.port.on_output(trigger_report(left=VIBRATION, motors=(255, 0)), self.clock())
            finished.set()

        thread = threading.Thread(target=callbacks)
        thread.start()
        thread.join(1)
        self.assertTrue(finished.is_set())
        self.assertEqual(self.feedback.queued_bytes, len(pcm()))
        self.assertEqual(self.port.reports, 1)
        self.assertEqual(list(self.pad.history), before)

    def test_disconnect_clears_audio_rumble_trigger_effects_and_travel(self):
        self.feedback.set_travel(255, 255)
        self.audio(pcm())
        self.feedback.on_output(trigger_report(left=VIBRATION, motors=(255, 255)))
        self.feedback.step()
        self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)
        self.feedback.set_connected(False)
        self.feedback.step()
        self.assertEqual(self.pad.runtime, self.original)
        self.assertFalse(self.feedback.accepting)
        self.audio(pcm())
        self.feedback.on_output(trigger_report(right=VIBRATION, motors=(255, 255)))
        self.feedback.set_connected(True)
        self.feedback.step()
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))
        self.feedback.on_output(trigger_report(left=VIBRATION, right=VIBRATION))
        self.clock.now += waveform.PERIOD
        self.feedback.step()
        self.assertEqual(trigger_samples(self.pad), NEUTRAL)
        self.feedback.set_travel(0, 255)
        self.clock.now += waveform.PERIOD
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][4], 0x9d)
        self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)
        self.assertEqual(self.opener.call_count, 2)
        self.opener.assert_called_with("uid:" + self.pad.uid)

    def test_profile_change_restores_new_profile_and_drops_queued_effects(self):
        self.feedback.set_travel(255, 0)
        self.feedback.on_output(trigger_report(left=VIBRATION))
        self.pad.maps[1][23:27] = bytes((0, 0, 1, 22))
        self.pad.change_profile(1)
        self.pad.faults[0x57] = deque(["write_error"])
        self.feedback.step()
        self.assertIsNone(self.feedback.session)
        self.assertEqual(self.pad.runtime, {16: (0, b""), 17: (1, b"\x16")})
        self.clock.now = 1
        self.feedback.step()
        self.assertTrue(self.feedback.session.active)
        self.feedback.step()
        self.assertEqual(trigger_samples(self.pad), NEUTRAL)
        self.clock.now += waveform.PERIOD
        self.feedback.on_output(trigger_report(left=VIBRATION))
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][4], 0x9c)
        self.assertNotEqual(trigger_samples(self.pad), NEUTRAL)

    def test_gpa6_replay_refusal_does_not_fail_disconnect_or_reconnect(self):
        self.pad.faults[0x53] = deque([None] * 2 + ["packet_error"] * 4)
        self.feedback.set_connected(False)
        self.feedback.step()
        self.assertIsNone(self.feedback.failed)
        self.assertIsNone(self.feedback.session)
        self.assertIsNone(self.pad._grip_session)
        self.assertEqual(self.pad.runtime, {16: (0, b""), 17: (0, b"")})
        self.feedback.set_connected(True)
        self.feedback.step()
        self.assertTrue(self.feedback.session.active)

    def test_write_failure_with_cleanup_timeout_reconnects_without_replaying_samples(self):
        self.audio(pcm())
        self.pad.faults[0x57] = deque(["write_error"])
        self.pad.faults[0xa1] = deque(["drop"])
        self.feedback.step()
        self.assertIsNone(self.feedback.session)
        self.assertFalse(self.feedback.blocks)
        self.clock.now = 1
        self.feedback.step()
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))

    def test_disconnect_during_setup_and_cleanup_can_reconnect(self):
        self.feedback.set_connected(False)
        self.feedback.step()
        # A transport disconnect during setup also prevents stop writes.
        self.pad.faults[0x53] = deque(["disconnect"])
        self.feedback.set_connected(True)
        self.feedback.step()
        self.assertIsNone(self.feedback.session)
        self.assertIsNone(self.pad._grip_session)
        self.pad.present = True
        self.clock.now = 1
        self.feedback.step()
        self.assertTrue(self.feedback.accepting)

    def test_identify_timeout_during_reconnect_is_retried(self):
        self.feedback.set_connected(False)
        self.feedback.step()
        self.pad.history.clear()
        self.pad.faults[1] = deque(["drop"])
        self.feedback.set_connected(True)
        self.feedback.step()
        self.assertIsNone(self.feedback.session)
        self.assertIsNone(self.pad._grip_session)
        self.assertFalse(self.feedback.accepting)
        self.assertFalse(any(c in (0x53, 0x57) for c, _ in self.pad.history))
        self.clock.now = .5
        self.feedback.step()
        self.assertEqual(self.opener.call_count, 2)
        self.clock.now = 1
        self.feedback.step()
        self.assertTrue(self.feedback.accepting)
        self.assertEqual(self.feedback.session.uid, self.pad.uid)

    def test_malformed_identify_reply_is_fatal(self):
        self.feedback.set_connected(False)
        self.feedback.step()
        self.pad.history.clear()
        self.pad.faults[1] = deque(["malformed"])
        self.feedback.set_connected(True)
        with self.assertRaises(identity.WrongDevice):
            self.feedback.step()
        self.assertIsNone(self.pad._grip_session)
        self.assertFalse(any(c in (0x53, 0x57) for c, _ in self.pad.history))

    def test_lost_cleanup_ack_on_disconnect_can_reconnect(self):
        self.audio(pcm())
        self.feedback.on_output(rumble(255, 255))
        self.pad.faults[0x53] = deque(["drop"])
        self.feedback.set_connected(False)
        self.feedback.step()
        self.assertIsNone(self.feedback.session)
        self.assertIsNone(self.pad._grip_session)
        self.assertEqual(self.pad.runtime, self.original)
        self.feedback.set_connected(True)
        self.clock.now = 1
        self.feedback.step()
        self.assertTrue(self.feedback.accepting)
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))

    def test_lost_cleanup_ack_on_profile_change_can_reconnect(self):
        self.audio(pcm())
        self.feedback.on_output(rumble(255, 255))
        self.pad.maps[1][23:27] = bytes((0, 0, 1, 22))
        self.pad.change_profile(1)
        self.pad.faults[0x57] = deque(["write_error"])
        self.pad.faults[0x53] = deque(["drop"])
        self.feedback.step()
        self.assertIsNone(self.feedback.session)
        self.assertIsNone(self.pad._grip_session)
        self.assertEqual(self.pad.runtime, {16: (0, b""), 17: (1, b"\x16")})
        self.clock.now = 1
        self.feedback.step()
        self.assertTrue(self.feedback.accepting)
        self.assertEqual(self.feedback.session.slot, 1)
        self.feedback.step()
        self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))

    def test_replacement_uuid_is_refused_before_writes(self):
        self.feedback.set_connected(False)
        self.feedback.step()
        replacement = FakeApex6(uid="ff" * 16)
        self.opener.return_value = replacement
        self.feedback.set_connected(True)
        with self.assertRaises(identity.WrongDevice):
            self.feedback.step()
        self.assertFalse(any(c in (0x53, 0x57) for c, _ in replacement.history))

    def test_malformed_cleanup_identity_prevents_mode_writes(self):
        self.feedback.set_connected(False)
        self.feedback.step()
        self.feedback.motion = False
        self.feedback.set_connected(True)
        self.feedback.step()
        self.pad.faults[4] = deque(["malformed"])
        self.pad.history.clear()
        self.feedback.set_connected(False)
        with self.assertRaises(gpa6.ProtocolError):
            self.feedback.step()
        self.assertEqual([c for c, _ in self.pad.history], [4])
        self.assertIsNone(self.pad._grip_session)

    def test_silent_motion_recovers_without_waiting_or_restarting_grips(self):
        f, pad = self.feedback, self.pad
        session = f.session
        f.on_motion()
        pad.raw_motion = False  # short wireless interruption, same open handles
        pad.history.clear()
        self.clock.now = bridge.MOTION_SILENCE - waveform.PERIOD
        f.step()
        self.assertEqual([cmd for cmd, _ in pad.history], [0x57])
        replies = deque()

        def broadcast(report, **kwargs):
            self.assertEqual(kwargs["wait"], 0)
            replies.extend(send(report, **kwargs))

        send = pad.send
        with patch.object(pad, "send", side_effect=broadcast):
            for _ in range(3):
                self.clock.now += waveform.PERIOD
                self.audio(pcm())
                f.step()
                while replies:
                    f.on_control(pad.report_layout.unwrap(replies.popleft()))
                self.assertNotEqual(samples(pad, 0), NEUTRAL)
        self.assertEqual([cmd for cmd, _ in pad.history],
                         [0x57, 0x57, 4, 0x57, 0x10, 0x57, 0x11])
        self.assertTrue(pad.raw_motion)
        self.assertIs(f.session, session)
        self.assertEqual(self.opener.call_count, 1)

    def test_motion_recovery_timeout_cooldown_and_late_reply(self):
        f, pad = self.feedback, self.pad
        f.on_motion()
        pad.history.clear()
        for now in (.6, 1.3, 2.0, 3.0):
            self.clock.now = now
            f.step()
        f.on_control(pad._reply(4, bytes.fromhex(pad.uid)))
        self.clock.now = 3.59
        f.step()  # late reply during cooldown
        self.assertEqual([c for c, _ in pad.history if c != 0x57], [4])
        self.clock.now = 3.6
        f.step()  # retry without any evdev input
        f.on_control(pad._reply(4, bytes.fromhex(pad.uid)))
        f.step()
        f.on_control(pad._reply(0x10, bytes(25)))
        f.on_motion()  # resumed on its own before the enable write
        f.step()
        self.assertEqual([c for c, _ in pad.history if c != 0x57], [4, 4, 0x10])
        self.assertTrue(f.accepting)

    def test_motion_retries_until_samples_resume_without_gamepad_input(self):
        f, pad = self.feedback, self.pad
        pad.history.clear()
        f.on_motion()
        for attempt in range(4):
            self.clock.now = bridge.MOTION_SILENCE + attempt * bridge.MOTION_RETRY
            f.step()
            f.on_control(pad._reply(4, bytes.fromhex(pad.uid)))
            f.step()
            f.on_control(pad._reply(0x10, bytes(25)))
            f.step()  # even a successful enable write does not prove recovery
        for _ in range(40):
            self.clock.now += .1
            f.on_motion()
            f.step()
        self.assertEqual([c for c, _ in pad.history if c != 0x57], [4, 0x10, 0x11] * 4)

    def test_motion_recovery_refuses_takeover_corrupt_reply_and_replacement(self):
        f, pad = self.feedback, self.pad
        f.on_motion()
        pad.history.clear()
        self.clock.now = 1
        f.step()
        f.on_control(pad._reply(4, bytes.fromhex(pad.uid)))
        f.step()
        f.on_control(pad._reply(0x10, bytes([1]) + bytes(24)))
        f.step()
        self.clock.now += 4
        f.step()
        f.on_control(b"\x5a\xa5\x04\x01")
        f.step()
        self.assertTrue(f.accepting)
        self.clock.now += 4
        f.step()
        f.on_control(pad._reply(4, bytes.fromhex("ff" * 16)))
        with self.assertRaises(bridge.identity.WrongDevice):
            f.step()
        self.assertEqual([c for c, _ in pad.history if c != 0x57], [4, 0x10, 4, 4])

    def test_failed_motion_write_does_not_reconnect_feedback(self):
        f, pad = self.feedback, self.pad
        session = f.session
        f.on_motion()
        pad.raw_motion = False
        pad.faults[0x11] = deque(["write_error"])
        self.clock.now = 1
        f.step()
        f.on_control(pad._reply(4, bytes.fromhex(pad.uid)))
        f.step()
        f.on_control(pad._reply(0x10, bytes(25)))
        f.step()
        self.assertFalse(pad.raw_motion)
        self.assertIs(f.session, session)
        self.assertTrue(f.accepting)

    def test_motion_recovery_does_not_cross_disconnect(self):
        f, pad = self.feedback, self.pad
        f.on_motion()
        self.clock.now = 1
        f.step()
        f.set_connected(False)
        f.set_connected(True)
        f.step()
        pad.history.clear()
        f.on_control(pad._reply(4, bytes.fromhex(pad.uid)))
        self.clock.now = 5
        f.step()
        self.assertEqual([c for c, _ in pad.history], [0x57])

    def test_steady_feedback_sends_no_control_queries(self):
        self.pad.history.clear()
        for i in range(150):
            self.clock.now = i * waveform.PERIOD
            self.feedback.on_motion()  # identical stationary reports are still fresh
            self.feedback.step()
        self.assertEqual([c for c, _ in self.pad.history], [0x57] * 150)


class RotaryFeedbackTests(unittest.TestCase):
    period = 1 / haptics.RUMBLE_HZ

    def connect(self, *outputs, **options):
        self.clock = Clock()
        pad = FakeApex6(device_type=149, features=0x77)
        options.setdefault("fusion_triggers", True)
        feedback = bridge.Feedback(pad.uid, clock=self.clock, open_pad=lambda _: pad,
                                   open_rumble=Mock(side_effect=outputs), **options)
        self.addCleanup(feedback.close)
        feedback.set_connected(True, input_path="/dev/input/event42")
        feedback.step()
        feedback.open_rumble.assert_called_once_with("/dev/input/event42", pad.path)
        return pad, feedback

    def test_arm_one_shot_before_loop_and_recheck_deferred_side(self):
        output = Mock()
        pad, f = self.connect(output, fusion_triggers=False)
        pad.history.clear()
        f.on_output(trigger_report(left=AIM, right=WEAPON, motors=(255, 0)))
        f.step()
        self.assertEqual(list(pad.history), [(0x53, bytes.fromhex("01 01 04 01 24 01 4d"))])
        # Another weapon update cannot displace the deferred loop. Its
        # latest level wins, and an Off supersedes the pending weapon.
        self.clock.now = .008
        stronger = bytes.fromhex("25 0c 00 06 00 00 00 00 00 00 00")
        f.on_output(trigger_report(left=VIBRATION, right=stronger))
        f.step()
        self.assertEqual(pad.history[-1], (0x53, bytes.fromhex("01 00 04 00 c0 17 20")))
        self.clock.now = .016
        f.on_output(trigger_report(right=OFF))
        f.step()
        self.assertEqual(pad.history[-1], (0x53, bytes((1, 1, 0))))
        self.assertEqual(len(pad.history), 3)
        self.assertEqual(pad.frame_count, 0)
        output.play.assert_called_once()

    def test_base_model_stays_independent_with_mapped_input(self):
        output = Mock()
        pad, feedback = self.connect(output, fusion_triggers=False)
        feedback.set_travel(0, 100)
        feedback.on_motion((0, 100))
        feedback.on_output(trigger_report(right=VIBRATION, motors=(255, 0)))
        feedback.step()
        self.clock.now += waveform.PERIOD
        feedback.step()
        self.assertEqual(pad.trigger_runtime[1][0], 4)
        self.assertEqual(pad.frame_count, 0)
        output.play.assert_called_once()
        feedback.on_motion(None)
        self.clock.now += waveform.PERIOD
        feedback.step()
        self.assertEqual(pad.frame_count, 0)
        self.assertEqual(pad.trigger_runtime[1][0], 4)

    def test_rotary_grips_use_selected_evdev_rumble_and_independent_trigger_stream(self):
        output, reconnected = Mock(), Mock()
        pad, feedback = self.connect(output, reconnected)
        feedback.set_travel(0, 255)
        feedback.on_output(trigger_report(right=VIBRATION, motors=(255, 0)))
        feedback.step()
        self.assertEqual(output.play.call_args.args[:2], (65535, 0))
        self.assertEqual(pad.frames[-1][4], 0x85)
        self.assertNotEqual(trigger_samples(pad), NEUTRAL)
        self.assertEqual((samples(pad, 0), samples(pad, 1)), (NEUTRAL, NEUTRAL))

        # Speaker channels alone leave both FF motors quiet.
        feedback.on_output(rumble(0, 0))
        self.clock.now += self.period
        speakers = pcm(left=0, right=0)
        feedback.on_audio(speakers, self.clock())
        feedback.step()
        output.stop.assert_called_once()
        output.play.reset_mock()
        for _ in range(4):
            self.clock.now += self.period
            data = pcm(left=16000, right=16000)
            feedback.on_audio(data, self.clock())
            feedback.step()
        self.assertTrue(any(max(call.args[:2]) > 0 for call in output.play.call_args_list))
        self.assertEqual(pad.frames[-1][4], 0x85)
        self.assertNotEqual(trigger_samples(pad), NEUTRAL)
        self.assertTrue(all(frame[4] & 0x18 == 0 for frame in pad.frames))
        feedback.set_connected(False)
        feedback.step()
        output.close.assert_called_once()

        feedback.set_connected(True, input_path="/dev/input/event63")
        feedback.step()
        feedback.open_rumble.assert_called_with("/dev/input/event63", pad.path)
        feedback.step()
        reconnected.play.assert_not_called()
        self.assertEqual(trigger_samples(pad), NEUTRAL)
        feedback.on_output(rumble(0, 255))
        self.clock.now += self.period
        feedback.step()
        self.assertEqual(reconnected.play.call_args.args[:2], (0, 65535))

    def test_trigger_packets_at_125_hz_and_rotary_grips_at_60_hz(self):
        output = Mock()
        pad, feedback = self.connect(output)
        feedback.set_travel(0, 255)
        feedback.on_output(trigger_report(right=VIBRATION))
        trigger_times, ff_times = [], []
        output.play.side_effect = lambda *a, **k: ff_times.append(self.clock.now)
        for ms in range(101):
            self.clock.now = ms / 1000
            feedback.on_output(rumble(ms + 1, 0))
            count = pad.frame_count
            feedback.step()
            if pad.frame_count > count:
                trigger_times.append(ms)
                self.assertEqual(pad.frames[-1][4], 0x85)
        self.assertEqual(trigger_times, list(range(0, 101, 8)))
        self.assertIn(len(ff_times), (6, 7))
        for index, timestamp in enumerate(ff_times):
            self.assertAlmostEqual(timestamp, index / haptics.RUMBLE_HZ, delta=.0011)
        self.assertFalse(any(cmd == 0x53 and payload[2] == 4 for cmd, payload in pad.history))

    def test_latest_complete_urb_uses_apex5_tuning_and_cadence(self):
        output = Mock()
        pad, feedback = self.connect(output, gain=.8, crossover=620, gate=.025, curve=1.25)
        device = usb_device(feedback, feedback.clock)
        feedback.step()  # begin an idle 60 Hz interval
        # A fresh URB supersedes the first one. All three submitted packets
        # carry audio. The USB transfer buffer includes padding after the first.
        older = pcm(32000, 32000)
        device.isochronous(EP_ISO_OUT, older, [(0, len(older), 0, 0)])
        self.clock.now = .008
        feedback.step()
        output.play.assert_not_called()
        first = pcm(12000, 6000, 48)
        second = pcm(-4000, -9000, 96)
        data = first + b"padding!" + second + first
        last = len(first) + 8 + len(second)
        packets = [(0, len(first), 0, -errno.EXDEV), (len(first) + 8, len(second), 0, -errno.EXDEV),
                   (last, len(first), 0, -errno.EXDEV)]
        device.isochronous(EP_ISO_OUT, data, packets)
        self.clock.now = self.period
        feedback.step()
        low, high = haptics.Splitter(rate=6000, crossover=620).process(
            haptics.unpack_s16(first + second + first, decimate=8))
        levels = haptics.levels_to_motors(low, high, .8, .025, 1.25)
        output.play.assert_called_once_with(levels[0] * 257, levels[1] * 257, duration_ms=150)
        self.assertFalse(any(frame[4] & 0x18 for frame in pad.frames))
        # Maintain the measured levels through the next tick, then clear the
        # FF effect when the stream becomes stale.
        self.clock.now = 2 * self.period
        feedback.step()
        output.stop.assert_not_called()
        self.clock.now = 4 * self.period
        feedback.step()
        output.stop.assert_called_once_with()

    def test_unavailable_rotary_rumble_preserves_trigger_feedback(self):
        pad, feedback = self.connect(OSError(errno.EOPNOTSUPP, "missing FF_RUMBLE"))
        feedback.set_travel(255, 0)
        feedback.on_output(trigger_report(left=VIBRATION, motors=(128, 128)))
        feedback.step()
        self.assertTrue(feedback.accepting)
        self.assertEqual(pad.frames[-1][4], 0x84)
        self.assertNotEqual(trigger_samples(pad), NEUTRAL)

    def test_full_rotary_effect_table_keeps_triggers_running_until_reconnect(self):
        full, available = Mock(), Mock()
        full.play.side_effect = OSError(errno.ENOSPC, "effect slots are occupied")
        pad, feedback = self.connect(full, available)
        feedback.set_travel(255, 0)
        feedback.on_output(trigger_report(left=VIBRATION, motors=(255, 0)))
        feedback.step()
        full.play.assert_called_once()
        self.assertTrue(feedback.accepting)
        self.assertEqual(pad.frames[-1][4], 0x84)
        self.assertNotEqual(trigger_samples(pad), NEUTRAL)
        self.clock.now += self.period
        feedback.on_output(rumble(0, 255))
        feedback.step()
        full.play.assert_called_once()
        self.assertEqual(pad.frames[-1][4], 0x84)
        self.assertNotEqual(trigger_samples(pad), NEUTRAL)

        feedback.set_connected(False)
        feedback.step()
        full.close.assert_called_once()
        feedback.set_connected(True, input_path="/dev/input/event63")
        feedback.step()
        feedback.on_output(rumble(0, 255))
        feedback.step()
        self.assertEqual(available.play.call_args.args[:2], (0, 65535))


class WiringTests(unittest.TestCase):
    def test_motion_calibration_scales_biases_saturates_and_wraps_sensor_clock(self):
        state = ds5.InputState()
        sample = ((12000, -5000, -15000), (4096, 0, -4096))
        # 4096 raw counts of gravity reach each axis's advertised +/-g point.
        bridge._apply_motion(state, sample, (2**32 - 12000) / 3_000_000, 1.0, None)
        first = state.pack()
        self.assertEqual(struct.unpack_from("<6h", first, 16),
                         (12004, -4981, -14991, 8195, -26, -8220))
        bridge._apply_motion(state, sample, (2**32 + 12000) / 3_000_000, .5, 1.0)
        second = state.pack()
        self.assertEqual(struct.unpack_from("<6h", second, 16),
                         (6002, -2486, -7495, 4094, -26, -4117))
        t1, t2 = (struct.unpack_from("<I", r, 28)[0] for r in (first, second))
        self.assertLess(t2, t1)
        self.assertEqual((t2 - t1) & 0xffffffff, 24000)
        bridge._apply_motion(state, ((32768, -32768, 0), (32768, -32768, 0)),
                             1800, 4.0, 4.0)
        self.assertEqual(struct.unpack_from("<6h", state.pack(), 16),
                         (32767, -32768, 0, 32767, -32768, -21))

    def test_raw_motion_routing_restores_only_the_stream_this_session_enabled(self):
        for motion, fusion, features, active, needs_raw in (
                (True, True, 0xf7, False, True),
                (True, True, 0xf6, False, False),
                (False, True, 0xf7, False, False),
                (False, False, 0xf7, True, True),
                (False, False, 0xf7, False, True),
                (False, False, 0xe7, False, False),
                (False, False, 0xf6, False, True)):
            with self.subTest(motion=motion, fusion=fusion, features=features, active=active):
                pad = FakeApex6(features=features)
                pad.raw_motion = active
                feedback = bridge.Feedback(pad.uid, open_pad=lambda _: pad, motion=motion,
                                           fusion_triggers=fusion)
                try:
                    feedback.set_connected(True)
                    feedback.step()
                    self.assertTrue(feedback.accepting)
                    self.assertEqual(pad.raw_motion, bool(active or (needs_raw and features & 1)))
                    if not feedback.session.owns_raw_motion:
                        self.assertIsNone(feedback.recovery)
                finally:
                    feedback.close()
                self.assertEqual(pad.raw_motion, active)
                routes = [payload for cmd, payload in pad.history if cmd == 0x11]
                expected = ([bytes((255, value, 255, 255, 255)) + bytes(22) for value in (1, 0)]
                            if needs_raw and not active else [])
                self.assertEqual(routes, expected)
                self.assertFalse(any(cmd == 0x1c for cmd, _ in pad.history))

    def test_motion_probe_can_miss_the_first_status_after_replug(self):
        for active in (False, True):
            with self.subTest(active=active):
                pad = FakeApex6()
                feedback = bridge.Feedback(pad.uid, open_pad=lambda _: pad, motion=True)
                try:
                    feedback.set_connected(True)
                    feedback.step()
                    feedback.set_connected(False)
                    feedback.step()
                    pad.history.clear()
                    pad.raw_motion = active
                    pad.faults[0x10] = deque(["drop", "drop"])
                    feedback.set_connected(True)
                    feedback.step()
                    self.assertTrue(feedback.accepting and pad.raw_motion)
                    self.assertEqual(feedback.session.owns_raw_motion, not active)
                    self.assertEqual([cmd for cmd, _ in pad.history if cmd == 0x11], [] if active else [0x11])
                finally:
                    feedback.close()
                self.assertEqual(pad.raw_motion, active)

    def test_motion_routing_failure_keeps_grip_feedback_available(self):
        for command, fault in ((0x10, "drop"), (0x11, "error")):
            with self.subTest(command=command):
                pad = FakeApex6()
                pad.faults[command] = deque([fault] * (3 if command == 0x10 else 1))
                feedback = bridge.Feedback(pad.uid, open_pad=lambda _: pad, motion=True)
                try:
                    feedback.set_connected(True)
                    feedback.step()
                    feedback.on_output(rumble(255, 0))
                    feedback.step()
                    self.assertNotEqual(samples(pad, 0), NEUTRAL)
                    self.assertFalse(pad.raw_motion)
                finally:
                    feedback.close()
                routes = [payload[1] for cmd, payload in pad.history if cmd == 0x11]
                self.assertEqual(routes, [] if command == 0x10 else [1, 0])

    def test_motion_write_error_after_enable_still_restores_the_route(self):
        pad = FakeApex6()
        feedback = bridge.Feedback(pad.uid, open_pad=lambda _: pad, motion=True)
        send = pad.send

        def late_error(report, **kwargs):
            replies = send(report, **kwargs)
            if report[3] == 0x11 and report[6] == 1:
                raise OSError("receiver applied route before write failed")
            return replies

        with patch.object(pad, "send", side_effect=late_error):
            try:
                feedback.set_connected(True)
                feedback.step()
                self.assertTrue(pad.raw_motion)
                self.assertTrue(feedback.accepting)
                pad.faults[0x11] = deque(["write_error"])
            finally:
                feedback.close()
        routes = [payload[1] for cmd, payload in pad.history if cmd == 0x11]
        self.assertEqual(routes, [1, 0, 0])
        self.assertFalse(pad.raw_motion)

    def test_motion_reader_keeps_latest_valid_sample_across_unrelated_reports(self):
        resting = ((-11, -1, -7), (-69, 4631, 48))
        for layout, prefix in ((gpa6.ReportLayout(0, 32), b""),
                               (gpa6.ReportLayout(3, 64, (4,)), b"\x04")):
            with self.subTest(layout=layout):
                sender, receiver = socket.socketpair(type=socket.SOCK_DGRAM)
                self.addCleanup(sender.close)
                self.addCleanup(receiver.close)
                sender.setblocking(False)
                receiver.setblocking(False)
                pad = FakeApex6(layout=layout)
                pad.fd = receiver.fileno()
                link = bridge.InputLink(pad.path, motion=True)
                link.path, link.uid = pad.path, pad.uid
                with patch.object(bridge.registry, "open_pad", return_value=pad):
                    link._verify_input_peer()
                link.reader = Mock()
                self.assertIn(pad.fd, link.fds())

                sender.send(prefix + CAPTURED_MOTION)
                self.assertEqual(tuple(map(tuple, link.read_motion())), resting)
                for flag, expected in ((0, (27, 128)), (8, None)):
                    raw = bytearray(CAPTURED_MOTION)
                    raw[15:17] = bytes((27, 128))
                    raw[30] = flag
                    raw[31] = sum(raw[2:31]) & 255
                    sender.send(prefix + raw)
                    self.assertIsNotNone(link.read_motion())
                    self.assertEqual(link.raw_travel, expected)
                fresh = operator_report((700, -380, -210), (105, -900, 600))
                corrupt = bytearray(fresh)
                corrupt[-1] ^= 0x80
                for data in (CAPTURED_MOTION, fresh, bytes(corrupt),
                             b"\x5a\xa5\x53" + bytes(29), fresh[:28]):
                    sender.send(prefix + data)
                if prefix:
                    sender.send(b"\x03" + CAPTURED_MOTION)
                self.assertEqual(tuple(map(tuple, link.read_motion())),
                                 ((-380, -700, 210), (105, 600, 900)))
                self.assertIsNone(link.read_motion())

                link.on_control = Mock()
                reply = pad._reply(4, bytes.fromhex(pad.uid))
                sender.send(reply)
                self.assertIsNone(link.read_motion())
                link.on_control.assert_called_once_with(layout.unwrap(reply))

                # Bound work per input loop even if the vendor FD stays ready.
                for value in range(65):
                    sender.send(prefix + operator_report((0, value, 0), (0, 0, 0)))
                self.assertEqual(tuple(link.read_motion()[0]), (63, 0, 0))
                self.assertEqual(tuple(link.read_motion()[0]), (64, 0, 0))
                link.close()

    def test_raw_reader_matches_trigger_and_motion_capabilities(self):
        for motion, fusion, features, read_raw, forward in (
                (False, True, 0xf7, False, False),
                (False, False, 0xf7, True, False),
                (True, True, 0xf6, False, False),
                (True, True, 0xf7, True, True),
                (True, False, 0xf6, True, False),
                (True, False, 0xe7, True, True),
                (False, False, 0xe7, False, False)):
            with self.subTest(motion=motion, fusion=fusion, features=features):
                pad = FakeApex6(features=features)
                pad.fd = 42
                link = bridge.InputLink(pad.path, motion=motion, fusion_triggers=fusion)
                link.path, link.uid = pad.path, pad.uid
                with patch.object(bridge.registry, "open_pad", return_value=pad):
                    link._verify_input_peer()
                self.assertEqual(link.motion_on, read_raw)
                self.assertEqual(link.forward_motion, forward)
                self.assertIsNone(link.ctrl)
                self.assertEqual(link.motion_fd, pad.fd if read_raw else None)
                link.close()

    def test_no_motion_keeps_mode4_analog_input_and_skips_raw_stream_for_fusion(self):
        for model, features in ((149, 0x77), (150, 0xf7)):
            for fusion in (False, True):
                with self.subTest(model=model, fusion=fusion):
                    pad = FakeApex6(device_type=model, features=features)
                    pad.fd = 42
                    link = bridge.InputLink(pad.path, motion=False, fusion_triggers=fusion)
                    link.path, link.uid = pad.path, pad.uid
                    with patch.object(bridge.registry, "open_pad", return_value=pad):
                        link._verify_input_peer()
                    link.open = Mock(return_value=(True, None))
                    link.poll = Mock(return_value=False)
                    link.reader = Mock(path="/dev/input/event1", axes={})
                    link.reader.fileno.return_value = 41
                    link.reader.axis.side_effect = lambda code, lo, hi, default: (
                        1.0 if code in (evdev.ABS_Z, evdev.ABS_RZ) else default)
                    link.reader.pressed.return_value = False
                    clock = Clock()
                    f = bridge.Feedback(pad.uid, clock=clock, open_pad=lambda _: pad,
                                        open_rumble=Mock(), motion=False, fusion_triggers=fusion)
                    f.worker.start = f.step
                    f.worker.close = f._disconnect
                    client = Mock(port=FeedbackPort(), nodes=None)
                    args = SimpleNamespace(motors=True, no_motion=True, verify=False)
                    raw = bytearray(CAPTURED_MOTION)
                    raw[15:17] = bytes((71, 126))
                    raw[31] = sum(raw[2:31]) & 255

                    def select_step(watch, *_):
                        self.assertEqual(42 in watch, not fusion)
                        self.assertEqual(pad.raw_motion, not fusion)
                        if client.send_input.call_count == 2:
                            raise KeyboardInterrupt
                        clock.now += waveform.PERIOD
                        f.on_output(trigger_report(left=VIBRATION, right=VIBRATION))
                        f.step()
                        return ([42] if pad.raw_motion else []), [], []

                    with patch.object(bridge.time, "monotonic", clock), \
                            patch.object(controller_relay.select, "select", side_effect=select_step), \
                            patch.object(bridge.os, "read", side_effect=[raw, BlockingIOError()] * 2):
                        source = bridge.GPA6Input(link, args, f)
                        controller_relay.serve(source, client, None, lambda _: None, None)
                    link.close()
                    report = client.send_input.call_args.args[0]
                    self.assertEqual(report[5:7], bytes((255, 255) if fusion else (71, 126)))
                    self.assertEqual(report[16:32], bytes(16))
                    self.assertFalse(pad.raw_motion)
                    self.assertEqual([p[1] for c, p in pad.history if c == 0x11],
                                     [] if fusion else [1, 0])

    def test_controller_worker_owns_claim_and_cleanup(self):
        pad = FakeApex6()
        pad.fd = 42
        original = pad.runtime.copy()
        feedback = bridge.Feedback(pad.uid, open_pad=lambda _: pad)
        feedback.set_connected(True)
        try:
            feedback.start()
            deadline = time.monotonic() + 2
            while not feedback.accepting and time.monotonic() < deadline:
                time.sleep(.002)
            self.assertTrue(feedback.accepting)
            feedback.on_output(rumble(255, 0))
            while not pad.frames and time.monotonic() < deadline:
                time.sleep(.002)
            self.assertTrue(pad.frames)
        finally:
            feedback.close()
        self.assertIsNone(feedback.failed)
        self.assertIsNone(pad._grip_session)
        self.assertEqual(pad.runtime, original)

    def test_input_pins_uuid_and_usb_root_and_checks_axes(self):
        pad = FakeApex6()
        link = bridge.InputLink(pad.path)
        entry = discovered(pad)
        reader = Mock(abs={axis: None for axis in (
            evdev.ABS_X, evdev.ABS_Y, evdev.ABS_RX, evdev.ABS_RY,
            evdev.ABS_Z, evdev.ABS_RZ, evdev.ABS_HAT0X, evdev.ABS_HAT0Y)})
        with patch.object(bridge.registry, "find", return_value=entry), \
                patch.object(bridge.registry, "open_pad", return_value=pad), \
                patch.object(evdev, "usb_device_of_hidraw", return_value="/sys/selected"), \
                patch.object(evdev, "find_device", return_value=("/dev/input/event42", "Apex 6")) as find, \
                patch.object(evdev, "Reader", return_value=reader):
            self.assertIsNone(link._resolve())
            self.assertEqual(link.pad, "uid:" + pad.uid)
            self.assertIs(link._open_reader()[0], reader)
            find.assert_called_once_with(vendor=0x37d7, axes=True, usb_root="/sys/selected", require_gamepad=True)
            reader.abs = {}
            self.assertIsNone(link._open_reader()[0])
            reader.close.assert_called_once()
            pad.uid = "ff" * 16
            with self.assertRaisesRegex(bridge.identity.WrongDevice, "UUID changed"):
                link._verify_input_peer()
        self.assertFalse(link.want_ctrl)
        self.assertFalse(link.want_motion)

    def test_input_requires_usb_topology_and_reported_haptic_hardware(self):
        pad = FakeApex6()
        with patch.object(bridge.registry, "find", return_value=discovered(pad)), \
                patch.object(bridge.registry, "open_pad", return_value=pad), \
                patch.object(evdev, "usb_device_of_hidraw", return_value=None):
            self.assertIn("no USB", bridge.InputLink(pad.path)._resolve())
            link = bridge.InputLink(pad.path)
            link.path, link.uid = pad.path, pad.uid
            for features in (0x80, 0x10, 0x90):
                with self.subTest(features=features):
                    pad.features = features
                    link._verify_input_peer()
            pad.features = 0
            with self.assertRaises(bridge.identity.WrongDevice):
                link._verify_input_peer()

    def test_input_reconnect_reresolves_uuid_after_reader_failure(self):
        required = (evdev.ABS_X, evdev.ABS_Y, evdev.ABS_RX, evdev.ABS_RY,
                    evdev.ABS_Z, evdev.ABS_RZ, evdev.ABS_HAT0X, evdev.ABS_HAT0Y)
        for failure in ("missing", "open", "axes"):
            with self.subTest(failure=failure):
                clock, ctrl = Clock(), FakeApex6()
                link = bridge.InputLink(ctrl.path, clock=clock)
                first = Mock(path="/dev/input/event1", abs=dict.fromkeys(required))
                incomplete = Mock(path="/dev/input/event2", abs={})
                recovered = Mock(path="/dev/input/event3", abs=dict.fromkeys(required))
                current = {"path": "/dev/hidraw1", "root": "/sys/usb/1-1"}
                scanned_roots = []

                def find_input(**kwargs):
                    scanned_roots.append(kwargs["usb_root"])
                    if kwargs["usb_root"] != current["root"]:
                        return None, None
                    if current["path"] == "/dev/hidraw2" and failure == "missing":
                        return None, None
                    number = current["path"][-1]
                    return f"/dev/input/event{number}", "Apex 6"

                def open_reader(path):
                    if path == incomplete.path and failure == "open":
                        raise OSError("input node disappeared")
                    return {r.path: r for r in (first, incomplete, recovered)}[path]

                with patch.object(bridge.registry, "find",
                                  side_effect=lambda *_a, **_k: discovered(ctrl, current["path"])) as find, \
                        patch.object(bridge.registry, "open_pad", return_value=ctrl), \
                        patch.object(evdev, "usb_device_of_hidraw", side_effect=lambda _: current["root"]), \
                        patch.object(evdev, "find_device", side_effect=find_input), \
                        patch.object(evdev, "Reader", side_effect=open_reader):
                    self.assertEqual(link.open(), (True, None))
                    self.assertIs(link.reader, first)
                    link.broken = True
                    self.assertTrue(link.poll())
                    self.assertFalse(link.connected)
                    first.close.assert_called_once()

                    current["path"] = "/dev/hidraw2"
                    clock.now = 1
                    self.assertFalse(link.poll())
                    self.assertIsNone(link.path)
                    self.assertIsNone(link.usb_root)
                    self.assertEqual(link.pad, "uid:" + ctrl.uid)
                    if failure == "axes":
                        incomplete.close.assert_called_once()

                    current.update(path="/dev/hidraw3", root="/sys/usb/2-1")
                    clock.now = 2
                    self.assertTrue(link.poll())
                    self.assertIs(link.reader, recovered)
                    self.assertEqual(link.path, current["path"])
                    self.assertEqual(link.usb_root, current["root"])
                    self.assertEqual(find.call_count, 3)
                    for call in find.call_args_list[1:]:
                        self.assertEqual(call.args[0], "uid:" + ctrl.uid)
                    self.assertEqual(scanned_roots,
                                     ["/sys/usb/1-1", "/sys/usb/1-1", "/sys/usb/2-1"])
                link.close()

    def test_cli_opt_in_validation_before_root_or_attach(self):
        from flydigi.cli.ds5_usbip import main
        for argv in (["--experimental-apex6"],
                     ["--experimental-apex6", "--device", "test", "--dump"],
                     ["--experimental-apex6", "--device", "test", "--gain", "nan"]):
            with patch("sys.argv", ["flydigi-ds5-usbip"] + argv), \
                    patch("sys.stderr"), patch.object(usbip_relay.usbip.Server, "attach") as attach:
                self.assertEqual(main(argv), 2)
                attach.assert_not_called()

    def test_failed_client_start_releases_input(self):
        args = SimpleNamespace(motors=True, gain=1, crossover=haptics.USB_CROSSOVER_HZ, gate=haptics.GATE,
                               curve=haptics.CURVE, no_motion=True, verify=False)
        pad = Mock()
        pad.open.side_effect = RuntimeError("missing input")
        client = Mock(nodes=None, port=FeedbackPort(), selector="uid:" + "ab" * 16)
        client.receive.return_value = nullcontext()
        with patch.object(bridge, "InputLink", return_value=pad), self.assertRaisesRegex(RuntimeError, "missing input"):
            bridge.run(args, lambda _: None, None, client, None)
        pad.close.assert_called_once_with()

    def test_runtime_keeps_virtual_pad_and_releases_input_across_disconnect(self):
        clock, ctrl = Clock(), FakeApex6()
        original = ctrl.runtime.copy()
        feedback = bridge.Feedback(ctrl.uid, clock=clock, open_pad=lambda _: ctrl, fusion_triggers=True)
        sender, receiver = socket.socketpair(type=socket.SOCK_DGRAM)
        self.addCleanup(sender.close)
        self.addCleanup(receiver.close)
        receiver.setblocking(False)
        read_ctrl = FakeApex6(uid=ctrl.uid)
        read_ctrl.fd = receiver.fileno()
        motion_link = bridge.InputLink(read_ctrl.path, motion=True)
        motion_link._motion_reader, motion_link.motion_on = read_ctrl, True
        # Run the real session state machine from select using a fake clock.
        feedback.worker.start = feedback.step
        feedback.worker.close = feedback._disconnect
        reader = Mock(path="/dev/input/event42", axes={})
        travel = {evdev.ABS_Z: 1.0, evdev.ABS_RZ: 0.0}
        reader.axis.side_effect = lambda code, lo, hi, default: travel.get(code, default)
        reader.pressed.side_effect = lambda code: code == evdev.BTN_SOUTH
        reader.fileno.return_value = 42
        pad = Mock(uid=ctrl.uid, connected=True, reader=reader,
                   name="Apex 6", drops=0, motion_fd=read_ctrl.fd)
        pad.open.return_value = (True, None)
        pad.read_input.side_effect = lambda on_frame: on_frame(reader) or True
        pad.raw_travel = (45, 80)
        pad.read_motion.side_effect = motion_link.read_motion
        pad.fds.side_effect = lambda: [42, read_ctrl.fd] if pad.reader else []
        poll_count = 0

        def poll():
            nonlocal poll_count
            poll_count += 1
            if poll_count == 4:
                pad.connected, pad.reader, pad.drops = False, None, 1
                pad.motion_fd = None
                return True
            if poll_count == 6:
                pad.connected, pad.reader = True, reader
                pad.motion_fd = read_ctrl.fd
                return True
            return False

        pad.poll.side_effect = poll
        reports = []
        client = Mock(nodes=None, port=FeedbackPort(), selector="uid:" + ctrl.uid)
        client.receive.return_value = nullcontext()
        client.send_input.side_effect = reports.append
        device = usb_device(feedback, feedback.clock)

        def select_step(*_):
            if poll_count == 10:
                raise KeyboardInterrupt
            if poll_count > 1:
                clock.now += waveform.PERIOD
            if poll_count == 9:
                clock.now += .125  # the input link stays up, with no new motion
            ready = []
            if poll_count in (1, 2, 8):
                data = (operator_report((700, -380, -210), (105, -900, 600))
                        if poll_count == 2 else CAPTURED_MOTION)
                sender.send(data)
                ready.append(read_ctrl.fd)
            if poll_count in (1, 4, 6, 8):
                device.transfer_out(EP_HID_OUT, trigger_report(left=VIBRATION, right=VIBRATION))
                if poll_count == 1:
                    audio = pcm()
                    device.isochronous(EP_ISO_OUT, audio, [(0, len(audio), 0, 0)])
            feedback.step()
            if poll_count in (1, 2, 3, 8):
                # Held L2 on first open, then held R2 after evdev changes.
                self.assertEqual(ctrl.frames[-1][4], 0x9c if poll_count < 3 else 0x9d)
                self.assertNotEqual(trigger_samples(ctrl), NEUTRAL)
            if poll_count == 7:  # no effect from the disconnected epoch
                self.assertEqual(trigger_samples(ctrl), NEUTRAL)
            if poll_count == 1:
                self.assertNotEqual(samples(ctrl, 0), NEUTRAL)
                self.assertNotEqual(samples(ctrl, 1), NEUTRAL)
            if poll_count == 2:
                travel.update({evdev.ABS_Z: 0.0, evdev.ABS_RZ: 1.0})
                ready.append(42)
            return ready, [], []

        args = SimpleNamespace(device="uid:" + ctrl.uid, motors=True, gain=1,
                               crossover=haptics.USB_CROSSOVER_HZ, gate=haptics.GATE, curve=haptics.CURVE,
                               no_motion=False, gyro_scale=1.0, accel_scale=None,
                               verify=False, desktop_log=False, haptics=False, experimental_apex6=True)
        with patch.object(bridge, "Feedback", return_value=feedback), \
                patch.object(bridge, "InputLink", return_value=pad), \
                patch.object(controller_relay.select, "select", side_effect=select_step), \
                patch.object(bridge.time, "monotonic", clock):
            bridge.run(args, lambda _: None, None, client, None)
        self.assertEqual([bool(r[8] & ds5.CROSS) for r in reports],
                         [True, True, True, False, False, True, True, True, True])
        self.assertEqual({r[53:55] for r in reports}, {b"\x2a\x0c"})
        self.assertEqual([r[5:7] for r in reports],
                         [bytes((255, 0))] + [bytes((0, 255))] * 2 + [bytes(2)] * 2 + [bytes((0, 255))] * 4)
        self.assertTrue(all(r[1:5] == bytes([128] * 4) for r in reports))
        # Expected virtual USB values include the offsets and spans advertised
        # by feature report 0x05. A stale/disconnected input clears every axis.
        motion = [struct.unpack_from("<6h", r, 16) for r in reports]
        self.assertEqual(motion[0], (-11, 9, -7, -141, 9235, 75))
        self.assertEqual(motion[1], (-380, -689, 210, 208, 1174, 1781))
        self.assertEqual(motion[2], motion[1])
        self.assertEqual(motion[3:7], [(0,) * 6] * 4)
        self.assertEqual(motion[7], motion[0])
        self.assertEqual(motion[8], (0,) * 6)
        stamps = [struct.unpack_from("<I", r, 28)[0] for r in reports]
        self.assertEqual((stamps[1] - stamps[0]) & 0xffffffff, 24000)
        self.assertGreater(stamps[3], stamps[2])
        self.assertEqual(stamps[3:7], [stamps[3]] * 4)
        self.assertGreater(stamps[7], stamps[2])
        self.assertGreater(stamps[8], stamps[7])
        self.assertFalse(any(cmd == 0x53 and payload[2] == 4 for cmd, payload in ctrl.history))
        self.assertEqual(ctrl.runtime, original)
        self.assertIsNone(ctrl._grip_session)
        client.receive.assert_called_once_with(feedback)


if __name__ == "__main__":
    unittest.main()
