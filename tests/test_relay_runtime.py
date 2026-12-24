#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""DualSense lifecycle tests with fake handles, clocks and local notifications."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import select
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import ds5, ds5_apex6, ds5_session, dsmode, identity, registry, relay, usbip
from flydigi.domain.devices import Operation, support
from flydigi.drivers.access import observation
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from flydigi.mock.pad import FakePad
from flydigi.runtime import usbip_relay
from flydigi.runtime.legacy_relay import LegacyInput, connected_input
from flydigi.runtime.legacy_feedback import Inbox, LegacyFeedback, MAX_EDGES, MAX_LATENCY, RIGHT_DELAY
from flydigi.runtime.relay_workers import RelayWorker, Wakeup


class EligibilityTests(unittest.TestCase):
    @staticmethod
    def discover(pad):
        return registry.probe_pad(pad, {"path": pad.path, "kind": "pad"}, deep=True)

    def test_routes_bind_the_launcher_claim_and_live_policy_to_the_same_driver(self):
        for pad, route, other in ((FakePad(), ds5_session.LEGACY, ds5_session.APEX6),
                                  (FakeApex6(), ds5_session.APEX6, ds5_session.LEGACY)):
            row = self.discover(pad)
            choice = ds5_session.relay_target(row)
            with self.subTest(driver=route.driver):
                self.assertIs(choice.route, route)
                self.assertTrue(choice.available)
                self.assertTrue(choice.controls(choice.selector).can_start)
                self.assertFalse(choice.controls("uid:wrong").can_start)
                self.assertFalse(choice.controls(choice.selector, playing=True).can_start)
                blocked = choice.controls(choice.selector, third_party=True)
                self.assertEqual(blocked.input_conflict, route == ds5_session.LEGACY)
                self.assertNotEqual(blocked.can_start, blocked.input_conflict)
                with self.assertRaises(ValueError):
                    dsmode.relay_argv(device=choice.selector, route=other)
                with patch.object(ds5_session, "_directory") as directory:
                    with self.assertRaises(ValueError), ds5_session.claim(choice.selector, route=other):
                        self.fail("mismatched USB owner")
                    directory.assert_not_called()
        for wrong in (self.discover(FakeVader5()), self.discover(FakeApex6(features=0x27)),
                      dict(row, device_type=130), dict(row, code="f5"), dict(row, relay_only=True)):
            self.assertFalse(ds5_session.relay_target(wrong).available)

    def test_session_projection_preserves_stop_without_retargeting_a_reused_node(self):
        row = self.discover(FakeApex6())
        selector = registry.key(row)
        sessions = {selector: dict(native=True, pad=dict(path=row["path"]))}
        replacement = dict(row, uid="01" * 16)
        with patch.object(registry, "list_devices", return_value=[replacement]) as scan, \
                patch.object(ds5_session, "playback_sessions", return_value={}):
            live, owned = ds5_session.discover(sessions)
            scan.assert_called_once_with(deep=True, skip_busy=True)
        self.assertEqual(live, replacement)
        choice = ds5_session.relay_target(owned)
        self.assertEqual(choice.selector, selector)
        self.assertIs(choice.route, ds5_session.APEX6)
        self.assertFalse(choice.available)
        self.assertIsNone(registry.selection_target(owned))

    def test_playback_does_not_claim_a_new_pad_at_the_same_path(self):
        pad = self.discover(FakeApex6())
        selector = "uid:" + "01" * 16
        owner = dict(path=pad["path"], features=dict(trigger_haptic=True))
        with patch.object(registry, "list_devices", return_value=[pad.copy()]), \
                patch.object(ds5_session, "playback_sessions", return_value={selector: owner}):
            live, owned = ds5_session.discover({})
        self.assertEqual(live, pad)
        self.assertEqual(registry.key(owned), selector)
        self.assertNotEqual(owned["path"], pad["path"])
        self.assertIsNone(registry.selection_target(owned))
        self.assertFalse(ds5_session.relay_target(owned).available)

    def test_playback_can_start_while_discovery_is_in_flight(self):
        selector = "uid:" + "01" * 16
        owner = dict(path="mock:pad0", stream="12")
        busy = dict(kind="pad", path=owner["path"], probe="busy", error="busy")
        with patch.object(registry, "list_devices", return_value=[busy]), \
                patch.object(ds5_session, "playback_sessions", side_effect=[{}, {selector: owner}]):
            row, = ds5_session.discover({})
        self.assertEqual(registry.key(row), selector)
        self.assertEqual(row["playback"], owner)
        self.assertIsNone(registry.selection_target(row))

    def test_discovery_legacy_and_native_relays_share_live_output_policy(self):
        for pad, route in ((FakePad(), ds5_session.LEGACY), (FakePad(device_type=130), None),
                           (FakeVader5(), None), (FakeApex6(features=0x27), None),
                           (FakeApex6(features=0x10), ds5_session.APEX6), (FakeApex6(features=0x80), ds5_session.APEX6)):
            row = self.discover(pad)
            for operation in (Operation.LIVE, Operation.RELAY):
                with self.subTest(operation=operation, row=row["model"], route=route):
                    self.assertEqual(support(observation(row), operation).available, bool(route))
            for candidate, link in ((ds5_session.LEGACY, relay.PadLink(pad="Desk")),
                                    (ds5_session.APEX6, ds5_apex6.InputLink("Desk"))):
                with self.subTest(candidate=candidate, route=route), patch.object(
                        registry, "find", return_value=row), patch.object(
                        relay.evdev, "usb_device_of_hidraw", return_value="usb") as usb:
                    if candidate == route:
                        self.assertEqual(ds5_session.target("Desk", route=candidate),
                                         registry.key(row))
                        self.assertIsNone(link._resolve())
                        usb.assert_called_once()
                    else:
                        with self.assertRaises(registry.DeviceNotFound):
                            ds5_session.target("Desk", route=candidate)
                        self.assertTrue(link._resolve())
                        usb.assert_not_called()

    def test_dump_keeps_input_without_opening_a_feedback_handle(self):
        for dump in (True, False):
            ctrl = FakePad()
            row = self.discover(ctrl)
            reader = Mock(path="input", axes={})
            reader.belongs_to.return_value = True
            reader.axis.return_value = 0
            reader.pressed.return_value = False
            args = SimpleNamespace(dump=dump, no_motion=True)
            with self.subTest(dump=dump), patch.object(registry, "find", return_value=row), \
                    patch.object(registry, "open_pad", return_value=ctrl), \
                    patch.object(relay.evdev, "usb_device_of_hidraw", return_value="usb"), \
                    patch.object(relay.PadLink, "_open_reader", return_value=(reader, "mock", None)), \
                    patch.object(relay.effects, "rumble") as rumble:
                with connected_input(args, registry.key(row), None, None, lambda _: None) as source:
                    self.assertTrue(source.pad.connected)
                    self.assertIs(source.pad.ctrl, None if dump else ctrl)
                    inbox = Inbox()
                    inbox.on_output(output(motors=(44, 2)))
                    inbox.on_output(output(left=(1, 22, 44)))
                    LegacyFeedback(source.pad, inbox).step()
                    self.assertEqual(bool(ctrl.live_effects), not dump)
                    self.assertEqual(rumble.called, not dump)
                if dump:
                    self.assertFalse(ctrl.live_effects)
                    rumble.assert_not_called()
                else:
                    self.assertEqual({side: effect[0] for side, effect in ctrl.live_effects.items()}, {1: 0, 2: 0})
                    rumble.assert_called_with(ctrl, 0, 0, wait=0.0)

    def test_full_selector_cannot_switch_driver_or_authorize_a_changed_peer(self):
        good = self.discover(FakeApex6())
        selector = registry.key(good)
        with patch.object(registry, "find") as find:
            self.assertEqual(ds5_session.target(selector, route=ds5_session.APEX6), selector)
            for selected, route in ((selector, ds5_session.LEGACY), ("uid:" + "11" * 13, ds5_session.APEX6),
                                    ("uid:" + "00" * 16, ds5_session.APEX6), (None, ds5_session.APEX6),
                                    ("", ds5_session.LEGACY)):
                with self.subTest(selected=selected, route=route), self.assertRaises(registry.DeviceNotFound):
                    ds5_session.target(selected, route=route)
            find.assert_not_called()
        for change in (dict(uid="01" * 16), dict(uid="00" * 16), dict(relay_only=True),
                       dict(dialect="legacy"), dict(error="Busy"), dict(device_type=130)):
            link = ds5_apex6.InputLink(selector)
            with self.subTest(change=change), patch.object(registry, "find", return_value=dict(good, **change)), \
                    patch.object(relay.evdev, "usb_device_of_hidraw") as usb:
                self.assertTrue(link._resolve())
                usb.assert_not_called()

    def test_no_feedback_if_live_uuid_is_all_zeros(self):
        pad = FakeApex6(uid="00" * 16)
        link = ds5_apex6.InputLink(pad.path)
        link.path, link.uid = pad.path, pad.uid
        with patch.object(registry, "open_pad", return_value=pad):
            with self.assertRaises(identity.WrongDevice):
                link._verify_input_peer()
        with self.assertRaises(identity.WrongDevice):
            with ds5_apex6.waveform.GripSession(pad, expected_uid=pad.uid, experimental=True):
                self.fail("zero UUID opened a live output")
        self.assertEqual([cmd for cmd, _ in pad.history], [1, 4, 1, 4])


