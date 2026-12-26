#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""The only destructive GPA6 reset is AF FF, on the selected controller, once."""
from collections import deque
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import device, gpa6, identity, mock, registry
from flydigi.application.gpa6_profiles import FactoryReset
from flydigi.cli import apex6, vader5
from flydigi.cli.common import Context
from flydigi.codecs.gpa6.lighting import LightingConfig
from flydigi.domain.devices import OperationCancelled
from flydigi.drivers.apex_profiles import Apex6
from flydigi.drivers import bus
from flydigi.drivers.gpa6_capture import ReadOnly
from flydigi.drivers.gpa6_pad import _OneShot
from flydigi.domain.models import VADER5_SKUS
from flydigi.drivers.vader5 import Gpa6Vader5
from flydigi.runtime import gpa6_reset
from flydigi.storage.catalog import Catalog


class ResetTests(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.bus = self.root / "bus.json"
        env = patch.dict(os.environ, FLYDIGI_MOCK_BUS=str(self.bus), XDG_DATA_HOME=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(mock.reset)
        timer = patch.object(gpa6_reset, "time")
        self.clock = timer.start()
        self.addCleanup(timer.stop)
        self.clock.monotonic.side_effect = lambda: self.clock.sleep.call_count

    def prepare(self, sku, **changes):
        mock.reset()
        vader = sku in VADER5_SKUS or changes.get("usb_product") == 0x2401
        spec = (dict(code="f5", dialect="gpa6", firmware="7.2.2.8") if vader else
                dict(code="k6", firmware="9.0.8.6", versions=[25, 110, 10]))
        spec.update(device_type=sku, **changes)
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [spec]}))
        self.ctrl = mock.instance("mock:pad0")
        self.ctrl.history = deque()
        self.cli, driver = (vader5, Gpa6Vader5) if vader else (apex6, Apex6)
        self.pad = driver(self.ctrl, self.ctrl.uid)
        self.clock.sleep.reset_mock(side_effect=True)
        self.dispatched = Event()
        return self.ctrl

    def mutations(self):
        return [(cmd, payload) for cmd, payload in self.ctrl.history if cmd not in (1, 4, 7, 0xa1, 0xa3)]

    def command(self, answer, *options, status=1):
        context = Context(StringIO(), StringIO(), StringIO(answer))
        args = ["--device", "uid:" + self.pad.uid, "factory-reset", *options]
        result = self.cli.main(args, context)
        output = context.stdout.getvalue() + context.stderr.getvalue()
        self.assertEqual(result, status, output)
        return output

    def reset(self, *, publish=lambda config: None, check=lambda: None):
        review = FactoryReset.review(self.pad.driver, self.pad.read().freeze())
        return gpa6_reset.reset_and_read(self.pad, review, publish_recovery=publish,
                                        check_cancelled=check, dispatched=self.dispatched)

    def test_explicit_target_and_irreversible_confirmation(self):
        for sku in (150, 130):
            self.prepare(sku)
            for args in (["factory-reset"], ["--device", self.ctrl.path, "factory-reset", "--slot", "1"],
                         ["--device", self.ctrl.path, "factory-reset", "--yes"]):
                self.assertEqual(self.cli.main(args, Context(StringIO(), StringIO(), StringIO("RESET\n"))), 2)
            self.assertFalse(self.ctrl.history)
            for answer in ("", "yes\n", "reset\n", "\n"):
                message = self.command(answer)
                for phrase in (self.pad.uid, "four profiles", "unsaved", "calibration", "pairing",
                               "disconnect", "only profile 1", "global settings", "cancelled"):
                    self.assertIn(phrase, message)
            self.assertFalse(self.mutations())
            self.assertFalse(list(self.root.rglob("recovery/*.json")))

    def test_each_edition_backs_up_the_active_slot_only_and_reloads_defaults(self):
        for sku in (*gpa6.SKUS, *VADER5_SKUS, 201, 202):
            with self.subTest(sku=sku):
                ctrl = self.prepare(sku, usb_product={201: 0x2502, 202: 0x2401}.get(sku))
                defaults = self.pad.read().freeze()
                ctrl.change_profile(3)
                ctrl.global_data[5] = 31
                ctrl.maps[3][24] = 16
                ctrl.stored_configs[2][4] = b"other lighting"
                before = self.pad.read().freeze()
                catalog = Catalog(self.pad.driver)
                entry = catalog.library.path(catalog.add(before))
                original = entry.read_bytes()
                message = self.command("RESET\n", status=0)
                self.assertIn("only profile 4", message)
                self.assertIn("Read back profile 1", message)
                path = Path(message.split("Recovery copy: ")[1].strip())
                self.assertTrue(catalog.load_backup(path).contents.same_baseline(before))
                self.assertEqual(entry.read_bytes(), original)
                self.assertEqual(self.mutations(), [(0xaf, b"\xff")])
                ctrl.power_cycle()
                self.assertTrue(self.pad.read().freeze().same_baseline(defaults))
                self.assertEqual(ctrl.stored_configs[2][4], defaults.lighting)

    def test_apex_9068_uses_the_same_reset_with_its_own_formats(self):
        ctrl = self.prepare(150, firmware="9.0.6.8", versions=[22, 19, 10])
        ctrl.change_profile(1)
        self.assertIn("9.0.6.8", self.command("RESET\n", status=0))
        self.assertEqual(self.mutations(), [(0xaf, b"\xff")])

    def test_firmware_and_format_gates(self):
        for sku, changes in ((130, dict(firmware="7.2.2.9")), (153, dict(versions=[25, 111, 10])),
                             (130, dict(features=0x26)), (130, dict(versions=[22, 111, 10]))):
            self.prepare(sku, **changes)
            self.assertNotIn("Type RESET", self.command("RESET\n"))
            self.assertFalse(self.mutations())

    def test_build_slot_and_cancellation_rechecked_after_backup(self):
        def cancel():
            raise OperationCancelled("retired")

        for sku in (150, 130):
            for field, value in (("main_firmware", 0x1234), ("versions", (25, 111, 10)), ("slot", 2)):
                ctrl = self.prepare(sku)
                with self.assertRaises((identity.WrongDevice, ValueError)):
                    self.reset(publish=lambda _: setattr(ctrl, field, value))
                self.assertFalse(self.dispatched.is_set() or self.mutations())
            self.prepare(sku)
            cancelled = Event()
            with self.assertRaises(OperationCancelled):
                self.reset(publish=lambda _: cancelled.set(), check=lambda: cancelled.is_set() and cancel())
            with self.assertRaisesRegex(OSError, "disk full"):
                self.reset(publish=unittest.mock.Mock(side_effect=OSError("disk full")))
            self.assertFalse(self.dispatched.is_set() or self.mutations())

    def test_backup_cannot_hide_a_lighting_change_from_the_final_review(self):
        for sku in (150, 130):
            with self.subTest(sku=sku):
                ctrl = self.prepare(sku)
                original = ctrl.ram(4)

                def change_lighting(before):
                    lights = LightingConfig(original)
                    lights.mode = 2 if lights.mode != 2 else 1
                    # A1 has no lighting checksum. Even a matching change to
                    # the published copy must leave the original review intact.
                    before.lighting = ctrl.configs[0][4] = lights.encode()

                with self.assertRaises(gpa6.ReloadRequired):
                    self.reset(publish=change_lighting)
                self.assertNotEqual(ctrl.ram(4), original)
                self.assertFalse(self.dispatched.is_set() or self.mutations())

    def test_wait_for_the_task_even_if_already_on_profile_one(self):
        for sku in (150, 130):
            ctrl = self.prepare(sku)
            ctrl.auto_advance = False
            ctrl.global_data[5] = 31

            def advance(seconds):
                if self.clock.sleep.call_count == 3:
                    self.assertEqual(ctrl.global_data[5], 31)
                    ctrl.run_tasks()

            self.clock.sleep.side_effect = advance
            result = self.reset()
            self.assertTrue(result.acknowledged)
            self.assertEqual(result.snapshot.global_data, ctrl.ram(1))
            self.assertNotEqual(ctrl.global_data[5], 31)
            self.assertEqual(self.mutations(), [(0xaf, b"\xff")])

    def test_missing_ack_and_disconnect_never_retry(self):
        for fault in ("drop", "malformed", "disconnect", "write_error"):
            ctrl = self.prepare(130)
            ctrl.change_profile(2)
            ctrl.faults[0xaf] = deque([fault])
            self.assertIn("unverified", self.command("RESET\n"))
            self.assertEqual(self.mutations(), [(0xaf, b"\xff")])

    def test_old_profile_one_and_lost_connection_cannot_prove_completion(self):
        for sku in (150, 130):
            ctrl = self.prepare(sku)
            ctrl.auto_advance = False
            self.assertIn("unverified", self.command("RESET\n"))
            self.assertEqual(self.mutations(), [(0xaf, b"\xff")])

    def test_reconnect_uses_full_uuid_and_new_path(self):
        ctrl = self.prepare(150)
        ctrl.change_profile(2)
        new_path = "mock:pad8"
        with patch.object(registry, "find", side_effect=[device.DeviceNotFound("away"),
                          {"path": new_path}, {"path": new_path}]) as find, \
                patch.object(bus, "open_pad", return_value=ctrl) as opened:
            result = self.reset()
        self.assertEqual(result.snapshot.slot, 0)
        self.assertEqual([call.args[0] for call in find.call_args_list], ["uid:" + ctrl.uid] * 3)
        self.assertEqual([call.args[0] for call in opened.call_args_list], [new_path] * 2)
        self.assertEqual(self.mutations(), [(0xaf, b"\xff")])

    def test_different_peer_on_reopened_receiver_cannot_supply_readback(self):
        ctrl = self.prepare(130)
        ctrl.change_profile(2)
        with patch.object(registry, "find", return_value={"path": ctrl.path}):
            self.clock.sleep.side_effect = lambda _: setattr(ctrl, "uid", "ac" * 13 + "000000")
            with self.assertRaisesRegex(gpa6.ReloadRequired, "unverified"):
                self.reset()
        self.assertEqual(self.mutations(), [(0xaf, b"\xff")])

    def test_only_one_exact_reset_report_is_allowed(self):
        for sku in (150, 130):
            ctrl = self.prepare(sku)
            with self.assertRaises(gpa6.ProtocolError):
                gpa6.Protocol(ReadOnly(ctrl)).ask(0xaf, 1, b"\xff")
            protocol = gpa6.Protocol(_OneShot(ctrl, gpa6.frame(0xaf, b"\xff")))
            for payload in (b"", b"\x00", b"\xff\x00"):
                with self.assertRaises(gpa6.ProtocolError):
                    protocol.ask(0xaf, 1, payload)
            self.assertEqual(protocol.ask(0xaf, 1, b"\xff"), b"\0")
            with self.assertRaises(gpa6.ProtocolError):
                protocol.ask(0xaf, 1, b"\xff")
            self.assertEqual(self.mutations(), [(0xaf, b"\xff")])


if __name__ == "__main__":
    unittest.main()
