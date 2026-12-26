#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Operation eligibility, incomplete evidence and verification on the live handle."""
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import charger, device, gpa6, identity, macros, registry
from flydigi.application.legacy_profiles import ProfileWriteRefused
from flydigi.domain.devices import Availability, Driver, Operation, Probe, support
from flydigi.drivers.access import observation, resolve_target, verify_handle
from flydigi.drivers.settings import read_settings
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from flydigi.mock.pad import FakePad
from flydigi.mock.dock import FakeDock
from flydigi.runtime import controller, inventory


class Targets(unittest.TestCase):
    def test_passive_node_check_retires_reused_paths_but_preserves_session_rows(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "hidraw0"
            path.touch()
            owner = dict(path="uid:" + "ab" * 16, relay_only=True)
            watch = inventory.NodeWatch([dict(path=str(path)), owner])
            self.assertIsNone(watch.removals())
            replacement = path.with_name("new")
            replacement.touch()
            replacement.replace(path)
            self.assertEqual(watch.removals(), [owner])
            self.assertIsNone(watch.removals())

    def test_selected_binding_uses_one_identification_and_never_switches_protocol(self):
        for pad, driver in ((FakePad(), Driver.LEGACY), (FakeApex6(), Driver.APEX6)):
            with self.subTest(driver=driver), patch.object(registry, "find", return_value={
                    "path": pad.path, "uid": pad.uid}), patch.object(registry, "open_pad", return_value=pad):
                selector = "uid:" + pad.uid
                binding = controller.open_selected(selector, skip_busy=False)
                self.assertIs(binding.driver, driver)
                self.assertEqual(binding.screen_uid(selector, driver), pad.uid)
                if driver is Driver.APEX6:
                    self.assertIs(binding.editor_handle(driver, pad.uid), pad)
                    with self.assertRaises(identity.WrongDevice):
                        binding.legacy()
                    self.assertEqual([cmd for cmd, _ in pad.history], [1, 4])
                else:
                    self.assertIs(binding.legacy(), pad)
                    with self.assertRaises(identity.WrongDevice):
                        binding.editor_handle(Driver.APEX6, pad.uid)
                with self.assertRaises(identity.WrongDevice):
                    binding.check(pad, binding.code, None)
                with self.assertRaises(identity.WrongDevice):
                    binding.screen_uid("uid:" + "cc" * 16, driver)
                pad.dialect = "unknown"
                with self.assertRaises(identity.WrongDevice):
                    binding.check(pad, binding.code, pad.uid)

    def test_both_gpa6_editors_require_the_selected_driver_uuid_and_node(self):
        for pad, driver, code in ((FakeVader5(), Driver.VADER5, "f5"), (FakeApex6(), Driver.APEX6, "k6")):
            binding = controller.Binding(pad, driver, code, pad.uid)
            self.assertIs(binding.editor_handle(driver, pad.uid, pad.path), pad)
            wrong = Driver.VADER5 if driver is Driver.APEX6 else Driver.APEX6
            with self.assertRaises(identity.WrongDevice):
                binding.editor_handle(wrong, pad.uid, pad.path)
            with self.assertRaises(identity.WrongDevice):
                binding.editor_handle(driver, "cc" * 16, pad.path)
            with self.assertRaises(identity.WrongDevice):
                binding.editor_handle(driver, pad.uid, pad.path + "-new")

    def test_selected_binding_rejects_restricted_or_unverified_live_targets(self):
        with patch.object(registry, "open_identified_pad") as opened:
            for selector in ("", "uid:abcd", "uid:" + "00" * 16, "/dev/hidraw1"):
                with self.assertRaises(device.DeviceNotFound):
                    controller.open_selected(selector, skip_busy=False)
            opened.assert_not_called()
        vader = FakeVader5()
        with patch.object(registry, "find", return_value={"path": vader.path, "uid": vader.uid}), \
                patch.object(registry, "open_pad", return_value=vader), self.assertRaises(identity.WrongDevice):
            controller.open_selected("uid:" + vader.uid, skip_busy=False)
        self.assertEqual([cmd for cmd, _ in vader.history], [1])

    def observe(self, ctrl, deep=True):
        if isinstance(ctrl, FakeDock):
            return observation(registry.probe_dock(ctrl, registry.blank(ctrl.path, "dock"), deep))
        return observation(registry.probe_pad(ctrl, registry.blank(ctrl.path, "pad"), deep))

    def test_gpa6_discovery_limits_unknown_models_and_invalid_uuids(self):
        for pad in (FakeApex6(device_type=151), FakeVader5()):
            if isinstance(pad, FakeVader5):
                pad.main_firmware = 0x7230
            with self.subTest(model=pad.device_type):
                unknown = self.observe(pad)
                self.assertEqual([cmd for cmd, _ in pad.history], [1])
                self.assertIsNone(unknown.uid)
                self.assertTrue(unknown.error)
        for pad in (FakeApex6(), FakeVader5()):
            with self.subTest(model=pad.device_type):
                self.assertIsNone(self.observe(pad, deep=False).uid)
                self.assertEqual([cmd for cmd, _ in pad.history], [1])
                pad.history.clear()
                pad.uid = "00" * 16
                bad = self.observe(pad)
                self.assertEqual([cmd for cmd, _ in pad.history], [1, 4])
                self.assertTrue(bad.error)
                self.assertIsNone(bad.uid)
                self.assertIsNone(bad.versions)

    def test_unlisted_apex_editions_use_the_open_usb_handle(self):
        descriptor = bytes.fromhex("06 a0 ff 09 01 a1 01 75 08 95 20 81 02 91 02 c0")
        for product, driver, model, pad in (
            (0x2501, Driver.LEGACY, "Apex 5", FakePad(device_type=201)),
            (0x2502, Driver.APEX6, "Apex 6", FakeApex6(device_type=201, features=0x1f)),
        ):
            with self.subTest(product=product), TemporaryDirectory() as folder:
                path = Path(folder) / "hidraw0"
                path.touch()
                ids = (device.VID, product)
                with patch.object(device, "hid_ids", return_value=ids), \
                        patch.object(device, "hid_name", return_value=""), \
                        patch.object(device, "open", create=True, side_effect=lambda *a: BytesIO(descriptor)), \
                        patch.object(device.fcntl, "ioctl", return_value=struct.pack("=IHH", 3, *ids)) as ioctl, \
                        device.Controller(str(path)) as ctrl:
                    ioctl.assert_called_once_with(ctrl.fd, 0x80084803, bytes(8))
                    ctrl.send = pad.send
                    with ctrl.claim():
                        row = registry.probe_pad(ctrl, registry.blank(str(path), "pad"), deep=True)
                        self.assertEqual(row["model"], f"{model} (DeviceType 201)")
                        self.assertEqual(inventory.project(row).driver, driver)
                        self.assertEqual(registry.selection_target(row).uid, pad.uid)
                        for action in (Operation.EDIT, Operation.RELAY):
                            target = verify_handle(ctrl, expected_uid=pad.uid, driver=driver, operation=action)
                            self.assertEqual(target.observation.device_type, 201)
                            self.assertEqual(target.observation.usb_product, product)
                        with self.assertRaises((identity.WrongDevice, device.DeviceNotFound)):
                            verify_handle(ctrl, expected_uid="cc" * (len(pad.uid) // 2),
                                          driver=driver, operation=Operation.EDIT)
                # No global SKU registration and no trust inherited by a new handle.
                self.assertIsNone(identity.code_for(201))
                with self.assertRaises(identity.WrongDevice):
                    verify_handle(pad, expected_uid=pad.uid, driver=driver, operation=Operation.EDIT)

    def test_cd2_usb_product_is_checked_on_the_opened_dock(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "hidraw0"
            path.touch()
            ids = device.VID, 0x6001
            fake = FakeDock(device_type=201)
            with patch.object(device, "hid_ids", return_value=ids), \
                    patch.object(device.fcntl, "ioctl", return_value=struct.pack("=IHH", 3, *ids)), \
                    charger.Dock(str(path)) as dock:
                dock.send = fake.send
                self.assertEqual(charger.require(dock)["usb_product"], 0x6001)
                self.assertTrue(registry.probe_dock(dock, registry.blank(str(path), "dock"))["supported"])

    def test_cd2_heartbeat_uses_its_own_namespace_and_verified_product(self):
        for sku in (0, 5, 8, 10, 201):
            with self.subTest(sku=sku):
                dock = FakeDock(device_type=sku, usb_product=0x6001)
                row = registry.probe_dock(dock, registry.blank(dock.path, "dock"), deep=True)
                self.assertTrue(row["supported"])
                self.assertEqual(inventory.project(row).driver, Driver.DOCK)
                if sku == 201:
                    self.assertIn("DeviceType 201", row["model"])
                with dock.claim():
                    target = verify_handle(dock, expected_uid=row["uid"], driver=Driver.DOCK, operation=Operation.EDIT)
                    self.assertEqual(target.observation.usb_product, 0x6001)
                    self.assertEqual(target.observation.device_type, sku)
                    with self.assertRaises(device.DeviceNotFound):
                        verify_handle(dock, expected_uid="cc" * 13, driver=Driver.DOCK, operation=Operation.SETTING)
        for sku, product in ((201, None), (201, 0x6002), (0, 0x2501), (255, 0x6001)):
            dock = FakeDock(device_type=sku, usb_product=product)
            self.assertFalse(support(self.observe(dock), Operation.EDIT).available)
            with self.assertRaises(charger.WrongDock):
                charger.require(dock)

    def test_usb_family_refuses_conflicts_and_unverified_products(self):
        for sku in (0, 130, 151, 255):
            for pad in (FakePad(device_type=sku, usb_product=0x2501),
                        FakeApex6(device_type=sku, usb_product=0x2502)):
                with self.subTest(sku=sku, product=pad.usb_product):
                    self.assertFalse(support(self.observe(pad), Operation.EDIT).available)
                    with self.assertRaises(identity.WrongDevice):
                        identity.require(pad, "k5", "k6")
        for pad in (FakePad(device_type=201, usb_product=0x2502),
                    FakeApex6(device_type=201, usb_product=0x2501)):
            with self.assertRaises(identity.WrongDevice):
                identity.require(pad, "k5", "k6")
        for product in (None, 0x2401, 0x2501, 0x2503):
            pad = FakeApex6(device_type=201, usb_product=product)
            self.assertFalse(support(self.observe(pad), Operation.EDIT).available)
            with self.assertRaises(identity.WrongDevice):
                identity.require_apex6_info(pad)
        ids = (device.VID, 0x2502)
        with patch.object(device.fcntl, "ioctl") as ioctl:
            ioctl.return_value = struct.pack("=IHH", 3, device.VID, 0x2501)
            with self.assertRaises(device.DeviceNotFound):
                device._usb_product(42, ids)
            ioctl.return_value = struct.pack("=IHH", 5, *ids)
            self.assertIsNone(device._usb_product(42, ids))
            ioctl.side_effect = OSError()
            self.assertIsNone(device._usb_product(42, ids))

    def test_unknown_dialect_never_falls_back_to_legacy(self):
        for ctrl in (FakePad(), FakeDock(), FakeApex6(), FakeVader5()):
            with self.subTest(path=ctrl.path):
                unknown = replace(self.observe(ctrl), dialect="unknown")
                with self.assertRaises(identity.WrongDevice):
                    resolve_target(unknown, Operation.SETTING)
        pad = FakePad()
        pad.dialect = "unknown"
        with self.assertRaises(identity.WrongDevice):
            identity.identify(pad)

    def test_settings_validate_the_payload_against_its_transport_slot(self):
        ctrl = FakeApex6()
        original = ctrl.ram
        for tag, slot in ((8, ctrl.slot), (1, (ctrl.slot + 1) % 4)):
            def wrong_prefix(ram):
                data = original(ram)
                return bytes((tag, slot)) + data[2:] if ram == 1 else data

            with self.subTest(tag=tag, slot=slot), patch.object(ctrl, "ram", wrong_prefix):
                with self.assertRaisesRegex(gpa6.ReloadRequired, "active slot"):
                    read_settings(ctrl, driver=Driver.APEX6, expected_uid=ctrl.uid)

    def test_standalone_settings_cannot_widen_the_restricted_reader(self):
        pad = FakeVader5()
        with self.assertRaises(identity.WrongDevice):
            read_settings(pad, driver=Driver.VADER5, expected_uid=pad.uid)
        self.assertFalse(pad.history)

    def test_legacy_recording_requires_the_original_controller_and_exact_bank(self):
        for model in (128, 130):
            pad = FakePad(device_type=model, slots=8)
            selector = "uid:" + pad.uid
            binding = controller.Binding(pad, Driver.LEGACY, identity.code_for(model), pad.uid)

            def record():
                return controller.record(lambda: binding, selector, selector, 0,
                                         10, Event(), Event(), lambda: None)

            @contextmanager
            def swap(field, value):
                before = getattr(pad, field)
                setattr(pad, field, value)
                try:
                    yield
                finally:
                    setattr(pad, field, before)

            for field, value in (("uid", "cc" * 13), ("active", 4)):
                with self.subTest(model=model, field=field), swap(field, value), \
                        patch.object(macros, "record_from_pad") as capture:
                    with self.assertRaises((device.DeviceNotFound, ProfileWriteRefused)):
                        record()
                    capture.assert_not_called()

                def transient(ctrl, seconds, *, should_stop, ready, step_limit):
                    self.assertFalse(should_stop())
                    ready()
                    with swap(field, value):
                        clock.monotonic.return_value += .1
                        should_stop()
                    return []

                with self.subTest(model=model, field=field), patch.object(macros, "time") as clock, \
                        patch.object(macros, "record_from_pad", transient):
                    clock.monotonic.return_value = 10
                    with self.assertRaises(ProfileWriteRefused):
                        record()
                self.assertEqual(pad.active, 0)
                self.assertEqual(pad.uid, binding.uid)
                self.assertFalse(pad.packets_received or pad.saved or pad.reads_answered)

    def test_driver_requires_the_same_live_identity(self):
        for ctrl, driver in ((FakePad(), Driver.LEGACY), (FakeApex6(), Driver.APEX6),
                             (FakeVader5(), Driver.VADER5), (FakeDock(), Driver.DOCK)):
            with self.subTest(driver=driver), ctrl.claim():
                target = resolve_target(self.observe(ctrl), Operation.SETTING)
                self.assertIs(target.driver, driver)
                verified = verify_handle(ctrl, expected_uid=target.uid, driver=driver, operation=Operation.SETTING)
                self.assertEqual(verified.selector, target.selector)
                with self.assertRaises((identity.WrongDevice, device.DeviceNotFound)):
                    verify_handle(ctrl, expected_uid="f" + target.uid[1:], driver=driver,
                                  operation=Operation.SETTING)

    def test_skip_busy_applies_before_identity_even_on_a_shared_receiver(self):
        for pad in (FakePad(), FakeApex6()):
            with self.subTest(pad=pad.path), patch.object(registry.bus, "open_pad", return_value=pad), \
                    patch.object(pad, "claim", side_effect=device.DeviceBusy("busy")) as claim, \
                    patch.object(identity, "identify") as identify:
                entry = registry.probe(pad.path, registry.KIND_PAD, deep=True, skip_busy=True)
                self.assertEqual(entry["probe"], Probe.BUSY.value)
                self.assertIsNone(registry.selection_target(entry))
                claim.assert_called_once_with(timeout=0)
                identify.assert_not_called()

    def test_discovery_does_not_authorize_an_incomplete_gpa6_probe(self):
        pad = FakeVader5()
        shallow = self.observe(pad, deep=False)
        self.assertEqual(support(shallow, Operation.SETTING).state, Availability.VERIFY)
        full = self.observe(pad)
        self.assertTrue(support(full, Operation.RESTORE).available)
        for different in (dict(firmware="7.2.2.9"), dict(device_type=151), dict(features=0x37),
                          dict(versions=(22, 19, 10)), dict(uid="00" * 16),
                          dict(uid="01" * 16), dict(uid=full.uid[:26])):
            with self.subTest(different=different):
                self.assertFalse(support(replace(full, **different), Operation.EDIT).available)
        self.assertFalse(support(full, Operation.RELAY).available)

    def test_only_owned_sessions_can_be_stopped_while_unavailable(self):
        pad = self.observe(FakePad())
        for probe in (Probe.MISSING, Probe.BUSY, Probe.MALFORMED, Probe.UNSUPPORTED):
            unavailable = replace(pad, probe=probe)
            self.assertTrue(support(unavailable, Operation.INSPECT).available)
            self.assertFalse(support(unavailable, Operation.SAVE).available)
            self.assertFalse(support(unavailable, Operation.STOP).available)
            self.assertTrue(support(replace(unavailable, owns_session=True), Operation.STOP).available)

    def test_relay_rows_grant_no_device_access_even_with_complete_metadata(self):
        relay = replace(self.observe(FakeApex6()), owns_session=True)
        for action in Operation:
            self.assertEqual(support(relay, action).available,
                             action in (Operation.INSPECT, Operation.STOP))
        self.assertFalse(support(replace(relay, uid="00" * 16), Operation.STOP).available)
        self.assertFalse(support(self.observe(FakePad()), "edit").available)

    def test_discovery_lists_cannot_change_a_queued_target(self):
        versions = [22, 110, 10]
        inputs = [4]
        obs = observation(dict(kind="pad", path="test", format_versions=versions,
                               report_layout=[2, 64, inputs]))
        versions.clear()
        inputs.clear()
        self.assertEqual(obs.versions, (22, 110, 10))
        self.assertEqual(obs.report_layout, (2, 64, (4,)))

    def test_screen_needs_wired_connection_and_panel(self):
        for sku in gpa6.SKUS:
            pad = self.observe(FakeApex6(device_type=sku, features=0x18))
            self.assertTrue(support(pad, Operation.RELAY).available)
            wired = replace(pad, connection="wired")
            self.assertTrue(support(wired, Operation.SCREEN).available)
            self.assertFalse(support(replace(wired, features=0x10), Operation.SCREEN).available)
            self.assertFalse(support(replace(wired, connection="dongle"), Operation.SCREEN).available)
        dock = self.observe(FakeDock())
        self.assertTrue(support(dock, Operation.SETTING).available)
        self.assertFalse(support(dock, Operation.SWITCH).available)

    def test_explicit_blank_and_stale_selectors_never_fall_back(self):
        pad = FakePad()
        with patch.object(registry, "open_pad", return_value=pad) as opened:
            with self.assertRaises(device.DeviceNotFound):
                registry.open_identified_pad(" ", "k5", expected_uid=None)
            opened.assert_not_called()
            with patch.object(registry, "find", return_value={"uid": "cc" * 13, "path": pad.path}):
                with self.assertRaises(identity.WrongDevice):
                    registry.open_identified_pad("name:Desk", "k5", expected_uid=None)


if __name__ == "__main__":
    unittest.main()
