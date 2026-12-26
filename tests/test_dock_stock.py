#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CD2 mapping verification, edition binding and one-shot mock uploads."""
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import charger, dock_stock as stock, downloads, mock, registry
from flydigi.application import dock
from flydigi.cli import charger as cli
from flydigi.cli.common import Context
from flydigi.codecs import cd2_stock
from flydigi.domain.dock import DockTarget
from flydigi.domain.models import DOCK_TYPES
from flydigi.drivers.dock import CD2
from flydigi.mock.dock import FakeDock
from tests.cd2_fixture import field, mapping


class MappingTests(unittest.TestCase):
    def test_pins_cover_the_dock_namespace(self):
        self.assertEqual(set(stock.MAPPINGS), set(DOCK_TYPES))
        self.assertEqual([a.frames for a in stock.MAPPINGS.values()],
                         [83, 149, 47, 50, 123, 99, 48, 157, 72, 72, 200])
        for sku, asset in stock.MAPPINGS.items():
            self.assertTrue(asset.filename.startswith(f"default_mapping_{sku}-"))
            self.assertTrue(asset.filename.endswith(".dat"))
            self.assertEqual(len(bytes.fromhex(asset.sha256)), 32)
            self.assertEqual(len(bytes.fromhex(asset.wire_sha256)), 32)
        self.assertEqual(sum(a.frames for a in stock.MAPPINGS.values()), 1100)
        self.assertEqual(len({a.wire_sha256 for a in stock.MAPPINGS.values()}), 11)

    def test_missing_channels_black_leds_and_repeated_frames_survive(self):
        _, data, wire = mapping(3)
        lights = cd2_stock.decode(data)
        self.assertEqual(lights.frames, wire[12:])
        self.assertEqual(lights.frames[:486], lights.frames[-486:])
        self.assertEqual(lights.frames[486:972], bytes(486))
        self.assertEqual(lights.colours, ((90, 9, 230), (55, 46, 230)))

    def test_rejects_malformed_and_ambiguous_mappings(self):
        _, data, _ = mapping(0)
        cases = [b"", data[:-1], data + field(7, b""), b"\x80" * 7,
                 field(7, b"\x08\x82\x00"), field(7, b"\x08\xff\xff\xff\xff\x20"),
                 field(7, 1), field(8, data), bytes(cd2_stock.MAX_BYTES + 1)]
        for changes in (dict(mode=3), dict(frames=0), dict(frames=201),
                        dict(brightness=0), dict(brightness=101), dict(frame_brightness=30),
                        dict(period=0), dict(leds=161), dict(leds=163),
                        dict(extra=field(5, 1)), dict(extra=field(6, 1)),
                        dict(extra=field(2, 1)), dict(pixel=field(1, 256)),
                        dict(pixel=field(1, 0) * 2)):
            cases.append(mapping(0, **changes)[1])
        for i, bad in enumerate(cases):
            with self.subTest(case=i), self.assertRaises(ValueError):
                cd2_stock.decode(bad)


class StockTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.file = self.root / "misleading_name_0.dat"
        asset, self.raw, self.wire = mapping(3)
        self.file.write_bytes(self.raw)
        self.bus = self.root / "bus.json"
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"kind": "dock", "type": 3}, {"kind": "dock", "type": 11, "usb_product": 0x6001}]}))
        for change in (patch.dict(os.environ, {mock.ENV: str(self.bus)}),
                       patch.object(stock.games, "DATA_DIR", self.root),
                       patch.dict(stock.MAPPINGS, {3: asset})):
            change.start()
            self.addCleanup(change.stop)
        mock.reset()
        self.addCleanup(mock.reset)
        self.log = Context(StringIO(), StringIO())
        self.handle = FakeDock(device_type=3, usb_product=0x6001)
        self.target = DockTarget(self.handle.uid.hex(), 3, 0x6001)
        self.port = CD2(self.handle, expected_uid=self.target.uid, target=self.target)
        self.review = dock.review_stock(stock.load(self.file), self.target)

    def test_offline_cli_and_cache_verification(self):
        with patch.object(registry, "list_devices") as probe, patch.object(registry, "open_dock") as opened, \
                patch.object(downloads, "read", return_value=self.raw) as download:
            self.assertEqual(cli.main(["check", str(self.file)], self.log), 0)
            self.assertIn("Skirk", self.log.stdout.getvalue())
            download.assert_not_called()
            self.log.stdout = StringIO()
            self.assertEqual(cli.main(["fetch-stock", "3"], self.log), 0)
            download.assert_called_once_with(stock.WEB + "test-3.dat", len(self.raw), timeout=90)
            path = stock.path_for(3)
            self.assertEqual(self.log.stdout.getvalue().strip(), str(path))
            self.assertEqual(path.read_bytes(), self.raw)
            self.assertEqual(stock.fetch(3), path)
            download.assert_called_once()
            self.assertEqual(self.log.stderr.getvalue().count(downloads.WARNING), 1)
            for bad in (self.raw[:-1], self.raw + b"!", self.raw[:-1] + b"!"):
                path.write_bytes(b"previous contents")
                self.assertEqual(stock.cached_files(), {})
                download.return_value = bad
                self.assertNotEqual(cli.main(["fetch-stock", "3"], self.log), 0)
                self.assertEqual(path.read_bytes(), b"previous contents")
                path.write_bytes(bad)
                self.assertNotEqual(cli.main(["send", str(path)], self.log), 0)
                self.assertNotEqual(cli.main(["check", str(path)], self.log), 0)
            with self.assertRaises(ValueError):
                stock.load(self.file, downloaded_for=0)
            with self.assertRaises(ValueError):
                stock.fetch(11)
            probe.assert_not_called()
            opened.assert_not_called()

    def test_cli_writes_need_one_target_and_explicit_restore(self):
        first, second = (mock.instance(f"mock:dock{i}") for i in range(2))
        command = ["send", str(self.file)]
        self.assertNotEqual(cli.main(command, self.log), 0)
        self.assertIn("--device", self.log.stderr.getvalue())
        self.assertIsNone(first.advertised_packs)
        self.assertIsNone(second.advertised_packs)
        for handle in (first, second):
            args = ["--device", "uid:" + handle.uid.hex(), *command]
            status = cli.main([*args, "--restore-default"], self.log)
            if handle is first:
                self.assertEqual(status, 0)
                self.assertEqual(handle.led_blob, self.wire)
            else:
                self.assertNotEqual(status, 0)
                self.assertIsNone(handle.advertised_packs)
            self.assertEqual(cli.main(args, self.log), 0)
            self.assertEqual(handle.led_blob, self.wire[:3] + bytes([3, 0, 0]) + self.wire[12:])
        self.assertIn("DeviceType 11", self.log.stdout.getvalue())

    def test_cli_rejects_duplicate_uid_or_reused_path(self):
        first, second = registry.list_docks()
        command = ["--device", "path:" + first["path"], "send", str(self.file)]
        with patch.object(registry, "list_devices", return_value=[first, dict(second, uid=first["uid"])]):
            self.assertNotEqual(cli.main(command, self.log), 0)
            self.assertIn("Multiple devices", self.log.stderr.getvalue())
        # Discovery saw A. The subsequent open of the same path reaches B.
        other = FakeDock(device_type=3, uid=b"\xab" * 13, path=first["path"])
        with patch.object(registry, "open_dock", return_value=other):
            self.assertNotEqual(cli.main(command, self.log), 0)
            self.assertIn("UID changed", self.log.stderr.getvalue())
        self.assertIsNone(other.advertised_packs)

    def test_cli_never_treats_an_explicit_node_as_a_nickname(self):
        first, second = (mock.instance(f"mock:dock{i}") for i in range(2))
        second.nickname = "/dev/hidraw7"
        command = ["power-display", "on"]
        self.assertNotEqual(cli.main(["--device", second.nickname, *command], self.log), 0)
        self.assertFalse(second.settings[25])
        second.nickname = first.path
        self.assertEqual(cli.main(["--device", first.path, *command], self.log), 0)
        self.assertTrue(first.settings[25])
        self.assertFalse(second.settings[25])

    def test_exact_restore_and_custom_retiming(self):
        self.file.write_bytes(b"replaced after preview")
        settings = self.handle.settings.copy()
        for period in (2, 3):
            review = dock.review_stock(self.review.source, self.target, period=period)
            self.assertEqual(review.restore_default, period == 2)
            result = dock.upload(self.port, review)
            self.assertTrue(result.header_confirmed)
            expected = self.wire if period == 2 else bytes([3, 3, 50, 3, 0, 0]) + self.wire[12:]
            self.assertEqual(self.handle.led_blob, expected)
            self.assertEqual(self.handle.settings, settings)
        with self.assertRaises(ValueError):
            dock.review_stock(self.review.source, self.target, period=1, restore_default=True)

    def test_all_editions_on_matching_and_other_docks(self):
        for sku in stock.MAPPINGS:
            asset, data, wire = mapping(sku, frames=200 if sku == 10 else 3,
                                        brightness=90 if sku == 10 else 50)
            self.file.write_bytes(data)
            with self.subTest(sku=sku), patch.dict(stock.MAPPINGS, {sku: asset}):
                source = stock.load(self.file)
                for destination in (sku, (sku + 1) % 11, 11):
                    handle = FakeDock(device_type=destination, usb_product=0x6001)
                    target = DockTarget(handle.uid.hex(), destination, 0x6001)
                    review = dock.review_stock(source, target)
                    progress = []
                    result = dock.upload(CD2(handle, expected_uid=target.uid, target=target),
                                         review, progress=progress.append)
                    self.assertTrue(result.header_confirmed)
                    self.assertEqual(handle.frame_count, asset.frames)
                    expected = wire if sku == destination else (
                        wire[:3] + bytes([3, 0, 0]) + wire[6 + 3 * wire[5]:])
                    self.assertEqual(handle.led_blob, expected)
                    self.assertEqual(len(progress), (len(expected) + 49) // 50)
                    self.assertEqual(progress[-1], 1)
                    self.assertEqual([index for index, _ in handle.packs], list(range(len(progress))))

    def test_altered_payload_or_reviewed_destination_never_starts(self):
        source = self.review.source
        damaged = replace(source.lights, frames=bytes(len(source.lights.frames)))
        wrapped = replace(source.lights, brightness=source.lights.brightness + 256)
        for review in (replace(self.review, source=replace(source, lights=damaged)),
                       replace(self.review, source=replace(source, lights=wrapped)),
                       replace(self.review, target=replace(self.target, uid="ff" * 13))):
            with self.assertRaises(ValueError):
                dock.upload(self.port, review)
        with self.assertRaises(ValueError):
            dock.upload(self.port, source.lights)
        self.assertIsNone(self.handle.advertised_packs)

    def test_unplug_partway_through_stock_upload_does_not_resume(self):
        handle = mock.instance("mock:dock0")
        target = DockTarget(handle.uid.hex(), handle.device_type)
        review = dock.review_stock(self.review.source, target)

        def unplug(_fraction):
            if len(handle.packs) == 3:
                mock.entry_for(handle.path)["present"] = False

        with self.assertRaisesRegex(charger.ProtocolError, "disconnected.*partial"):
            dock.upload(CD2(handle, expected_uid=target.uid, target=target), review, progress=unplug)
        self.assertEqual(len(handle.packs), 3)
        self.assertFalse(handle.led_blob)

    def test_ctrl_c_reports_partial_upload_and_never_restarts(self):
        handle = mock.instance("mock:dock0")
        send = handle._write_pack

        def interrupt(payload):
            if len(handle.packs) == 3:
                raise KeyboardInterrupt
            return send(payload)

        with patch.object(handle, "_write_pack", interrupt):
            result = cli.main(["--device", handle.path, "send", str(self.file), "--restore-default"], self.log)
        self.assertEqual(result, 130)
        self.assertIn("partial animation", self.log.stderr.getvalue())
        self.assertEqual(len(handle.packs), 3)

    def test_unplug_after_header_prevents_confirmation(self):
        # The last read verifies the claimed handle before reporting success.
        read = self.handle._read_led

        def unplug(payload):
            reply = read(payload)
            self.handle.present = False
            return reply

        with patch.object(self.handle, "_read_led", unplug), \
                patch.object(self.handle, "_write_start", wraps=self.handle._write_start) as start:
            with self.assertRaisesRegex(OSError, "disconnected"):
                dock.upload(self.port, self.review)
            start.assert_called_once()
            self.assertEqual(self.handle.led_blob, self.wire)

    def test_start_requires_success_and_a_complete_acknowledgement(self):
        for bad in ([], self.handle._reply(97, b"\x01"), [bytes.fromhex("5aa5610300")],
                    [bytes.fromhex("5aa561030065")]):
            with self.subTest(reply=bad), patch.object(self.handle, "_write_start", return_value=bad), \
                    patch.object(self.handle, "_write_pack") as packet:
                with self.assertRaisesRegex(charger.ProtocolError, "acknowledge"):
                    dock.upload(self.port, self.review)
                packet.assert_not_called()

    def test_shifted_checksum_and_short_status_acknowledgements(self):
        start, packet = self.handle._write_start, self.handle._write_pack

        def acknowledge_start(payload):
            start(payload)
            return [bytes.fromhex("5aa561020063")]

        def acknowledge_pack(payload):
            packet(payload)
            if payload[3] % 2:
                return self.handle._reply(98, b"\x00")
            reply = bytes.fromhex("5aa56206") + payload[:4] + b"\x00"
            return [reply + bytes([sum(reply[2:]) & 255])]

        with patch.object(self.handle, "_write_start", acknowledge_start), \
                patch.object(self.handle, "_write_pack", acknowledge_pack):
            self.assertTrue(dock.upload(self.port, self.review).header_confirmed)
            self.assertEqual(self.handle.led_blob, self.wire)

    def test_failed_or_wrong_index_acknowledgement_stops_the_stream(self):
        for bad in (b"\x01", b"\x00\x01", bytes(5), bytes([0, 30, 0, 1, 0]),
                    bytes([0, 30, 0, 0, 1])):
            with self.subTest(payload=bad), patch.object(
                    self.handle, "_write_pack", return_value=self.handle._reply(98, bad)) as packet:
                with self.assertRaisesRegex(charger.ProtocolError, "partial"):
                    dock.upload(self.port, self.review)
                packet.assert_called_once()
        with patch.object(self.handle, "_write_pack", side_effect=OSError("disconnected")):
            with self.assertRaisesRegex(charger.ProtocolError, "disconnected.*partial"):
                dock.upload(self.port, self.review)
        with patch.object(self.handle, "_write_pack", return_value=[bytes.fromhex("5aa562030000")]):
            with self.assertRaisesRegex(charger.ProtocolError, "partial"):
                dock.upload(self.port, self.review)

    def test_incomplete_upload_is_not_replayed_or_confirmed(self):
        with patch.object(self.handle, "_write_pack", return_value=[]) as packet, \
                patch.object(self.handle, "_read_led") as read:
            with self.assertRaisesRegex(charger.ProtocolError, "partial"):
                dock.upload(self.port, self.review)
            packet.assert_called_once()
            read.assert_not_called()
        with patch.object(self.handle, "_commit"):
            self.assertFalse(dock.upload(self.port, self.review).header_confirmed)
        with patch.object(self.port, "transfer", return_value=(1, replace(self.review.lights, frames=b""))):
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                dock.upload(self.port, self.review)


@unittest.skipUnless(os.environ.get("OFD_CD2_STOCK_DIR"), "optional local Web Space Station files")
class ReferenceTests(unittest.TestCase):
    def test_pinned_defaults_on_mock_docks(self):
        folder = Path(os.environ["OFD_CD2_STOCK_DIR"])
        total_bytes = packets = 0
        for sku, asset in stock.MAPPINGS.items():
            with self.subTest(sku=sku):
                source = stock.load(folder / asset.filename, downloaded_for=sku)
                handle = FakeDock(device_type=sku, usb_product=0x6001)
                target = DockTarget(handle.uid.hex(), sku, 0x6001)
                port = CD2(handle, expected_uid=target.uid, target=target)
                result = dock.upload(port, dock.review_stock(source, target))
                self.assertTrue(result.header_confirmed)
                self.assertEqual(sha256(handle.led_blob).hexdigest(), asset.wire_sha256)
                total_bytes += len(handle.led_blob)
                packets += result.packets
        self.assertEqual((total_bytes, packets), (534672, 10698))


if __name__ == "__main__":
    unittest.main()