class HandleTests(unittest.TestCase):
    def test_interrupted_publication_cannot_leak_an_input_reader(self):
        for failure in (KeyboardInterrupt(), RuntimeError("publish")):
            reader = Mock()
            link = relay.PadLink(want_ctrl=False, identified=Mock(side_effect=failure))
            link.entry, link.uid, link.usb_root = {}, "9a" * 13, "stub"
            with patch.object(link, "_open_reader", return_value=(reader, "mock", None)), \
                    patch.object(link, "_verify_input_peer"), \
                    patch.object(relay.evdev, "usb_device_of_hidraw", return_value="stub"):
                with self.assertRaises(type(failure)):
                    link.open()
                link.close()
                reader.close.assert_called_once()

    def test_closed_log_cannot_skip_cleanup_of_other_outputs(self):
        link = relay.PadLink(log=Mock(side_effect=BrokenPipeError))
        link._motion_requested = True
        ctrl = link.ctrl = Mock()
        with patch.object(relay.motion, "disable", return_value=False), \
                patch.object(relay.effects, "rumble") as rumble, \
                patch.object(relay.effects, "reset_triggers") as reset:
            link.close()
        rumble.assert_called_once_with(ctrl, 0, 0, wait=0.0)
        reset.assert_called_once_with(ctrl)
        ctrl.close.assert_called_once()

    def test_motion_enable_needs_cleanup_even_without_an_ack(self):
        for failure in (None, KeyboardInterrupt()):
            reader, ctrl = Mock(), Mock()
            link = relay.PadLink()
            with patch.object(link, "_open_reader", return_value=(reader, "mock", None)), \
                    patch.object(link, "_open_ctrl", return_value=(ctrl, None)), \
                    patch.object(relay.motion, "enable", side_effect=failure, return_value=False), \
                    patch.object(relay.motion, "disable") as disable, \
                    patch.object(relay.effects, "rumble"), \
                    patch.object(relay.effects, "reset_triggers") as reset:
                if failure:
                    with self.assertRaises(KeyboardInterrupt):
                        link.open()
                else:
                    self.assertTrue(link.open()[0])
                self.assertFalse(link.motion_on)
                link.close()
                disable.assert_called_once_with(ctrl)
                reset.assert_called_once_with(ctrl)
                reader.close.assert_called_once()
                ctrl.close.assert_called_once()


