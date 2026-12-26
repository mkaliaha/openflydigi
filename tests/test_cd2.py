#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CD2 preset byte fixtures and claimed operations on a simulated dock."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import charger, device
from flydigi.application import dock
from flydigi.codecs import cd2 as lighting
from flydigi.drivers.dock import CD2
from flydigi.mock.dock import FakeDock
from flydigi.domain import cd2


# SHA-256 of header + palette + all frame bytes from the pre-split renderer
# at 91010a5. Keep these fixtures independent of the catalog under test.
DEFAULTS = {
    0: "e534de051f984f6a7dcb5fe04b964d6074eaf796f15cc051f0124947b12c2a71",
    1: "353dd5c13a08dd0b934e7458ab4690382d26a8c4613941d79fde8472db9a8f3e",
    3: "82049553a34b19296e637daabe89fe427dd9ab0c3c0f447ddb827798299c42f8",
    4: "a632c991424f7905e0dd9d366851cdfe6ed1019939325e99dff37b6ded39c855",
    5: "21885219668b257b0716e0869e5531d76082e97d6417e317c87546c80869c6a8",
    6: "667aa4533757efcba1fecdc0822a61009f81b649102b25cdec2d076ffc3508de",
    7: "2e72c797df5dbd11c3c4b231aedeaa74953d85dd123bf463169be6ab038dcabf",
    8: "1ae88dd4684e0fd8eb00badd7b2ef0760c8e487b20abba9bac7773c178c9114f",
    9: "07dc49cd925c43f6ee74e66bb7fb5f9c78893d6e99a52ea1d71c5457b80a9d37",
}
ADJUSTED = {
    1: "049cf3066eaae82cbce3ded67727c63a39392898ee20094282e3fcf34b100036",
    4: "8812939f15c6fe6738aee670d64fecbd1a40cdcc84e4bd40ec87fec6fd8b9935",
    5: "027d73d661fb5b7c77a5a1499c71b8676314cdb51f20951535ac175f04aa698b",
    7: "cd5d431611f27057aed2c22bca9d34941a662aca7e69f119a289ec5e380e2b26",
    8: "cfbf3ef426d0e5548ada449562d7b1dfa2086af3b990e8f580b02fe3e9ac49db",
    9: "cbedf1b19d7557072084b8d9ded343a37b6f23038c284dd3702a873b1be7e36d",
}


class RenderTests(unittest.TestCase):
    def assert_wire_bytes(self, config, expected):
        lighting.generate(config)
        self.assertEqual(sha256(lighting.serialise(config)).hexdigest(), expected)

    def test_default_presets_and_two_frame_picture(self):
        self.assertEqual(set(cd2.EFFECT_BY_MODE), set(DEFAULTS))
        for mode, digest in DEFAULTS.items():
            with self.subTest(mode=mode):
                config = (lighting.image_config([[(1, 2, 3)] * 162, [(255, 254, 253)] * 162], period=16)
                          if mode == 3 else lighting.LedConfig(mode=mode))
                self.assert_wire_bytes(config, digest)

    def test_custom_colours_brightness_and_direction(self):
        for mode, digest in ADJUSTED.items():
            with self.subTest(mode=mode):
                colours = [(251, 9, 83), (161, 120, 23)]
                config = lighting.LedConfig(mode, brightness=88, direction=3 if mode in (7, 8) else 0,
                                            colours=[] if mode == 8 else colours[:2 if mode in (4, 7) else 1])
                self.assert_wire_bytes(config, digest)


