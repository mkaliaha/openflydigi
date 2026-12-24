#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""DualSense lifecycle tests with fake handles, clocks and local notifications."""
from contextlib import ExitStack, closing, contextmanager, nullcontext
import fcntl
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import ds5, ds5_apex6, ds5_session, dsmode, identity, registry, relay, usbip
from flydigi.domain.devices import Operation, support
from flydigi.ds5_usbip import EP_HID_IN, EP_HID_OUT
from flydigi.drivers.access import observation
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from flydigi.mock.pad import FakePad
from flydigi.runtime import controller_relay, legacy_relay, relay_client, relay_nodes, relay_proxy, usbip_relay
from flydigi.runtime.legacy_relay import LegacyInput, input_link
from flydigi.runtime.legacy_feedback import Inbox, LegacyFeedback, MAX_EDGES, MAX_LATENCY, RIGHT_DELAY, space_station
from flydigi.runtime.relay_client import FeedbackPort
from flydigi.runtime.relay_protocol import MaskedHandles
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
                with closing(input_link(args, registry.key(row), None, None, lambda _: None)) as pad:
                    self.assertTrue(pad.open()[0])
                    self.assertTrue(pad.connected)
                    self.assertIs(pad.ctrl, None if dump else ctrl)
                    inbox = Inbox()
                    inbox.on_output(output(motors=(44, 2)))
                    inbox.on_output(output(left=(1, 22, 44)))
                    LegacyFeedback(pad, inbox).step()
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
    def test_mask_replacement_retires_duplicates_and_rechecks_identity(self):
        pad, nodes = FakePad(), relay_client.Nodes()
        link = relay.PadLink(nodes=nodes, pad="uid:" + pad.uid, want_motion=False)
        with ExitStack() as stack, patch.object(relay.evdev, "usb_device_of_hidraw", return_value="usb"), \
                patch.object(relay.evdev.Reader, "belongs_to", return_value=True), \
                patch.object(relay.evdev.Reader, "resync"), \
                patch.object(identity, "require", return_value=identity.require(pad)), \
                patch.object(identity, "read_uid", return_value=pad.uid) as uid:
            stack.callback(nodes.replace, [])
            stack.callback(link.close, restore=False)
            gamepad = stack.enter_context(tempfile.NamedTemporaryFile())

            def replace():
                hid = stack.enter_context(tempfile.NamedTemporaryFile())
                nodes.replace([os.dup(hid.fileno()), os.dup(gamepad.fileno()), os.dup(hid.fileno())])
                return hid.name

            replace()
            self.assertEqual(link.open(), (True, None))
            reader, ctrl = link.reader, link.ctrl
            # The input node remains valid while the proxy replaces hidraw.
            nodes.replace([])
            replace()
            self.assertTrue(link.poll())
            self.assertFalse(link.connected)
            self.assertIsNone(reader.fd)
            self.assertIsNone(ctrl.fd)
            uid.return_value = "ab" * 13
            self.assertFalse(link.poll())
            self.assertFalse(link.connected)
            uid.return_value = pad.uid
            expected = replace()
            self.assertTrue(link.poll())
            self.assertEqual(link.ctrl.path, expected)

    def test_attachment_snapshots_held_buttons_before_first_report(self):
        evdev = relay.evdev

        def held_a(fd, request, buf, mutable):
            if request & 255 == 0x18:  # EVIOCGKEY
                buf[evdev.BTN_SOUTH // 8] |= 1 << (evdev.BTN_SOUTH % 8)
            else:
                raise OSError("no axes")

        for link in (relay.PadLink(want_ctrl=False), ds5_apex6.InputLink("uid:" + "ab" * 16)):
            link.path = "mock"
            with self.subTest(link=type(link)), patch.object(evdev.fcntl, "ioctl", held_a), \
                    patch.object(evdev.select, "select", return_value=([], [], [])), \
                    evdev.Reader(os.devnull) as reader, \
                    patch.object(link, "_open_reader", return_value=(reader, "mock", None)):
                self.assertEqual(link.open(), (True, None))
                state = relay.build_state(link.reader, ds5.InputState())
                self.assertTrue(state.buttons0 & ds5.CROSS)
                link.close()

    def test_lost_reader_during_snapshot_is_closed_and_retried(self):
        link = relay.PadLink(want_ctrl=False)
        reader = Mock()
        reader.resync.side_effect = OSError("unplugged")
        with patch.object(link, "_open_reader", return_value=(reader, "mock", None)):
            self.assertEqual(link.open(), (False, "unplugged"))
        reader.close.assert_called_once()
        self.assertFalse(link.connected)

    def test_interrupted_publication_cannot_leak_an_input_reader(self):
        for failure in (KeyboardInterrupt(), RuntimeError("publish")):
            reader, stream = Mock(), Mock()
            link = relay.PadLink(identified=Mock(side_effect=failure))
            link.entry, link.uid, link.usb_root = {}, "9a" * 13, "stub"
            with patch.object(link, "_open_reader", return_value=(reader, "mock", None)), \
                    patch.object(link, "_legacy_handle", return_value=stream), \
                    patch.object(relay.evdev, "usb_device_of_hidraw", return_value="stub"):
                with self.assertRaises(type(failure)):
                    link.open()
                reader.close.assert_called_once()
                stream.close.assert_called_once()

    def test_feedback_drains_cannot_consume_motion_or_battery(self):
        # hidraw broadcasts to each open file description. A send drains its
        # own copy of both messages, even when it waits for no reply.
        nodes = relay_client.Nodes()
        link = relay.PadLink(nodes=nodes, pad="uid:" + "12" * 13)
        with ExitStack() as stack:
            peers, handles = [], {}
            for index in (0, 2):
                client, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                stack.enter_context(client)
                peers.append(stack.enter_context(peer))
                client.setblocking(False)
                handles[index] = client.fileno()
            stack.callback(link.close, restore=False)
            with patch.object(nodes, "_current", return_value=MaskedHandles(handles[0], -1, handles[2])), \
                    patch.object(nodes, "_get", side_effect=lambda fd: (fd, os.devnull)), \
                    patch.object(relay.evdev, "usb_device_of_hidraw", return_value="usb"), \
                    patch.object(link, "_open_reader", return_value=(Mock(), "mock", None)), \
                    patch.object(relay, "verify_handle"), patch.object(relay.motion, "enable", return_value=True):
                self.assertEqual(link.open(), (True, None))
            for peer in peers:
                os.write(peer.fileno(), b"\x04\x5a\xa5\xef" + bytes(60))
                os.write(peer.fileno(), b"\x04\x5a\xa5\x01" + bytes(8) + b"\x03\0")
            relay.effects.rumble(link.ctrl, 1, 2, wait=0.0)
            self.assertEqual(link.read_motion(), ("motion", [0] * 3, [0] * 3))
            self.assertEqual(link.read_motion()[1]["battery_level"], 3)
            self.assertIsNone(link.read_motion())

    def test_battery_poll_skips_busy_feedback_and_detects_disconnect(self):
        link = relay.PadLink()
        ctrl = link.ctrl = Mock()
        link.motion_on = True
        ctrl.claim.side_effect = [relay.DeviceBusy("writer active"), nullcontext(), nullcontext()]
        link.request_info()
        ctrl.claim.assert_called_once_with(timeout=0)
        ctrl.send.assert_not_called()
        self.assertFalse(link.broken)
        link.request_info()
        ctrl.send.assert_called_once_with(ANY, wait=0.0)
        self.assertEqual(ctrl.send.call_args.args[0][3], relay.motion.CMD_GET_INFO)
        ctrl.send.side_effect = OSError("disconnected")
        link.request_info()
        self.assertTrue(link.broken)

    def test_changed_receiver_peer_or_busy_claim_skips_all_restore_writes(self):
        for busy in (False, True):
            ctrl = FakePad()
            ctrl.close = Mock()
            link = relay.PadLink()
            link.ctrl, link.uid = ctrl, ctrl.uid
            link._motion_requested = True
            if busy:
                ctrl.claim = Mock(side_effect=relay.DeviceBusy("claim failed"))
            else:
                ctrl.uid = "ab" * 13
            with self.subTest(busy=busy), patch.object(relay.motion, "disable") as disable, \
                    patch.object(relay.effects, "rumble") as rumble, \
                    patch.object(relay.effects, "reset_triggers") as reset:
                link.close()
                disable.assert_not_called()
                rumble.assert_not_called()
                reset.assert_not_called()
                ctrl.close.assert_called_once()
                if busy:
                    ctrl.claim.assert_called_once_with(timeout=0)

    def test_closed_log_cannot_skip_cleanup_of_other_outputs(self):
        link = relay.PadLink(log=Mock(side_effect=BrokenPipeError))
        link._motion_requested = True
        ctrl = link.ctrl = FakePad()
        ctrl.close = Mock()
        link.uid = ctrl.uid
        with patch.object(relay.motion, "disable", return_value=False), \
                patch.object(relay.effects, "rumble") as rumble, \
                patch.object(relay.effects, "reset_triggers") as reset:
            link.close()
        rumble.assert_called_once_with(ctrl, 0, 0, wait=0.0)
        reset.assert_called_once_with(ctrl)
        ctrl.close.assert_called_once()

    def test_motion_enable_needs_cleanup_even_without_an_ack(self):
        for failure in (None, KeyboardInterrupt()):
            reader, ctrl = Mock(), FakePad()
            ctrl.close = Mock()
            link = relay.PadLink()
            link.uid = ctrl.uid
            with patch.object(link, "_open_reader", return_value=(reader, "mock", None)), \
                    patch.object(relay.evdev, "usb_device_of_hidraw", return_value=None), \
                    patch.object(link, "_legacy_handle", side_effect=[Mock(), ctrl]), \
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
    def test_parked_input_respects_each_urb_length(self):
        server = usbip.Server(usbip.Device())
        host, stream = socket.socketpair()
        with host, stream:
            server.attach(stream, 0)
            host.settimeout(1)
            report = bytes(range(64))
            for complete, key in ((server.complete, 42), (server.complete_one, EP_HID_IN)):
                for length in (0, 1, 16, 64, 128):
                    with self.subTest(method=complete.__name__, length=length):
                        server._dispatch(42, EP_HID_IN, usbip.DIR_IN, length, b"", b"", None)
                        self.assertTrue(complete(key, report))
                        expected = report[:length]
                        header = usbip._read_exactly(host, 48)
                        status, actual = struct.unpack_from(">ii", header, 20)
                        payload = usbip._read_exactly(host, actual)
                        self.assertEqual((status, actual, payload), (0, len(expected), expected))
                        self.assertFalse(complete(key, report))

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
                feedback.on_audio(bytes(8), feedback.clock())
                retire = feedback.worker.cancelled.set if stop else lambda: feedback.set_connected(False)
                session.feed.side_effect = lambda *args, **kwargs: retire()
                feedback.step()
                session.tick.assert_not_called()

    def test_native_stop_during_start_restores_output(self):
        handle, session = Mock(), Mock()
        feedback = ds5_apex6.Feedback("ae" * 16, open_pad=lambda _: handle)
        feedback.set_connected(True, "fake")
        session.start.side_effect = feedback.worker.cancelled.set
        session.info = {"haptic_grip": True, "trigger_haptic": True}
        with patch.object(ds5_apex6, "DualSenseSession", return_value=session):
            feedback.step()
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


class ControlTests(unittest.TestCase):
    def test_client_claim_retries_a_transient_status_probe_but_excludes_an_owner(self):
        selector = "uid:" + "12" * 13
        with tempfile.TemporaryDirectory() as root, patch.object(ds5_session, "_directory", return_value=Path(root)), \
                ds5_session.endpoint(selector, ".client").open("w+") as reader:
            fcntl.flock(reader, fcntl.LOCK_SH)
            options = dict(route=ds5_session.LEGACY)
            with patch.object(time, "sleep", side_effect=lambda _: fcntl.flock(reader, fcntl.LOCK_UN)) as retry, \
                    ds5_session.controller(selector, **options):
                retry.assert_called_once()
                with self.assertRaises(BlockingIOError), ds5_session.controller(selector, **options):
                    self.fail("overlapping owner")

class ProxyTests(unittest.TestCase):
    selector = "uid:" + "ab" * 13

    def test_stopped_child_cannot_hold_the_proxy_open(self):
        from flydigi.cli import ds5_usbip
        with patch.object(ds5_usbip, "serve", return_value=0) as serve, \
                patch.object(ds5_usbip.subprocess, "Popen") as start:
            self.assertEqual(ds5_usbip.main(["--device", self.selector]), 0)
            child = start.return_value
            timeout = subprocess.TimeoutExpired("controller", 1)
            child.wait.side_effect = [timeout, timeout, -9]
            with serve.call_args.kwargs["launch"](self.selector):
                pass
            child.terminate.assert_called_once()
            child.kill.assert_called_once()
            self.assertEqual(child.wait.call_count, 3)
            waits = sum(c.kwargs["timeout"] for c in child.wait.call_args_list)
            self.assertLess(usbip_relay.CLIENT_GRACE + waits, dsmode.STOP_GRACE)

    def test_proxy_only_rejects_controller_settings_before_attachment(self):
        from flydigi.cli import ds5_usbip
        with patch.object(ds5_usbip, "serve") as serve, patch("sys.stderr"):
            for options in (["--verify"], ["--motors"], ["--gain", "1.0"], ["--gyro-scale=-2"]):
                with self.subTest(options=options):
                    self.assertEqual(ds5_usbip.main(["--proxy-only", *options]), 2)
            serve.assert_not_called()

    def test_default_launcher_pins_the_child_and_keeps_masking_in_the_proxy(self):
        from flydigi.cli import ds5_usbip
        for route, uid in ((ds5_session.LEGACY, self.selector), (ds5_session.APEX6, "uid:" + "12" * 16)):
            with self.subTest(route=route.code), patch.object(ds5_usbip, "serve") as serve, \
                    patch.object(ds5_usbip.subprocess, "Popen") as start, patch.object(ds5_usbip, "attach") as attach:
                serve.return_value = attach.return_value = 0
                self.assertEqual(ds5_usbip.main(["--proxy-only", "--device", uid]), 0)
                self.assertIsNone(serve.call_args.kwargs["launch"])
                self.assertIs(serve.call_args.kwargs["route"], route)
                options = ["--motors", "--gain", "2", "--no-motion", "--verify", "--gyro-scale=-2"]
                argv = ["--device=Desk", *options, "--hide-physical", "--desktop-log", *route.arguments]
                self.assertEqual(ds5_usbip.main(argv), 0)
                with serve.call_args.kwargs["launch"](uid):
                    cmd, = start.call_args.args
                    self.assertEqual(cmd, [dsmode.RELAY, "--attach", "--device", uid,
                                           *route.arguments, *options, "--desktop-log"])
                    self.assertEqual(ds5_usbip.main(cmd[1:]), 0)
                    args, selected = attach.call_args.args
                    self.assertIs(selected, route)
                    self.assertEqual((args.device, args.motors, args.gain), (uid, True, 2.0))
                self.assertEqual(serve.call_count, 2)
                start.return_value.wait.assert_called_once()

    @contextmanager
    def proxy(self, masked=False, launch=None, scan_gate=None):
        args = SimpleNamespace(device=self.selector, desktop_log=False, motors=False, hide_physical=masked)
        host, stream = socket.socketpair()
        host.settimeout(3)
        mask = self.mask = Mock()
        opened = threading.Event()
        stopped = threading.Event()
        failure = []
        poll = usbip_relay._poll

        def serve():
            try:
                usbip_relay.serve(args, lambda _: None, route=ds5_session.LEGACY, launch=launch)
            except BaseException as exc:
                failure.append(exc)
            finally:
                stopped.set()

        def run(server, wake_fd, port, *args):
            self.devid = server.devid
            self.port = port
            opened.set()
            poll(server, wake.fd, port, *args)

        def prepare(stack):
            if scan_gate is not None:
                self.assertTrue(scan_gate.wait(3))
            fds = [stack.enter_context(tempfile.TemporaryFile()).fileno() for _ in range(3)]
            for fd in fds:
                os.set_blocking(fd, False)
            return MaskedHandles(*fds), {"model": "Desk"}

        with host, stream, Wakeup() as wake, tempfile.TemporaryDirectory() as root, \
                patch.object(ds5_session, "_directory", return_value=Path(root)), \
                patch.object(dsmode.privilege, "attachment", return_value=nullcontext((stream, 3, None))) as attach, \
                patch.object(dsmode.pad_mask, "PhysicalMask", return_value=mask), \
                patch.object(relay_nodes.MaskedPad, "_open", side_effect=prepare), \
                patch.object(usbip_relay, "_poll", side_effect=run):
            self.host = host
            self.path = ds5_session.endpoint(self.selector, ".usb")
            mask.hide.side_effect = lambda _: mask.changed(masked=True)
            owner = threading.Thread(target=serve)
            owner.start()
            try:
                self.assertTrue(opened.wait(2), failure)
                self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
                if masked and scan_gate is None:
                    deadline = time.monotonic() + 2
                    while not self.port._nodes:
                        self.assertLess(time.monotonic(), deadline, failure)
                        time.sleep(.002)
                yield wake
            finally:
                if scan_gate is not None:
                    scan_gate.set()
                wake.notify()
                self.assertTrue(stopped.wait(3))
                owner.join()
                if failure:
                    raise failure[0]
            self.assertFalse(self.path.exists())
            self.assertFalse(ds5_session.current(self.selector))
            attach.assert_called_once()
            if masked:
                mask.hide.assert_called_once()
                self.assertTrue(mask.restore.called)

    def transfer(self, seq, ep, data=b"", iso=b""):
        direction = usbip.DIR_OUT if data else usbip.DIR_IN
        self.host.sendall(struct.pack(">6I4i8x", usbip.CMD_SUBMIT, seq, self.devid, direction, ep,
                                     0, len(data) or 64, 0, len(iso) // 16 or -1, 0) + data + iso)
        size = 48 + (len(iso) if data else 64)
        reply = self.host.recv(size, socket.MSG_WAITALL)
        self.assertEqual(len(reply), size)
        self.assertEqual(struct.unpack_from(">III", reply), (usbip.RET_SUBMIT, seq, self.devid))
        return reply[48:]

    def wait_client(self, pid):
        until = time.monotonic() + 2
        while ds5_session.current(self.selector).get("client_pid", 0) != pid:
            self.assertLess(time.monotonic(), until)
            time.sleep(.002)

    def test_masked_proxy_serves_input_and_accepts_a_client_during_first_scan(self):
        scan = threading.Event()
        with self.proxy(masked=True, scan_gate=scan), relay_client.connect(self.selector) as client:
            self.assertEqual(self.transfer(1, EP_HID_IN), ds5.InputState().pack())
            self.mask.hide.assert_not_called()
            with self.assertRaises(registry.DeviceNotFound):
                client.nodes.begin_open()
            scan.set()
            client._peer.settimeout(2)
            self.assertEqual(relay_client._receive(client._peer, client.nodes), b"M")
            self.assertTrue(client.nodes.changed)
            self.assertEqual(len(client.nodes._fds.descriptors()), 3)

    def test_stop_keeps_mask_and_uuid_through_independent_controller_cleanup(self):
        with self.proxy(masked=True) as wake, relay_client.connect(self.selector) as client:
            self.wait_client(os.getpid())
            wake.notify()
            client._peer.settimeout(1)
            self.assertEqual(client._peer.recv(64), b"")
            # A cooperative client closes its socket last, after pad reset.
            hangup = select.poll()
            hangup.register(client._peer, select.POLLHUP)
            self.assertFalse(hangup.poll(20))
            self.assertTrue(ds5_session.current(self.selector)["masked"])
            self.mask.restore.assert_not_called()
            self.assertTrue(self.port.draining)
            self.assertIsNotNone(self.port.peer)

    def test_unread_input_from_a_closed_client_cannot_block_a_replacement(self):
        server, wake, listener = Mock(), object(), Mock()
        port = relay_proxy.ControllerPort()
        with ExitStack() as stack:
            peer, old = socket.socketpair(type=socket.SOCK_SEQPACKET)
            stack.enter_context(peer)
            port.peer = peer
            with old:
                state = ds5.InputState()
                state.lx = 250
                old.send(state.pack())
            replacement, new = socket.socketpair(type=socket.SOCK_SEQPACKET)
            stack.enter_context(replacement)
            stack.enter_context(new)
            listener.accept.return_value = (replacement, None)
            ready = [([peer, listener], [], []), ([wake], [], [])]
            with patch.object(select, "select", side_effect=ready):
                usbip_relay._poll(server, wake, port, listener, None, Mock(), Mock())
            self.assertIs(port.peer, replacement)
            self.assertEqual(server.complete_one.call_args.args[1][1], 128)

    def test_queued_stick_release_supersedes_motion_and_waits_for_a_host_read(self):
        server, wake = Mock(), object()
        server.complete_one.side_effect = [False, True]
        port = relay_proxy.ControllerPort()
        peer, client = socket.socketpair(type=socket.SOCK_SEQPACKET)
        with peer, client:
            port.peer = peer
            state = ds5.InputState()
            state.ly = 210
            for state.lx in (244, 225, 166, 128):
                client.send(state.pack())
            ready = [([peer], [], []), ([], [], []), ([wake], [], [])]
            with patch.object(select, "select", side_effect=ready), \
                    patch.object(time, "monotonic", side_effect=(i * .002 for i in range(20))):
                usbip_relay._poll(server, wake, port, Mock(), None, Mock(), Mock())
        self.assertEqual([call.args[1][1:3] for call in server.complete_one.call_args_list],
                         [bytes([128, 210])] * 2)

    def test_sensor_clock_survives_timeout_detach_restart_and_wrap(self):
        server, wake = Mock(), object()
        port = relay_proxy.ControllerPort()
        first, second = Mock(), Mock()
        state = ds5.InputState()
        state.gyro[0] = 123

        def sample(ticks):
            state.sensor_timestamp = ticks
            return state.pack()

        first.recv.side_effect = [sample(0xfffffff0), BlockingIOError(), sample(8), BlockingIOError(), b""]
        second.recv.side_effect = [sample(0), BlockingIOError(), sample(188), BlockingIOError()]
        listener_mock = Mock()
        listener_mock.accept.side_effect = [(first, None), (second, None)]
        ready = [[listener_mock], [first], [], [first], [first, listener_mock], [second], [second], [wake]]
        with patch.object(select, "select", side_effect=[(fds, [], []) for fds in ready]), \
                patch.object(time, "monotonic", side_effect=range(100)), \
                patch.object(usbip_relay, "_peer_closed", side_effect=[False, False, True, False, False]), \
                patch.object(relay_proxy, "peer_pid", return_value=42):
            usbip_relay._poll(server, wake, port, listener_mock, None, Mock(), Mock())
        frames = [call.args[1] for call in server.complete_one.call_args_list]
        self.assertEqual([frame[16] for frame in frames], [0, 123, 0, 123, 0, 123, 123])
        self.assertEqual([struct.unpack_from("<I", frame, 28)[0] for frame in frames],
                         [0, 0, 0, 24, 24, 24, 212])

    def test_backpressure_does_not_count_a_dropped_input_as_sent(self):
        peer = Mock()
        client = relay_client.Client(peer, self.selector, Mock(), None, meter=False)
        peer.send.side_effect = [BlockingIOError(), 64]
        self.assertFalse(client.send_input(bytes(64)))
        self.assertTrue(client.send_input(bytes(64)))

    def test_external_client_crash_then_new_client_keeps_one_usb_device_and_mask(self):
        # This process deliberately has no OpenFlydigi imports, registry or driver.
        script = """
import os, socket, sys, time
peer = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
peer.settimeout(3)
peer.connect(sys.argv[1])
hello, fds, _, _ = socket.recv_fds(peer, 64, 4)
assert hello == b'DS5/1 masked' and len(fds) == 3
assert not os.get_blocking(fds[2])
os.set_blocking(fds[2], True)
print(os.fstat(fds[0]).st_ino, flush=True)
hid = peer.recv(256)
assert hid[:1] == b'H' and hid[9:] == bytes.fromhex(sys.argv[2])
assert 0 < int.from_bytes(hid[1:9], 'little') <= time.monotonic_ns()
audio = peer.recv(256)
assert audio[:1] == b'A' and audio[9:] == bytes(range(8))
frame = bytearray(64)
frame[0], frame[1], frame[7] = 1, 202, 99
while True:
    peer.send(frame)
    time.sleep(.004)
"""
        report = output(motors=(80, 55))
        with self.proxy(masked=True):
            self.assertEqual(self.transfer(1, EP_HID_IN), ds5.InputState().pack())
            with subprocess.Popen([sys.executable, "-IS", "-c", script, str(self.path), report.hex()],
                                  stdout=subprocess.PIPE) as child:
                try:
                    self.assertTrue(select.select([child.stdout], [], [], 2)[0])
                    inode = int(child.stdout.readline())
                    self.wait_client(child.pid)
                    with self.assertRaisesRegex(ValueError, "already attached"), relay_client.connect(self.selector):
                        self.fail("simultaneous ownership")
                    self.transfer(2, EP_HID_OUT, report)
                    self.transfer(3, 1, b"padding!" + bytes(range(8)), struct.pack(">IIIi", 8, 8, 0, -18))
                    for seq in range(4, 15):
                        held = self.transfer(seq, EP_HID_IN)
                        if held[1] == 202:
                            break
                    self.assertEqual(held[1], 202)
                    self.assertNotEqual(held[7], 99)
                finally:
                    child.kill()
                    child.wait(timeout=2)
            self.wait_client(0)
            released = self.transfer(15, EP_HID_IN)
            self.assertEqual(released[1], 128)
            self.assertEqual(released[53:55], b"\x2a\x0c")
            self.assertEqual(released[7], held[7] + 1)
            self.transfer(16, EP_HID_OUT, report)
            sink = Mock()
            delivered = threading.Event()
            sink.on_output.side_effect = lambda *_: delivered.set()
            with relay_client.connect(self.selector.upper()) as client, client.receive(sink):
                self.assertEqual(client.selector, self.selector)
                self.wait_client(os.getpid())
                self.assertEqual(os.fstat(client.nodes._fds[0]).st_ino, inode)
                self.assertFalse(os.get_blocking(client.nodes._fds[2]))
                self.transfer(17, EP_HID_OUT, output(right=(5,)))
                self.assertTrue(delivered.wait(1))
                sink.on_output.assert_called_once_with(output(right=(5,)), ANY)
                self.assertTrue(ds5_session.current(self.selector)["masked"])
                self.mask.restore.assert_not_called()
            self.wait_client(0)
            idle = self.transfer(18, EP_HID_IN)
            self.assertEqual(idle[7], released[7] + 1)
            self.assertEqual(idle[53:55], b"\x2a\x0c")

    def test_failed_launch_and_bad_client_leave_proxy_available(self):
        launch = Mock(side_effect=OSError("cannot launch controller"))
        with self.proxy(launch=launch):
            launch.assert_called_once_with(self.selector)
            self.assertIn("cannot launch controller", ds5_session.current(self.selector)["controller_error"])
            with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
                peer.settimeout(2)
                peer.connect(str(self.path))
                self.assertEqual(peer.recv(64), b"DS5/1")
                peer.send(bytes(65))
                self.assertEqual(peer.recv(64), b"")
            with relay_client.connect(self.selector) as client:
                self.assertIsNone(client.nodes)
                self.wait_client(os.getpid())
                self.assertFalse(ds5_session.current(self.selector).get("controller_error"))
                self.assertEqual(self.transfer(1, EP_HID_IN)[1], 128)
                self.assertFalse(ds5_session.current(self.selector).get("restartable"))

    def test_masked_client_keeps_ownership_until_cleanup_after_backpressure(self):
        # A stopped receiver must not look like a crashed process. It still
        # has both the gamepad handles and queued commands to read on resume.
        with self.proxy(masked=True), ExitStack() as client:
            peer = client.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
            peer.settimeout(2)
            peer.connect(str(self.path))
            _, handles, _, _ = socket.recv_fds(peer, 64, 4)
            for fd in handles:
                client.callback(os.close, fd)
            self.wait_client(os.getpid())
            fcntl.flock(handles[0], fcntl.LOCK_EX)
            self.port.peer.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            blocked = select.poll()
            blocked.register(peer, select.POLLRDHUP)
            for seq in range(1, 101):
                self.transfer(seq, EP_HID_OUT, output(motors=(80, 55)))
                if blocked.poll(0):
                    break
            else:
                self.fail("proxy never signalled EOF")
            # An input still in flight cannot reactivate the held button.
            with self.assertRaisesRegex(ValueError, "already attached"):
                with relay_client.connect(self.selector):
                    self.fail("masked handles handed over before cleanup")
            frame = bytearray(ds5.InputState().pack())
            frame[1] = 202
            peer.send(frame)
            self.assertEqual(self.transfer(101, EP_HID_IN)[1], 128)
            self.assertEqual(peer.recv(256)[:1], b"H")
            client.close()
            self.wait_client(0)
            with relay_client.connect(self.selector) as replacement:
                self.assertIsNotNone(replacement.nodes)

    def test_bad_input_ends_output_without_releasing_masked_handles(self):
        with self.proxy(masked=True):
            for packet in (b"", bytes(65)):
                with self.subTest(packet=packet), relay_client.connect(self.selector) as client:
                    client.send_input(packet)
                    self.assertTrue(select.select([client._peer], [], [], 1)[0])
                    self.assertEqual(client._peer.recv(64), b"")
                    with self.assertRaisesRegex(ValueError, "already attached"):
                        with relay_client.connect(self.selector):
                            self.fail("overlapping masked clients")
                self.wait_client(0)

    def test_stopping_receiver_does_not_release_the_client_slot(self):
        with self.proxy(masked=True):
            with relay_client.connect(self.selector) as client:
                with client.receive(Mock()):
                    self.wait_client(os.getpid())
                with self.assertRaisesRegex(ValueError, "already attached"):
                    with relay_client.connect(self.selector):
                        self.fail("controller record and masked descriptors are still owned")
            self.wait_client(0)

    def test_desktop_apply_relaunches_only_the_controller_on_the_same_masked_proxy(self):
        # Use the real CLI and process lifetime with the test's private socket directory.
        script = """
import sys
from pathlib import Path
from flydigi import ds5_session
from flydigi.cli import ds5_usbip
root = Path(sys.argv.pop(1))
ds5_session._directory = lambda: root
sys.exit(ds5_usbip.main())
"""
        with self.proxy(masked=True), ExitStack() as stack:
            log = self.path.with_suffix(".log")
            def host(_command, *args):
                return [sys.executable, "-B", "-c", script, str(self.path.parent), *args]

            def running(proc):
                stack.enter_context(proc)
                stack.callback(proc.terminate)
                until = time.monotonic() + 3
                while True:
                    session = ds5_session.current(self.selector)
                    if session.get("client_pid") == proc.pid and session.get("restartable"):
                        return session
                    self.assertTrue(proc.poll() is None and time.monotonic() < until, log.read_text())
                    time.sleep(.005)

            stack.enter_context(patch.object(dsmode.environment, "on_host", side_effect=host))
            stack.enter_context(patch.object(dsmode, "log_path", return_value=str(log)))
            with log.open("a") as out:
                first = subprocess.Popen(host(dsmode.RELAY, "--attach", "--device", self.selector, "--desktop-log"),
                                         stdout=out, stderr=subprocess.STDOUT)
            original = running(first)
            self.assertFalse(original["motors"])
            self.assertFalse(original["adjustable_triggers"])
            before = self.transfer(1, EP_HID_IN)
            second = dsmode.restart_controller(self.selector, first.pid, ds5_session.LEGACY,
                                               motors=True, fusion_triggers=False, adjustable_triggers=True)
            applied = running(second)
            self.assertTrue(applied["motors"])
            self.assertTrue(applied["adjustable_triggers"])
            self.assertEqual(original["pid"], applied["pid"])
            self.assertEqual(first.wait(timeout=2), 0)
            self.assertEqual(self.transfer(2, EP_HID_IN)[7], (before[7] + 1) & 255)
            self.mask.restore.assert_not_called()

    def test_bundled_cli_can_attach_twice_without_a_second_authorization(self):
        from flydigi.cli import ds5_usbip
        pad = Mock(motion_on=False, lock=threading.RLock(), generation=1, broken=False, drops=0)
        pad.open.return_value = True, None
        pad.poll.return_value = False
        pad.fds.return_value = []
        pad.reader.fileno.return_value = -1
        with self.proxy(), patch.object(relay, "PadLink", return_value=pad), \
                patch.object(relay, "build_state"), patch.object(ds5_usbip, "log"):
            for enabled in (False, True):
                def stop_after_input(*args):
                    self.wait_client(os.getpid())
                    state = ds5_session.current(self.selector)
                    self.assertFalse(state["restartable"])
                    self.assertEqual(state["motors"], enabled)
                    self.assertFalse(state.get("masked"))
                    raise KeyboardInterrupt

                argv = ["--attach", "--device", self.selector, "--no-motion"]
                with patch.object(relay_client.Client, "send_input", side_effect=stop_after_input) as send:
                    self.assertEqual(ds5_usbip.main(argv + (["--motors"] if enabled else [])), 0)
                    self.assertEqual(send.call_count, 1)
                self.wait_client(0)
                self.assertFalse(ds5_session.current(self.selector).get("restartable"))
            self.assertEqual(pad.close.call_count, 2)

    def test_incompatible_greeting_releases_the_slot_for_another_client(self):
        for masked in (False, True):
            with self.subTest(masked=masked), self.proxy(masked=masked):
                with patch.object(relay_proxy, "HELLO", b"unknown"), \
                        patch.object(relay_proxy, "MASKED", b"unknown masked"), \
                        self.assertRaisesRegex(ValueError, "Incompatible DualSense proxy"), \
                        relay_client.connect(self.selector):
                    self.fail("accepted an incompatible packet layout")
                with relay_client.connect(self.selector) as client:
                    self.assertEqual(client.nodes is not None, masked)

    def test_mask_requires_verified_controller_and_matching_input_before_hide(self):
        for cls, route in ((FakePad, ds5_session.LEGACY), (FakeApex6, ds5_session.APEX6)):
            with self.subTest(model=cls), tempfile.NamedTemporaryFile() as hid, tempfile.NamedTemporaryFile() as inp:
                pad = cls(path=hid.name)
                pad.fd = hid.fileno()
                row = EligibilityTests.discover(pad)
                selector = registry.key(row)
                mask = Mock()
                owner = relay_nodes.MaskedPad(selector, route, mask, Mock(), Mock())
                with patch.object(registry, "find", return_value=row), \
                        patch.object(registry, "open_pad", return_value=pad), \
                        patch.object(relay.evdev, "usb_device_of_hidraw", return_value="usb"), \
                        patch.object(relay.evdev, "find_device", return_value=(inp.name, "input")), \
                        patch.object(relay.evdev, "input_belongs_to", return_value=True) as matches:
                    try:
                        uid = pad.uid
                        pad.uid = "12" * (len(uid) // 2)
                        self.assertFalse(owner.refresh())
                        matches.assert_not_called()
                        pad.uid = uid
                        owner._next_try = 0
                        matches.side_effect = [True, False]
                        self.assertFalse(owner.refresh())
                        mask.hide.assert_not_called()
                        matches.side_effect = None
                        owner._next_try = 0
                        self.assertTrue(owner.refresh())
                        mask.hide.assert_called_once_with(pad.fd)
                        self.assertEqual(len(owner.fds), 4)
                    finally:
                        owner.close()
                    mask.restore.assert_called_once()

    def test_mask_lifetime_follows_physical_nodes_and_survives_restore_failure(self):
        mask = Mock()
        owner = relay_nodes.MaskedPad(self.selector, ds5_session.LEGACY, mask, Mock(), Mock())
        with ExitStack() as stack:
            read, write = os.pipe()
            stack.callback(os.close, read)
            handles = MaskedHandles(read, read, read)
            owner._open = Mock(side_effect=[registry.DeviceNotFound("missing input"),
                                            (handles, {}), (handles, {})])
            self.assertFalse(owner.refresh())
            mask.hide.assert_not_called()
            owner._next_try = 0
            self.assertTrue(owner.refresh())
            mask.hide.assert_called_once_with(read)
            os.close(write)
            self.assertTrue(owner.refresh())
            mask.restore.assert_called_once()
            self.assertEqual(owner.fds, [])
            owner._next_try = 0
            self.assertTrue(owner.refresh())
            self.assertEqual(mask.hide.call_count, 2)
            closed = Mock()
            owner.handles.callback(closed)
            mask.restore.side_effect = RuntimeError("mask cleanup")
            with self.assertRaisesRegex(RuntimeError, "mask cleanup"):
                owner.close()
            closed.assert_called_once()
            self.assertEqual(owner.fds, [])

    def test_mask_rejection_is_recoverable_only_if_the_open_pad_vanished(self):
        for gone in (False, True):
            with self.subTest(gone=gone), ExitStack() as stack:
                mask = Mock()
                owner = relay_nodes.MaskedPad(self.selector, ds5_session.LEGACY, mask, Mock(), Mock())
                read, write = os.pipe()
                stack.callback(os.close, read)
                closed = Mock()

                def opened(handles):
                    handles.callback(closed)
                    return MaskedHandles(read, read, read), {}

                owner._open = opened
                mask.hide.side_effect = dsmode.pad_mask.MaskRejected("mask failed")
                if gone:
                    os.close(write)
                    self.assertFalse(owner.refresh())
                else:
                    stack.callback(os.close, write)
                    with self.assertRaises(dsmode.pad_mask.MaskRejected):
                        owner.refresh()
                closed.assert_called_once()
                self.assertFalse(owner.fds)


class AudioTests(unittest.TestCase):
    def test_in_flight_usb_feedback_cannot_reach_a_replacement_client(self):
        proxy = relay_proxy.ControllerPort()
        replacement = Mock()

        def reattach():
            proxy.close()
            proxy.peer = replacement
            return 10_000_000_000

        with patch.object(time, "monotonic_ns", side_effect=reattach):
            proxy.peer = Mock()
            proxy.on_output(output(motors=(80, 55)))
            proxy.peer = Mock()
            proxy.on_haptics(bytes(8), [(0, 8, 0, 0)])
        replacement.send.assert_not_called()

    def test_delayed_hid_preserves_individual_usb_trigger_deadlines(self):
        proxy = relay_proxy.ControllerPort()
        proxy.peer = Mock()
        with patch.object(time, "monotonic_ns", side_effect=[10_000_000_000, 10_020_000_000]):
            proxy.on_output(output(right=(5,)))
            proxy.on_output(output(right=(2, 100, 170, 75)))
        now = 10.030
        inbox = Inbox(clock=lambda: now)
        peer = Mock()
        peer.recv.side_effect = [call.args[0] for call in proxy.peer.send.call_args_list] + [b""]
        client = relay_client.Client(peer, "unused", Mock(), None, meter=False)
        client.port.bind(inbox)
        client._receive()
        for now, expected in ((10.099, []), (10.101, [0]), (10.119, []), (10.121, [3])):
            self.assertEqual([cmd.mode for cmd in inbox.take_due(False)], expected)

    def test_audio_age_includes_socket_and_writer_delays_for_both_pads(self):
        proxy = relay_proxy.ControllerPort()
        proxy.peer = Mock()
        with patch.object(time, "monotonic_ns", return_value=10_000_000_000):
            proxy.on_haptics(b"padding!" + bytes(8), [(8, 8, 0, -18)])
        packet, = proxy.peer.send.call_args.args
        now = 10.035
        legacy = Inbox(clock=lambda: now)
        apex6 = ds5_apex6.Feedback("ab" * 16, clock=lambda: now)
        apex6.set_connected(True)
        apex6.accepting = True
        apex6.session_epoch = apex6.epoch
        apex6.session = Mock()
        for sink in (legacy, apex6):
            peer = Mock()
            peer.recv.side_effect = [packet, b""]
            client = relay_client.Client(peer, "unused", Mock(), None, meter=True)
            client.port.bind(sink)
            with patch.object(time, "monotonic", return_value=now):
                client._receive()
                self.assertEqual(client.port.meter_blocks(), [bytes(8)])
        self.assertEqual(apex6.queued_bytes, 8)
        now = 10.060
        self.assertIsNone(legacy.take_levels().audio)
        self.assertEqual(legacy.dropped_audio, 1)
        apex6.step()
        apex6.session.feed.assert_not_called()
        self.assertEqual(apex6.dropped_bytes, 8)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(quiet=True, dump=False, no_motion=True, haptics=False, motors=False,
                                    gain=1.0, gate=0, crossover=120, curve=1.0,
                                    experimental_apex6=False, verify=False, replace=None, desktop_log=False,
                                    adjustable_triggers=False)
        self.pad = Mock(motion_on=False, lock=threading.RLock(), generation=1, broken=False, nodes=None)
        self.pad.open.return_value = (True, None)
        self.pad.poll.return_value = False
        self.pad.fds.return_value = []
        self.pad.reader.fileno.return_value = -1
        for patcher in (patch.object(relay, "PadLink", return_value=self.pad), patch.object(relay, "build_state")):
            patcher.start()
            self.addCleanup(patcher.stop)

    @contextmanager
    def bundled_client(self, route):
        from flydigi.cli import ds5_usbip
        self.pad.reset_mock()
        self.pad.connected = True
        self.args.verify = True
        self.args.experimental_apex6 = route is ds5_session.APEX6
        self.args.fusion_triggers = False
        self.args.device = "uid:" + "ab" * (16 if self.args.experimental_apex6 else 13)
        client = Mock(nodes=None, port=FeedbackPort(), selector=self.args.device)
        client.receive.side_effect = lambda sink: nullcontext(client.port.bind(sink))
        client.gamepad_node.return_value = ("virtual", "DualSense")
        with patch.object(relay_client, "connect", return_value=nullcontext(client)), \
                patch.object(ds5_session, "controller", return_value=nullcontext(Mock())), \
                patch.object(ds5_apex6, "InputLink", return_value=self.pad), \
                patch.object(RelayWorker, "start") as start, patch.object(ds5_usbip, "log"):
            yield client, start, lambda: ds5_usbip.attach(self.args, route)
        self.pad.close.assert_called_once()

    def test_apex5_client_selects_the_renderer_before_receiving_game_output(self):
        from flydigi.storage import trigger_tuning
        for enabled, strength in ((False, 10), (True, 96)):
            self.args.adjustable_triggers = enabled
            with self.bundled_client(ds5_session.LEGACY) as (client, _, run), \
                    patch.object(controller_relay, "serve"), \
                    patch.object(trigger_tuning, "load", return_value=trigger_tuning.DEFAULTS) as read:
                run()
                self.assertEqual(read.call_count, int(enabled))
                inbox = client.receive.call_args.args[0]
                inbox.on_output(output(left=bytes.fromhex("21 ff 03 49 92 24 09")))
                self.assertEqual(inbox.take_due(False)[0].params[1], strength)
                inbox.on_output(output(left=(5,), flags=0))
                self.assertEqual(len(inbox.take_due(False)), 0 if enabled else 1)

    def test_failed_connection_prevents_both_physical_opens(self):
        for route in (ds5_session.LEGACY, ds5_session.APEX6):
            with self.subTest(route=route.code), self.bundled_client(route) as (client, start, run):
                client.check.side_effect = KeyboardInterrupt
                with self.assertRaises(KeyboardInterrupt):
                    run()
                self.pad.open.assert_not_called()
                start.assert_not_called()

    def test_early_input_and_failed_verification_preserve_report_deadlines(self):
        for route in (ds5_session.LEGACY, ds5_session.APEX6):
            for failure in ("open", "read"):
                with self.subTest(route=route.code, failure=failure), self.bundled_client(route) as (client, start, run):
                    now = 0.0
                    sent = []
                    reader = Mock()
                    reader.fileno.return_value = 25
                    reader.read.side_effect = OSError("unplugged")
                    client.send_input.side_effect = lambda data: sent.append(round(now, 6)) or True
                    self.pad.fds.return_value = [17]
                    self.pad.reader.fileno.return_value = 17
                    events = iter([0.0, .0039, None, 1.6, None, None])

                    def poll(watch, _write, _error, timeout):
                        nonlocal now
                        start.assert_called_once()
                        if len(sent) >= 5:
                            raise KeyboardInterrupt
                        at = next(events)
                        now = now + timeout if at is None else at
                        ready = [17] if at == .0039 else []
                        if 25 in watch:
                            ready.append(25)
                        return ready, [], []

                    with patch.object(time, "monotonic", lambda: now), patch.object(select, "select", poll), \
                            patch.object(relay.evdev, "Reader", return_value=reader,
                                         side_effect=PermissionError() if failure == "open" else None):
                        run()
                    self.assertEqual(sent, [0.0, .004, 1.6, 1.604, 1.608])
                    client.gamepad_node.assert_called_once()
                    self.pad.read_input.assert_called_once()
                    if failure == "read":
                        reader.close.assert_called_once()

    def test_alternate_renderer_reuses_input_reconnect_and_worker_cleanup(self):
        events = []
        sink = Mock(spec=relay_client.FeedbackSink)
        stop = threading.Event()

        def stopping():
            stop.set()
            client.port.on_output(output(left=(1, 50, 80)), time.monotonic())

        def closing_pad():
            events.append(("closed", worker.done.is_set()))
            client.port.on_audio(bytes(8), time.monotonic())

        worker = RelayWorker("test output", stop.wait, unblock=stopping)
        writer = SimpleNamespace(inbox=sink, worker=worker, connected=events.append, status=lambda: "alternate")
        renderer = Mock(return_value=writer)
        client = Mock(nodes=None, port=FeedbackPort())
        client.receive.side_effect = lambda target: nullcontext(client.port.bind(target))
        self.pad.close.side_effect = closing_pad

        def poll():
            if self.pad.poll.call_count == 3:
                raise KeyboardInterrupt
            self.pad.connected = self.pad.poll.call_count == 2
            client.port.on_output(output(motors=(10, 20)), time.monotonic())
            client.port.on_audio(bytes(8), time.monotonic())
            return True

        self.pad.poll.side_effect = poll
        with Wakeup() as client.wake:
            legacy_relay.run(self.args, lambda _: None, None, client, None, renderer=renderer)
        renderer.assert_called_once_with(self.pad, self.args, ANY)
        self.assertEqual(events, [False, True, ("closed", True)])
        self.assertEqual(client.send_input.call_count, 2)
        self.assertEqual(sink.on_audio.call_count, 2)
        self.assertEqual(sink.on_output.call_count, 2)

    def test_failed_writer_detaches_sink_before_waking_input(self):
        port = FeedbackPort()
        sink = Mock(spec=relay_client.FeedbackSink)
        port.bind(sink)
        worker = RelayWorker("test output", Mock(side_effect=RuntimeError("writer failed")))
        with Wakeup() as wake:
            client = SimpleNamespace(port=port, wake=wake)
            with self.assertRaisesRegex(RuntimeError, "writer failed"):
                with controller_relay.running_feedback(SimpleNamespace(worker=worker), client):
                    ready = select.select([wake.fd], [], [], 1)[0]
                    port.on_output(output(left=(1, 50, 80)), time.monotonic())
                    port.on_audio(bytes(8), time.monotonic())
            self.assertEqual(ready, [wake.fd])
        sink.on_output.assert_not_called()
        sink.on_audio.assert_not_called()

    def test_usb_motion_battery_release_and_status(self):
        self.pad.motion_on = True
        self.pad.motion_fd = 17
        self.pad.read_motion.side_effect = [
            ("motion", (1, 2, 3), (4, 5, 6)),
            ("info", dict(battery_level=3, charging=False, connect_type="wired"))]
        self.args.gyro_scale, self.args.accel_scale = 3, 5
        self.pad.drops, self.pad.connected, self.args.verify = 1, True, True
        inbox = Inbox()
        feedback = LegacyFeedback(self.pad, inbox)
        source = LegacyInput(self.pad, self.args, feedback)
        source.read([17])
        source.read([17])
        self.assertEqual(source.motion_frames, 1)
        self.assertEqual((source.state.gyro, source.state.accel), ([3, 6, 9], [20, 25, 30]))
        self.assertEqual(source.state.battery_charge, 6)
        self.pad.request_info.assert_called_once()
        port = FeedbackPort()
        port.bind(inbox)
        port.on_output(output(motors=(40, 90)), time.monotonic())
        self.pad.poll.return_value = True
        self.pad.connected = False
        source.poll()
        self.assertEqual(source.state.gyro, [0, 0, 0])
        self.assertEqual(source.state.pack()[53:55], b"\x06\x0c")
        self.assertEqual(inbox.take_levels().hid, (0, 0))
        port.haptic_urbs = 100
        publish = Mock()
        with patch.object(controller_relay.time, "monotonic", side_effect=[0, 10.1]):
            reports = controller_relay.Reports(source, port, None, Mock(), publish)
            reports.tick(10.099)
        publish.applied.assert_called_once_with("stats", dict(
            reports=0, evdev=0, motion=1, out=1, iso_urbs=100, pad=0, drops=1, loopback=0))

    def test_unwritable_counters_do_not_interrupt_reporting(self):
        with self.bundled_client(ds5_session.LEGACY) as (client, _, run):
            publish = Mock()
            publish.applied.side_effect = OSError("no space")
            ds5_session.controller.return_value = nullcontext(publish)
            now = 0.0

            def poll(*_):
                nonlocal now
                if client.send_input.call_count == 2:
                    raise KeyboardInterrupt
                now += 11.0
                return [], [], []

            with patch.object(time, "monotonic", lambda: now), patch.object(select, "select", poll), \
                    patch.object(relay.evdev, "Reader", side_effect=PermissionError()):
                run()
            self.assertEqual(publish.applied.call_count, 2)
            self.assertEqual(client.send_input.call_count, 2)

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
            usbip_relay.serve(self.args, lambda _: None, route=ds5_session.LEGACY)
        self.pad.open.assert_not_called()

    def test_usb_host_poll_and_feedback_failure_release_the_physical_pad(self):
        events = []
        self.pad.close.side_effect = lambda: events.append("release")

        def respond(data):
            if len(events) > 10:
                self.fail("feedback failure did not reach the input owner")
            self.assertEqual(len(data), 64)
            events.append("report")
            client.port.on_output(output(motors=(40, 80)), time.monotonic())
            return True

        def fail(ctrl, left, right, **kwargs):
            if (left, right) == (40, 80):
                events.append("feedback")
                raise relay.DeviceBusy("claim failed")

        client = Mock(nodes=None, port=FeedbackPort())
        stack = ExitStack()
        self.addCleanup(stack.close)
        client.wake = stack.enter_context(Wakeup())
        client.send_input.side_effect = respond
        client.receive.side_effect = lambda inbox: nullcontext(client.port.bind(inbox))
        with patch.object(relay.effects, "rumble", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "claim failed"):
                legacy_relay.run(self.args, lambda _: None, None, client, None, renderer=space_station)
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
        self.inbox = Inbox(clock=lambda: self.now)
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
        self.inbox.on_audio(bytes(8), self.now)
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
        self.inbox.on_audio(bytes(8), self.now)
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 0, 0, 0), (1, 1, 140, 10)])
        self.now = 1.0999
        self.inbox.on_audio(bytes(8), self.now)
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
        self.inbox.on_audio(bytes(8), self.now)
        self.feedback.step()
        self.now += 0.001
        self.inbox.on_audio(bytes([7])*8, self.now)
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
        self.inbox.on_audio(bytes(8), self.now)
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
        port = FeedbackPort(meter=True)
        port.bind(self.inbox)
        with patch("flydigi.runtime.relay_client.time.monotonic", side_effect=lambda: self.now):
            for i in range(120):
                port.on_audio(bytes([i]) * 8, self.now)
            self.assertEqual(port.peak_audio, 8)
            self.assertEqual(self.inbox.dropped_audio, 119)
            self.now += MAX_LATENCY + 0.001
            self.feedback.step()
            self.audio.update.assert_not_called()
            self.assertEqual(port.meter_blocks(), [])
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

    def test_delayed_grip_output_cannot_undo_disconnect(self):
        self.pad.ctrl = None
        self.inbox.disconnect()
        self.inbox.on_output(output(motors=(80, 55), flags=1), self.now - .001)
        self.inbox.on_audio(bytes(8), self.now - .001)
        self.inbox.on_output(output(left=(38, 240, 3)))
        self.feedback.step()
        self.assertEqual(self.inbox.current_hid(), (0, 0))
        self.audio.update.assert_not_called()
        self.inbox.on_output(output(motors=(40, 25)))
        self.now += 1
        self.pad.generation += 1
        self.pad.ctrl = Mock()
        self.feedback.step()
        self.assertEqual(self.edges(), [(1, 1, 30, 0)])
        self.rumble.assert_called_with(self.pad.ctrl, 0, 0, wait=0.0)
        self.inbox.on_output(output(motors=(20, 10)), self.now)
        self.feedback.step()
        self.rumble.assert_called_with(self.pad.ctrl, 20, 10, wait=0.0)

    def test_slow_dsp_cannot_revive_expired_pcm_or_superseded_hid(self):
        def slow(block):
            self.now += MAX_LATENCY + 0.001
            self.inbox.on_output(output(motors=(0, 0)))
            self.inbox.on_audio(bytes([77]) * 8, self.now)
            return 77, 95

        self.inbox.on_output(output(motors=(120, 30)))
        self.inbox.on_audio(bytes(8), self.now)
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
                cancelled = threading.Event()

                def retire(payload, wait):
                    if stop:
                        cancelled.set()
                    else:
                        self.pad.generation += 1

                self.pad.ctrl = Mock()
                self.pad.ctrl.send.side_effect = retire
                self.inbox = Inbox()
                self.feedback = LegacyFeedback(self.pad, self.inbox)
                self.inbox.on_output(output(left=(1,), right=(1,)))
                self.inbox.on_output(output(motors=(99, 50)))
                self.feedback.step(cancelled)
                self.pad.ctrl.send.assert_called_once()
                self.rumble.assert_not_called()


if __name__ == "__main__":
    unittest.main()