class WorkerTests(unittest.TestCase):
    def test_return_and_base_exception_wake_a_blocking_owner(self):
        for failure in (None, SystemExit("child exited")):
            with Wakeup() as wake, patch.object(threading, "excepthook") as hook:
                worker = RelayWorker("test", Mock(side_effect=failure))
                worker.on_exit = wake.notify
                try:
                    worker.start()
                    self.assertEqual(select.select([wake.fd], [], [], 1.0)[0], [wake.fd])
                    self.assertTrue(worker.done.is_set())
                    with self.assertRaises(RuntimeError) as caught:
                        worker.check()
                    self.assertIs(caught.exception.__cause__, worker.failed)
                    if failure:
                        self.assertIs(worker.failed, failure)
                finally:
                    worker.close()
                hook.assert_not_called()
                with self.assertRaises(RuntimeError):
                    worker.start()

    def test_usb_server_unblocks_before_join_and_closes_sockets_last(self):
        server = usbip.Server(Mock())
        reading, unblock = threading.Event(), threading.Event()
        lifecycle = []

        def receive():
            reading.set()
            if not unblock.wait(1):
                raise AssertionError("detach did not interrupt the read")
            lifecycle.append("interrupted")
            raise usbip.UsbIpError("closed")

        server._sock = Mock()
        server._sock.shutdown.side_effect = lambda _: unblock.set()
        server._sock.close.side_effect = lambda: lifecycle.append("closed")
        with patch.object(server, "_one_pdu", side_effect=receive):
            server.start()
            try:
                self.assertTrue(reading.wait(1))
            finally:
                server.detach()
        self.assertIsNone(server.failed)
        self.assertEqual(lifecycle, ["interrupted", "closed"])
        self.assertTrue(server.worker.done.is_set())

    def test_detach_and_unmask_are_inside_uuid_claim_even_on_start_failure(self):
        for fail in (True, False):
            events = []

            @contextmanager
            def claim(*args, **kwargs):
                events.append("claim")
                try:
                    yield Mock()
                finally:
                    events.append("unlock")

            args = SimpleNamespace(device="uid:" + "13" * 13, motors=False, desktop_log=False,
                                   hide_physical=True)
            server, mask = Mock(), Mock()
            server.detach.side_effect = lambda: events.append("detach")
            server.start.side_effect = RuntimeError("start") if fail else None
            mask.restore.side_effect = lambda: events.append("restore")
            with patch.object(dsmode.privilege, "attachment", return_value=nullcontext((Mock(), 0, Mock()))), \
                    patch.object(dsmode.pad_mask, "PhysicalMask", return_value=mask), \
                    patch.object(dsmode.ds5_session, "claim", claim):
                with self.assertRaisesRegex(RuntimeError, "start" if fail else "body"):
                    with dsmode.attached(server, args, lambda _: None):
                        raise RuntimeError("body")
            self.assertEqual(events, ["claim", "detach", "restore", "unlock"])

    def test_native_feedback_failure_wakes_owner_after_cleanup(self):
        failure = RuntimeError("failed")
        feedback = ds5_apex6.Feedback("ae" * 16)
        with Wakeup() as wake, patch.object(feedback, "step", side_effect=failure), \
                patch.object(feedback, "_disconnect") as cleanup:
            feedback.worker.on_exit = wake.notify
            try:
                feedback.start()
                self.assertEqual(select.select([wake.fd], [], [], 1)[0], [wake.fd])
                cleanup.assert_called_once()
                self.assertIs(feedback.failed, failure)
            finally:
                feedback.close()

    def test_native_disconnect_or_stop_during_feed_prevents_tick(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                feedback = ds5_apex6.Feedback("ae" * 16)
                feedback.set_connected(True, "fake")
                feedback.accepting = True
                session = feedback.session = Mock()
                feedback.session_epoch = feedback.epoch
                feedback.on_output(output(motors=(80, 60)))
                feedback.on_haptics(bytes(8), [(0, 8, 0, 0)])
                retire = feedback.worker.cancelled.set if stop else lambda: feedback.set_connected(False)
                session.feed.side_effect = lambda *args, **kwargs: retire()
                feedback.step()
                session.tick.assert_not_called()

    def test_native_stop_during_start_skips_physical_mask_and_restores_output(self):
        handle, session = Mock(), Mock()
        feedback = ds5_apex6.Feedback("ae" * 16, open_pad=lambda _: handle)
        feedback.mask = Mock()
        feedback.set_connected(True, "fake")
        session.start.side_effect = feedback.worker.cancelled.set
        session.info = {"haptic_grip": True, "trigger_haptic": True}
        with patch.object(ds5_apex6, "DualSenseSession", return_value=session):
            feedback.step()
        feedback.mask.hide.assert_not_called()
        session.stop.assert_called_once()
        handle.close.assert_called_once()

    def test_native_feedback_does_not_start_if_input_went_away_during_open(self):
        handle = Mock()

        def unplug(_selector):
            feedback.set_connected(False)
            return handle

        feedback = ds5_apex6.Feedback("ae" * 16, open_pad=unplug)
        feedback.set_connected(True, "fake")
        with patch.object(ds5_apex6, "DualSenseSession") as session:
            feedback.step()
            session.assert_not_called()
            handle.close.assert_called_once()


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(quiet=True, dump=False, no_motion=True, haptics=False, motors=False,
                                    experimental_apex6=False, verify=False)
        self.pad = Mock(motion_on=False, lock=threading.RLock(), generation=1, broken=False)
        self.pad.open.return_value = (True, None)
        self.pad.poll.return_value = False
        self.pad.fds.return_value = []
        self.pad.reader.fileno.return_value = -1
        for patcher in (patch.object(relay, "PadLink", return_value=self.pad), patch.object(relay, "build_state")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_usb_motion_battery_release_and_status(self):
        self.pad.motion_on = True
        self.pad.ctrl.fd = 17
        self.pad.read_motion.side_effect = [
            ("motion", (1, 2, 3), (4, 5, 6)),
            ("info", dict(battery_level=3, charging=False, connect_type="wired"))]
        self.args.gyro_scale, self.args.accel_scale = 3, 5
        self.pad.drops, self.pad.connected, self.args.verify = 1, True, True
        source = LegacyInput(self.pad, self.args)
        source.read([17])
        source.read([17])
        self.assertEqual(source.motion_frames, 1)
        self.assertEqual((source.state.gyro, source.state.accel), ([3, 6, 9], [20, 25, 30]))
        self.assertEqual(source.state.battery_charge, 6)
        self.pad.request_info.assert_called_once()
        inbox = Inbox()
        inbox.on_output(output(motors=(40, 90)))
        self.pad.poll.return_value = True
        self.pad.connected = False
        source.poll(inbox)
        self.assertEqual(source.state.gyro, [0, 0, 0])
        self.assertEqual(inbox.take_levels().hid, (0, 0))
        device = SimpleNamespace(stalls=None, haptic_urbs=100)
        logs = []
        with patch.object(usbip_relay.time, "monotonic", side_effect=[0, 10.1]):
            reports = usbip_relay.Reports(source, inbox, LegacyFeedback(self.pad, inbox),
                                          device, None, logs.append)
            reports.tick(10.099)
        self.assertEqual(dsmode.parse_status(logs[0]), dict(
            reports=0, evdev=0, motion=1, out=1, iso_urbs=100, pad=0, drops=1, loopback=0))

    def test_usb_server_failure_prevents_opening_any_physical_handle(self):
        @contextmanager
        def attached(server, *args, **kwargs):
            with patch.object(server, "_one_pdu", side_effect=usbip.UsbIpError("lost transport")):
                server.start()
                try:
                    self.assertTrue(server.worker.done.wait(1))
                    yield None, None, None
                finally:
                    server.detach()

        with patch.object(dsmode, "attached", attached), self.assertRaisesRegex(RuntimeError, "lost transport"):
            usbip_relay.serve(self.args, lambda _: None)
        self.pad.open.assert_not_called()

    def test_usb_host_poll_and_feedback_failure_release_the_physical_pad(self):
        events = []
        self.pad.close.side_effect = lambda: events.append("release")

        def respond(server, endpoint, data):
            if len(events) > 10:
                self.fail("feedback failure did not reach the input owner")
            self.assertEqual(endpoint, usbip_relay.EP_HID_IN)
            self.assertEqual(len(data), 64)
            events.append("report")
            server.device.on_output(output(motors=(40, 80)))
            return True

        def fail(ctrl, left, right, **kwargs):
            if (left, right) == (40, 80):
                events.append("feedback")
                raise relay.DeviceBusy("claim failed")

        with patch.object(dsmode, "attached", return_value=nullcontext((None, None, None))), \
                patch.object(usbip.Server, "complete_one", respond), \
                patch.object(relay.effects, "rumble", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "claim failed"):
                usbip_relay.serve(self.args, lambda _: None)
        self.assertEqual(events[0], "report")
        self.assertIn("feedback", events)
        self.assertEqual(events[-1], "release")


def output(*, motors=None, left=None, right=None, flags=None):
    data = bytearray(48)
    data[0] = 2
    if motors:
        data[1] |= ds5.FLAG0_MOTOR
        data[3:5] = bytes(reversed(motors))
    for trigger, offset, flag in ((right, 11, ds5.FLAG0_RIGHT_TRIGGER), (left, 22, ds5.FLAG0_LEFT_TRIGGER)):
        if trigger:
            data[1] |= flag
            data[offset:offset + len(trigger)] = bytes(trigger)
    if flags is not None:
        data[1] = flags
    return bytes(data)


class LegacyFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.now = 1.0
        self.inbox = Inbox(meter=True, clock=lambda: self.now)
        self.pad = relay.PadLink()
        self.pad.ctrl = Mock()
        self.audio = Mock()
        self.audio.update.return_value = (64, 80)
        self.feedback = LegacyFeedback(self.pad, self.inbox, audio=self.audio)
        patcher = patch.object(relay.effects, "rumble")
        self.rumble = patcher.start()
        self.addCleanup(patcher.stop)

    def edges(self):
        return [tuple(call.args[0][6:10]) for call in self.pad.ctrl.send.call_args_list]

    def test_trigger_deadlines_are_independent_of_grip_audio(self):
        self.inbox.on_output(output(motors=(10, 20)))
        for _ in range(2):
            self.inbox.on_output(output(right=(1, 25, 30), left=(38, 240, 3)))
        self.inbox.on_output(output(right=(5,)))
        self.inbox.on_output(output(motors=(40, 90)))
        self.inbox.on_haptics(bytes(8), ())
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 1, 30, 10)])
        self.rumble.assert_called_once_with(self.pad.ctrl, 64, 90, wait=0.0)
        self.feedback.step()
        self.rumble.assert_called_once()
        self.now += MAX_LATENCY
        self.feedback.step()
        self.rumble.assert_called_with(self.pad.ctrl, 40, 90, wait=0.0)
        self.assertEqual(len(self.edges()), 1)
        self.now = 1.100
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 1, 30, 10), (2, 1, 25, 30), (2, 0, 0, 0)])

    def test_unity_off_and_weapon_each_get_a_timer_including_across_audio_ticks(self):
        weapon = (0x25, 12, 0, 2)
        aim = (0x21, 255, 3, 73, 146, 36, 9)
        self.inbox.on_output(output(left=(5,), right=(5,)))
        self.now += 0.0002
        self.inbox.on_output(output(left=aim, right=weapon))
        self.inbox.on_haptics(bytes(8), ())
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 0, 0, 0), (1, 1, 140, 10)])
        self.now = 1.0999
        self.inbox.on_haptics(bytes(8), ())
        self.feedback.step()
        self.assertEqual(len(self.edges()), 2)
        self.assertAlmostEqual(self.inbox.timeout(None, 0), 0.0001)
        self.now = 1.100
        self.feedback.step()
        self.assertEqual(self.edges()[2:], [(2, 0, 0, 0)])
        self.assertAlmostEqual(self.inbox.timeout(None, 0), 0.0002)
        self.now = 1.10021
        self.feedback.step()
        self.assertIsNone(self.inbox.timeout(None, 0))
        packets = [bytes(c.args[0][3:13]) for c in self.pad.ctrl.send.call_args_list]
        self.assertEqual(packets, [bytes.fromhex(s) for s in (
            "51 0a 00 01 00 00 00 00 00 00", "51 0a 00 01 01 8c 0a 00 00 00",
            "51 0a 00 02 00 00 00 00 00 00", "51 0a 00 02 03 46 00 0c 00 00")])

    def test_duplicates_compare_final_parameters_without_moving_deadlines(self):
        self.inbox.on_output(output(right=(0x25, 12, 0, 2), flags=0))
        self.now += 0.05
        self.inbox.on_output(output(right=(0x25, 36, 0, 7)))
        self.inbox.on_output(output(right=(0x25, 12, 0, 6)))
        self.inbox.on_output(output(left=(1, 45, 80)))
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 1, 45, 80)])
        self.now = 1.100
        self.feedback.step()
        self.assertEqual(self.edges()[1:], [(2, 3, 70, 0)])
        self.assertIsNone(self.inbox.timeout(None, 0))
        self.inbox.on_output(output(left=(1, 45, 80, 42)))
        self.inbox.on_output(output(left=(1, 45, 81)))
        self.feedback.step()
        self.assertEqual(self.edges()[2:], [(1, 1, 45, 81)])

    def test_separate_rumble_and_trigger_cache_flags_and_unguarded_trigger_blocks(self):
        feedback = LegacyFeedback(self.pad, self.inbox)
        for flag in (1, 1, 2, 3, 7, 12, 64, 0):
            self.inbox.on_output(output(flags=flag, motors=(flag, 19), left=(38, 240, 3)))
        feedback.step()
        self.assertEqual([call.args[1:] for call in self.rumble.call_args_list],
                         [(1, 19), (1, 19), (2, 19), (3, 19)])
        self.assertEqual(self.edges(), [(1, 1, 30, 1), (1, 1, 30, 64)])

    def test_bad_usb_reports_cannot_update_cache_or_start_a_timer(self):
        data = output(motors=(55, 66), left=(1, 10, 20), right=(5,), flags=1)
        for invalid in (b"", data[:32], bytes([0x31])+data[1:], data+bytes(17)):
            self.inbox.on_output(invalid)
        self.assertEqual(self.inbox.current_hid(), (0, 0))
        self.assertIsNone(self.inbox.timeout(None, 0))
        self.inbox.on_output(output(flags=0, left=(38, 240, 3)))
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 1, 30, 0)])

    def test_audio_rate_limit_does_not_defer_trigger_changes(self):
        self.inbox.on_haptics(bytes(8), ())
        self.feedback.step()
        self.now += 0.001
        self.inbox.on_haptics(bytes([7])*8, ())
        self.inbox.on_output(output(left=(1, 80, 90)))
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 1, 80, 90)])
        self.audio.update.assert_called_once()
        self.now += 0.017
        self.feedback.step()
        self.audio.update.assert_called_with(bytes([7])*8)

    def test_second_timer_expires_during_off_write_before_grip_mix(self):
        order = []

        def send(payload, wait):
            order.append(payload[7])
            self.now += .004

        self.pad.ctrl.send.side_effect = send
        self.rumble.side_effect = lambda *a, **kw: order.append("grips")
        self.inbox.on_output(output(right=(5,)))
        self.now += .0002
        self.inbox.on_output(output(right=(0x25, 12, 0, 2)))
        self.now = 1.100
        self.inbox.on_haptics(bytes(8), ())
        self.feedback.step()
        self.assertEqual(self.inbox.timeout(None, 0), 0)
        self.feedback.step()
        self.assertEqual(order, [0, 3, "grips"])

    def test_worker_wakes_for_r2_without_another_report(self):
        inbox = Inbox()
        feedback = LegacyFeedback(self.pad, inbox)
        delivered = threading.Event()
        times = []

        def send(payload, wait):
            times.append(time.monotonic())
            delivered.set()

        self.pad.ctrl.send.side_effect = send
        feedback.worker.start()
        try:
            started = time.monotonic()
            inbox.on_output(output(right=(5,)))
            self.assertTrue(delivered.wait(2))
        finally:
            feedback.worker.close()
        feedback.worker.check()
        self.assertGreaterEqual(times[0] - started, RIGHT_DELAY - 1e-6)
        self.assertEqual(self.edges(), [(2, 0, 0, 0)])

    def test_shutdown_abandons_a_pending_r2_timer(self):
        # Freeze the inbox clock while the worker waits on the real event.
        delivered = threading.Event()
        self.pad.ctrl.send.side_effect = lambda *a, **kw: delivered.set()
        feedback = LegacyFeedback(self.pad, self.inbox)
        feedback.worker.start()
        try:
            self.inbox.on_output(output(right=(1, 20, 45)))
            self.inbox.on_output(output(left=(1, 30, 50)))
            self.assertTrue(delivered.wait(2))
        finally:
            feedback.worker.close()
        feedback.worker.check()
        self.assertEqual(self.edges(), [(1, 1, 30, 50)])

    def test_pressure_keeps_the_release_before_rearming_and_ignores_unknown(self):
        self.inbox.on_output(output(left=(1, 23, 45)))
        for i in range(4096):
            self.inbox.on_output(output(right=(1, 12, 55) if i % 2 else (5,)))
            if i == 4011:
                # The worker may wake during overload while R2 is still pending.
                self.feedback.step()
        for i in range(100):
            self.inbox.on_output(output(left=(0xff, i), right=(0xff, i)))
        self.now += RIGHT_DELAY
        self.feedback.step()
        self.assertEqual(self.inbox.peak_edges, MAX_EDGES)
        self.assertGreater(self.inbox.dropped_edges, 4000)
        self.assertEqual(self.edges(), [(1, 1, 23, 45), (2, 0, 0, 0), (2, 1, 12, 55)])

    def test_pcm_is_bounded_and_expires_without_a_new_sample(self):
        for i in range(120):
            self.inbox.on_haptics(bytes([i]) * 8, ())
        self.assertEqual(self.inbox.peak_audio, 8)
        self.assertEqual(self.inbox.dropped_audio, 119)
        self.now += MAX_LATENCY + 0.001
        self.feedback.step()
        self.audio.update.assert_not_called()
        self.assertEqual(self.inbox.meter_blocks(), [])
        self.rumble.assert_called_once_with(self.pad.ctrl, 0, 0, wait=0.0)

    def test_legacy_reconnect_reapplies_only_final_triggers_and_releases_old_levels(self):
        self.inbox.on_output(output(motors=(20, 50)))
        self.inbox.on_output(output(left=(1, 23, 45), right=(1, 9, 8)))
        self.feedback.step()
        self.pad.ctrl = None
        self.inbox.disconnect()
        self.inbox.on_output(output(right=(1, 40, 20)))
        self.feedback.step()
        self.inbox.on_output(output(right=(1, 30, 55)))
        self.inbox.on_output(output(right=(5,)))
        self.pad.generation += 1
        self.pad.ctrl = Mock()
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 1, 23, 45), (2, 0, 0, 0)])
        self.rumble.assert_called_with(self.pad.ctrl, 0, 0, wait=0.0)
        self.now += RIGHT_DELAY
        self.feedback.step()
        self.assertEqual(len(self.edges()), 2)

    def test_slow_dsp_cannot_revive_expired_pcm_or_superseded_hid(self):
        def slow(block):
            self.now += MAX_LATENCY + 0.001
            self.inbox.on_output(output(motors=(0, 0)))
            self.inbox.on_haptics(bytes([77]) * 8, ())
            return 77, 95

        self.inbox.on_output(output(motors=(120, 30)))
        self.inbox.on_haptics(bytes(8), ())
        self.audio.update.side_effect = slow
        self.feedback.step()
        self.rumble.assert_called_once_with(self.pad.ctrl, 0, 0, wait=0.0)
        self.audio.update.side_effect = None
        self.feedback.step()
        self.audio.update.assert_called_with(bytes([77]) * 8)
        self.rumble.assert_called_with(self.pad.ctrl, 64, 80, wait=0.0)

    def test_motor_release_during_trigger_write_supersedes_the_pending_level(self):
        def release(payload, wait):
            self.inbox.on_output(output(motors=(0, 0)))

        self.pad.ctrl.send.side_effect = release
        self.inbox.on_output(output(motors=(150, 100)))
        self.inbox.on_output(output(left=(1,)))
        self.feedback.step()
        self.rumble.assert_called_once_with(self.pad.ctrl, 0, 0, wait=0.0)

    def test_device_loss_or_cancellation_during_a_write_cancels_the_batch(self):
        for stop in (True, False):
            with self.subTest(stop=stop):
                def retire(payload, wait):
                    if stop:
                        self.feedback.worker.cancelled.set()
                    else:
                        self.pad.generation += 1

                self.pad.ctrl = Mock()
                self.pad.ctrl.send.side_effect = retire
                self.inbox = Inbox()
                self.feedback = LegacyFeedback(self.pad, self.inbox)
                self.inbox.on_output(output(left=(1,), right=(1,)))
                self.inbox.on_output(output(motors=(99, 50)))
                self.feedback.step()
                self.pad.ctrl.send.assert_called_once()
                self.rumble.assert_not_called()


if __name__ == "__main__":
    unittest.main()
