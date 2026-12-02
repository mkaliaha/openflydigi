#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Space Station legacy frames over the Vader 5 Pro receiver."""
from collections import deque
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import blobs, device, gpa6, identity, mapping, registry


DESCRIPTOR = bytes.fromhex("06 a0 ff 09 01 a1 01 75 08 95 20 91 02 81 02 c0")
INFO = bytes.fromhex("5a a5 01 01 00 82 02 00 00 00 00 05 45 01 00 71 44 04 67").ljust(31, b"\0") + b"\x27"
UID = bytes(range(13))


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.path = stack.enter_context(tempfile.NamedTemporaryFile()).name
        self.drop_next = 0
        self.frames = []
        self.pending = deque()
        stack.enter_context(patch.object(device, "hid_ids", return_value=(device.VID, 0x2401)))
        stack.enter_context(patch.object(device, "hid_name", return_value="Flydigi Vader 5 Pro"))
        stack.enter_context(patch.object(device, "open", create=True,
                                         side_effect=lambda *args: BytesIO(DESCRIPTOR)))
        stack.enter_context(patch.object(device.os, "write", side_effect=self.write))
        stack.enter_context(patch.object(device.os, "read", side_effect=lambda *_: self.pending.popleft()))
        stack.enter_context(patch.object(device.select, "select", side_effect=self.ready))

    def ready(self, readers, writers, errors, timeout):
        if not self.pending and timeout:
            time.sleep(timeout)
        return (readers if self.pending else []), [], []

    def write(self, fd, frame):
        previous = self.frames[-1] if self.frames else None
        self.frames.append(frame)
        self.assertEqual(len(frame), 32)
        self.assertEqual(frame[:3], b"\x00\x5a\xa5")
        end = 3 + frame[4]
        self.assertEqual(frame[end], sum(frame[3:end]) & 255)
        cmd = frame[3]
        if self.drop_next:
            self.drop_next -= 1
            return len(frame)
        if previous == frame and cmd == device.CMD_GET_INFO:
            return len(frame)  # firmware remembers the last read across opens
        if cmd == device.CMD_GET_INFO:
            self.pending.append(INFO)
        else:
            body = {identity.CMD_READ_UID: UID, identity.CMD_READ_NICKNAME: b"Desk"}.get(cmd, b"")
            self.pending.append((bytes((0x5a, 0xa5, cmd, 1, 0)) + body).ljust(32, b"\0"))
        return len(frame)

    def test_device_registry_and_reopened_receiver(self):
        for deep in (False, False, True):
            entry = registry.probe(self.path, registry.KIND_PAD, deep=deep)
            self.assertIsNone(entry["error"])
            self.assertEqual((entry["code"], entry["firmware"], entry["battery"]), ("f5", "7.1.4.4", 5))
            self.assertTrue(entry["supported"])
        self.assertEqual((entry["nickname"], entry["uid"]), ("Desk", UID.hex()))
        self.assertEqual([frame[3] for frame in self.frames[:4]], [1, 1, 16, 1])

    def test_writes_retain_legacy_bytes_and_retry_only_missing_acks(self):
        with device.Controller(self.path) as ctrl:
            self.assertEqual(ctrl.dialect, "legacy")
            packet = blobs.build(mapping.CMD_WRITE_MACROS_PACK, bytes([1]) + bytes(range(20)))
            self.drop_next = 1
            self.assertTrue(ctrl.send(packet, wait=0.01, until=blobs.answers(packet[3])))
            self.assertEqual(self.frames, [b"\0" + packet[1:]] * 2)
            self.frames.clear()
            self.drop_next = 3
            self.assertFalse(ctrl.send(packet, wait=0.01, until=blobs.answers(packet[3])))
            self.assertEqual(len(self.frames), 3)
            ctrl.send(packet, wait=0)
            self.assertEqual(len(self.frames), 4)

    def test_shared_pid_and_report_shape(self):
        with patch.object(device, "hid_name", return_value="Flydigi APEX6"), device.Controller(self.path) as ctrl:
            self.assertEqual(ctrl.dialect, "gpa6")
        for extra in ("95 40", "85 04"):
            desc = DESCRIPTOR[:-3] + bytes.fromhex(extra) + DESCRIPTOR[-3:]
            with patch.object(device, "open", create=True, side_effect=lambda *args: BytesIO(desc)), self.assertRaises(gpa6.ProtocolError):
                device.Controller(self.path)


if __name__ == "__main__":
    unittest.main()
