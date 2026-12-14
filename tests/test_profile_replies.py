#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Legacy profile transfers must reject a complete reply for another slot."""
from functools import partial
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import blobs, lighting
from flydigi.codecs.legacy import layout
from flydigi.drivers import legacy_profiles as transfers
from flydigi.mock.pad import FakePad


class ProfileReplyTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakePad(device_type=130)
        self.transfers = (
            (layout.CMD_READ, partial(transfers.select_and_read, macros=False), self.pad.blobs[2]),
            (lighting.CMD_READ, lighting.read_config, self.pad.led_slots[2]),
            (layout.CMD_READ_MACROS, transfers.select_and_read_macros, self.pad.macro_blobs[2]),
        )

    def test_complete_stale_reply_is_skipped(self):
        for cmd, read, blob in self.transfers:
            with self.subTest(command=cmd):
                stale = self.pad._stream(cmd, bytes(len(blob)), 1, blobs.PKG_SIZE)
                fresh = self.pad._stream(cmd, blob, 2, blobs.PKG_SIZE)
                with patch.object(self.pad, "send", return_value=stale):
                    with self.assertRaises(blobs.ProtocolError):
                        read(self.pad, 2, retries=1)

                def send(_request, *, wait, until):
                    seen = []
                    for packet in stale + fresh:
                        seen.append(packet)
                        if until(seen):
                            break
                    return seen

                with patch.object(self.pad, "send", send):
                    self.assertEqual(read(self.pad, 2, retries=1).blob, blob)

    def test_either_bank_can_reply_but_a_transfer_cannot_span_banks(self):
        for cmd, read, blob in self.transfers:
            with self.subTest(command=cmd):
                for requested, reported in ((2, 6), (6, 2)):
                    packets = self.pad._stream(cmd, blob, reported, blobs.PKG_SIZE)
                    with patch.object(self.pad, "send", return_value=packets):
                        self.assertEqual(read(self.pad, requested, retries=1).blob, blob)
                        packets[-1] = packets[-1][:6] + bytes([requested]) + packets[-1][7:]
                        with self.assertRaises(blobs.ProtocolError):
                            read(self.pad, requested, retries=1)


if __name__ == "__main__":
    unittest.main()
