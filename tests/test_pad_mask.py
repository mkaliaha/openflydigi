#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exercise the mask protocol and inode restoration without host devices."""
import os
from pathlib import Path
import socket
import stat
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydigi import pad_mask
from tools import privileged


class MaskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pad = Path(tmp.name) / 'selected'
        self.other = self.pad.with_name('other')
        for path in (self.pad, self.other):
            path.touch(mode=0o600)
        self.fd = os.open(self.pad, os.O_RDONLY)
        self.addCleanup(os.close, self.fd)

    def modes(self):
        return tuple(stat.S_IMODE(p.stat().st_mode) for p in (self.pad, self.other))

    def serve(self, apply):
        client, server = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        client.settimeout(3)
        patched = patch.object(privileged, '_mask', side_effect=apply)
        patched.start()
        self.addCleanup(patched.stop)
        self.addCleanup(server.close)
        worker = threading.Thread(target=privileged._serve, args=(server,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(client.close)
        return pad_mask.PhysicalMask(client, lambda _: None), worker

    @staticmethod
    def restrict_source(source, held):
        fd = os.dup(source)
        held.callback(os.close, fd)
        privileged._restrict(fd, held)

    def test_disconnect_rebind_and_relay_death_restore_only_selected_inode(self):
        mask, helper = self.serve(self.restrict_source)
        mask.hide(self.fd)
        self.assertEqual(self.modes(), (0, 0o600))
        mask.restore()
        self.assertEqual(self.modes(), (0o600, 0o600))
        mask.hide(self.fd)
        self.pad.rename(self.pad.with_suffix('.removed'))
        self.pad.touch(mode=0o400)
        mask.channel.close()  # abrupt relay exit, no restore message
        helper.join(2)
        self.assertFalse(helper.is_alive())
        self.assertEqual(stat.S_IMODE(os.fstat(self.fd).st_mode), 0o600)
        self.assertEqual(self.modes(), (0o400, 0o600))

    def test_partial_mask_rolls_back_before_reporting_failure(self):
        def incomplete(source, held):
            self.restrict_source(source, held)
            raise ValueError('controller disconnected')
        mask, _ = self.serve(incomplete)
        with self.assertRaisesRegex(RuntimeError, 'controller disconnected'):
            mask.hide(self.fd)
        self.assertFalse(mask.active)
        self.assertEqual(self.modes(), (0o600, 0o600))

    def test_unexpected_peer_exit_is_detected_before_reconnect(self):
        client, helper = socket.socketpair(type=socket.SOCK_SEQPACKET)
        with client, helper:
            mask = pad_mask.PhysicalMask(client, lambda _: None)
            helper.close()
            with self.assertRaisesRegex(RuntimeError, "helper exited"):
                mask.check()

    def test_duplicate_hide_and_truncated_requests_restore_before_failure(self):
        mask, _ = self.serve(self.restrict_source)
        mask.hide(self.fd)
        for command in (b"hide", b"hide" + bytes(32)):
            socket.send_fds(mask.channel, [command], [self.fd])
            self.assertIn(b"mask request", mask.channel.recv(1024))
            self.assertEqual(self.modes(), (0o600, 0o600))

    def test_helper_refuses_an_unrelated_open_file(self):
        with self.assertRaisesRegex(ValueError, 'open gamepad device'):
            privileged._source(self.fd)


if __name__ == '__main__':
    unittest.main()
