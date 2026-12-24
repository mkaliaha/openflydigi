# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Temporarily deny new opens of one physical Apex's Linux device nodes.

The relay opens and verifies its handles before sending one to the helper.
Only the helper retains root. It derives every pathname from kernel sysfs,
keeps the original inodes open for restoration, and restores them on socket
EOF even when the unprivileged relay is killed. No persistent udev rules.
"""
import select
import socket
import time


class MaskRejected(RuntimeError):
    """The helper rejected a request and rolled back any partial mask."""


class PhysicalMask:
    def __init__(self, channel, log):
        self.channel = channel
        self.log = log
        self.active = False
        self.changed = None
        self._next_check = 0.0
        self._poll = select.poll()
        self._poll.register(channel, select.POLLHUP | select.POLLERR)

    def check(self):
        """End the session if masking disappears while a pad is idle."""
        now = time.monotonic()
        if now >= self._next_check:
            self._next_check = now + 1
            if self._poll.poll(0):
                self.active = False
                raise RuntimeError("Physical controller mask helper exited")

    def hide(self, fd):
        if not self.active:
            socket.send_fds(self.channel, [b'hide'], [fd])
            self._confirm()
            self.active = True
            if self.changed:
                self.changed(masked=True)
            self.log('Physical controller masked for new opens')

    def restore(self):
        if self.active:
            self.channel.sendall(b'show')
            self._confirm()
            self.active = False
            if self.changed:
                self.changed(masked=False)

    def _confirm(self):
        reply = self.channel.recv(1024)
        if not reply:
            raise RuntimeError('Physical controller mask: helper exited')
        if reply != b'ok':
            raise MaskRejected('Physical controller mask: ' + reply.decode())