class OperationTests(unittest.TestCase):
    def setUp(self):
        self.handle = FakeDock()
        self.port = CD2(self.handle, expected_uid=self.handle.uid.hex())

    def test_application_header_and_transmitted_payload_match_golden_bytes(self):
        for mode, digest in DEFAULTS.items():
            with self.subTest(mode=mode):
                request = cd2.EFFECT_BY_MODE[mode].preset
                if mode == 3:
                    request = replace(request, brightness=100, period=16,
                                      frames=b"\x01\x02\x03" * 162 + b"\xff\xfe\xfd" * 162)
                progress = []
                result = dock.upload(self.port, request, progress=progress.append)
                self.assertEqual(sha256(self.handle.led_blob).hexdigest(), digest)
                self.assertTrue(result.header_confirmed)
                self.assertEqual(result.packets, len(progress))
                self.assertEqual(progress[-1], 1.0)

    def test_invalid_inputs_never_send_a_header(self):
        picture = cd2.EFFECT_BY_MODE[3].preset
        pulse = cd2.EFFECT_BY_MODE[9].preset
        for request in (picture, replace(picture, frames=b"truncated"),
                        replace(picture, frames=bytes(162 * 3 * 201)),
                        replace(pulse, brightness=0), replace(pulse, period=256),
                        replace(pulse, colours=((0, 0, 256),)),
                        replace(pulse, mode=2), replace(pulse, direction=1),
                        replace(pulse, mode=5, colours=())):
            with self.assertRaises(ValueError):
                dock.upload(self.port, request)
            self.assertIsNone(self.handle.advertised_packs)
        for data in (b"", bytes(6), bytes([1, 1, 100, 3, 0, 0]) + bytes(3 * 161)):
            with self.assertRaises(charger.ProtocolError):
                charger.write_led_config(self.handle, data)
            self.assertIsNone(self.handle.advertised_packs)

    def test_short_padded_heartbeat_cannot_identify_a_standard_dock(self):
        # DeviceType 0 is the standard CD2. Padding a truncated heartbeat
        # with zeroes must never grant it the authority of a complete reply.
        incomplete = self.handle._reply(1)[0].ljust(64, b"\0")
        with patch.object(self.handle, "_heartbeat", return_value=[incomplete]), \
                patch.object(self.handle, "_switch", wraps=self.handle._switch) as send:
            with self.assertRaises(charger.ProtocolError):
                dock.set_switch(self.port, cd2.SwitchChange("led_sync", False))
            send.assert_not_called()

    def test_padded_uid_and_led_palette_cannot_supply_missing_bytes(self):
        for command, payload, read in ((4, bytes(2), charger.read_uid),
                                       (20, bytes([5, 40, 2, 0, 1]), charger.read_led_config)):
            reply = self.handle._reply(command, payload)[0].ljust(64, b"\0")
            with patch.object(self.handle, "command", return_value=[reply]):
                with self.assertRaises(charger.ProtocolError):
                    read(self.handle)

    def test_illegal_heartbeat_values_cannot_confirm_switch_off(self):
        for invalid in (2, 255):
            def bad_switch(command, data):
                self.handle.settings[command] = invalid
                return self.handle._reply(command)

            self.handle.settings[18] = True
            with patch.object(self.handle, "_switch", side_effect=bad_switch) as send:
                with self.assertRaises(charger.ProtocolError):
                    dock.set_switch(self.port, cd2.SwitchChange("led_sync", False))
                send.assert_called_once()

    def test_confirmation_uses_the_header_and_heartbeat_not_just_an_ack(self):
        with patch.object(self.handle, "_switch", return_value=self.handle._reply(18)):
            result = dock.set_switch(self.port, cd2.SwitchChange("led_sync", False))
            self.assertFalse(result.confirmed)
            self.assertTrue(result.value)
        with patch.object(self.handle, "_commit") as commit:
            uploaded = dock.upload(self.port, cd2.EFFECT_BY_MODE[1].preset)
            self.assertFalse(uploaded.header_confirmed)
            self.assertEqual(uploaded.observed.mode, 9)
            commit.assert_called_once()

    def test_switch_and_lighting_reject_another_dock_at_the_same_path(self):
        other = FakeDock(uid=b"\xaa" * 13, path=self.handle.path)
        port = CD2(other, expected_uid=self.handle.uid.hex())
        with patch.object(other, "_switch") as send:
            with self.assertRaises(device.DeviceNotFound):
                dock.set_switch(port, cd2.SwitchChange("led_sync", False))
            send.assert_not_called()
        with self.assertRaises(device.DeviceNotFound):
            dock.upload(port, cd2.EFFECT_BY_MODE[1].preset)
        self.assertIsNone(other.advertised_packs)

    def test_unplug_while_waiting_for_status_discards_the_read(self):
        def unplug(handle):
            handle.present = False
            return None

        with patch.object(charger, "read_status", unplug):
            with self.assertRaisesRegex(OSError, "disconnected"):
                self.port.inspect()

    def test_unplug_before_confirmation_does_not_repeat_a_write(self):
        for action in ("switch", "light"):
            with self.subTest(action=action):
                handle = FakeDock()
                port = CD2(handle, expected_uid=handle.uid.hex())
                method = "_commit" if action == "light" else "_switch"
                original = getattr(handle, method)

                def unplug(*args):
                    reply = original(*args)
                    handle.present = False
                    return reply

                with patch.object(handle, method, side_effect=unplug) as send:
                    with self.assertRaisesRegex(OSError, "disconnected"):
                        if action == "switch":
                            dock.set_switch(port, cd2.SwitchChange("led_sync", False))
                        else:
                            dock.upload(port, cd2.EFFECT_BY_MODE[1].preset)
                    send.assert_called_once()


if __name__ == "__main__":
    unittest.main()
