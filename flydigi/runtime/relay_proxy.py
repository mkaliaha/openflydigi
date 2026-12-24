# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One independent controller connection to a local DualSense."""
from __future__ import annotations

from contextlib import suppress
import fcntl
import os
import socket
import threading
import time

from .relay_protocol import BUSY, HELLO, HID, MASKED, MAX_BYTES, NODES, PCM, PCM_FRAME, TIMED, peer_pid


def pcm_payload(data: bytes, packets: list[tuple[int, int, int, int]]) -> bytes:
    """Validate USB OUT descriptors and keep the latest complete PCM frames."""
    # Linux initializes status to -EXDEV and actual_length to zero on submit.
    # Only offsets and requested lengths describe the audio, excluding padding.
    end = total = 0
    for offset, length, _, _ in packets:
        if offset < end or length < 0 or length % PCM_FRAME or offset + length > len(data):
            return b""
        end = offset + length
        total += length
    skip = max(0, total - MAX_BYTES)
    chunks = []
    for offset, length, _, _ in packets:
        trim = min(skip, length)
        skip -= trim
        if length > trim:
            chunks.append(data[offset + trim:offset + length])
    return b"".join(chunks)


class ControllerPort:
    """USB callbacks never wait for a client. A fresh socket starts with no queued output."""

    def __init__(self) -> None:
        self.peer: socket.socket | None = None
        self.draining = False
        self._lock = threading.Lock()
        self._nodes: list[int] | None = None

    def accept(self, listener: socket.socket) -> int | None:
        try:
            peer, _ = listener.accept()
        except (BlockingIOError, ConnectionAbortedError):
            return None
        try:
            pid = peer_pid(peer)
            peer.setblocking(False)
            if self.peer is not None:
                peer.send(BUSY)
                return None
            with self._lock:
                if self._nodes is None:
                    peer.send(HELLO)
                else:
                    # SCM_RIGHTS shares open file descriptions. Restore the
                    # nonblocking reads and release any previous client's lock.
                    for fd in self._nodes:
                        os.set_blocking(fd, False)
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    socket.send_fds(peer, [MASKED], self._nodes)
                self.draining = False
                self.peer = peer
            return pid
        except OSError:
            return None
        finally:
            if self.peer is not peer:
                peer.close()

    def close(self) -> None:
        with self._lock:
            if self.peer is not None:
                self.peer.close()
                self.peer = None

    def end_output(self) -> None:
        with self._lock:
            if self.peer is not None:
                self._end_output(self.peer)

    def _end_output(self, peer: socket.socket) -> None:
        # EOF asks the controller to clean up. Keep the read side open until
        # it releases the pad. SHUT_RDWR would manufacture a local EOF and
        # let the next client unlock and reuse still-active masked handles.
        self.draining = True
        with suppress(OSError):
            peer.shutdown(socket.SHUT_WR)

    def _send(self, peer: socket.socket, packet: bytes) -> None:
        with self._lock:
            # USB can finish preparing a packet after its client detached.
            if peer is not self.peer or self.draining:
                return
            try:
                peer.send(packet)
            except OSError as exc:
                if isinstance(exc, BlockingIOError) and packet.startswith(PCM):
                    return  # Drop late audio instead of stalling USB.
                # A lost trigger release cannot be recovered by a later packet.
                self._end_output(peer)

    def nodes_changed(self, fds: list[int]) -> None:
        with self._lock:
            self._nodes = fds
            peer = self.peer
            if peer is not None and not self.draining:
                try:
                    socket.send_fds(peer, [NODES], fds)
                except OSError:
                    self._end_output(peer)

    def on_output(self, data: bytes) -> None:
        peer = self.peer
        if peer is not None:
            self._send(peer, TIMED.pack(HID, time.monotonic_ns()) + data)

    def on_haptics(self, data: bytes, packets: list[tuple[int, int, int, int]]) -> None:
        peer = self.peer
        if peer is None:
            return
        received_at = time.monotonic_ns()
        pcm = pcm_payload(data, packets)
        if pcm:
            self._send(peer, TIMED.pack(PCM, received_at) + pcm)
