#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Operation eligibility, incomplete evidence and verification on the live handle."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import device, identity, registry
from flydigi.domain.devices import Availability, Driver, Operation, Probe, support
from flydigi.drivers.access import observation, resolve_target, verify_handle
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from flydigi.mock.pad import FakePad
from flydigi.mock.dock import FakeDock


class Targets(unittest.TestCase):
    def observe(self, ctrl, deep=True):
        if isinstance(ctrl, FakeDock):
            return observation(registry.probe_dock(ctrl, registry.blank(ctrl.path, "dock"), deep))
        return observation(registry.probe_pad(ctrl, registry.blank(ctrl.path, "pad"), deep))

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

    def test_discovery_does_not_authorize_an_incomplete_native_probe(self):
        pad = FakeVader5()
        shallow = self.observe(pad, deep=False)
        self.assertEqual(support(shallow, Operation.SETTING).state, Availability.VERIFY)
        full = self.observe(pad)
        self.assertTrue(support(full, Operation.RESTORE).available)
        for different in (dict(firmware="7.2.2.9"), dict(device_type=144), dict(features=0x37),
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
        for sku in (149, 150, 152):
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
                registry.open_verified_pad(" ", "k5", expected_uid=None)
            opened.assert_not_called()
            with patch.object(registry, "find", return_value={"uid": "cc" * 13, "path": pad.path}):
                with self.assertRaises(identity.WrongDevice):
                    registry.open_verified_pad("name:Desk", "k5", expected_uid=None)


if __name__ == "__main__":
    unittest.main()
