# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Client connection for a standalone DualSense controller process."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager, suppress
import os
import socket
import threading
import time
from typing import Iterator, Protocol

from .. import device, ds5, ds5_session, ds5_usb, evdev
from .relay_protocol import (BUSY, HELLO, HID, MASKED, MAX_BYTES, MAX_LATENCY, NODES,
                             PCM, PCM_FRAME, TIMED, MaskedHandles, peer_pid)
from .relay_workers import RelayWorker, Wakeup


class FeedbackSink(Protocol):
    """USB callbacks enqueue only. Rendering and physical writes belong to the pad worker."""

    def on_output(self, data: bytes, received_at: float, /) -> None: ...

    def on_audio(self, pcm: bytes, received_at: float, /) -> None: ...


class FeedbackPort:
    """Deliver incoming reports to this client and retain a bounded diagnostic sample."""

    def __init__(self, *, meter: bool = False) -> None:
        self._lock = threading.Lock()
        self._sink: FeedbackSink | None = None
        self._meter: deque[tuple[float, bytes]] = deque(maxlen=8 if meter else 0)
        self.peak_audio = self.reports = 0
        self.haptic_urbs = 0

    def bind(self, sink: FeedbackSink | None) -> None:
        with self._lock:
            self._sink = sink

    def on_output(self, data: bytes, received_at: float) -> None:
        with self._lock:
            self.reports += 1
            if self._sink is not None:
                self._sink.on_output(data, received_at)

    def on_audio(self, pcm: bytes, received_at: float) -> None:
        with self._lock:
            self.haptic_urbs += 1
            if self._sink is not None:
                self._sink.on_audio(pcm, received_at)
            if self._meter.maxlen:
                self._meter.append((received_at, pcm))
                self.peak_audio = max(self.peak_audio, len(self._meter))

    def meter_blocks(self) -> list[bytes]:
        with self._lock:
            now = time.monotonic()
            blocks = [data for stamp, data in self._meter if now - stamp <= MAX_LATENCY]
            self._meter.clear()
            return blocks


class Nodes:
    """Client copies of a single masked generation, replaced on physical reconnect."""

    def __init__(self) -> None:
        self._fds: MaskedHandles | None = None
        self._lock = threading.Lock()
        self._changed = False

    @property
    def changed(self) -> bool:
        with self._lock:
            return self._changed

    def replace(self, fds: list[int]) -> None:
        try:
            handles = MaskedHandles(*fds) if fds else None
        except TypeError as exc:
            raise ValueError("Invalid masked controller handles") from exc
        with self._lock:
            if self._fds:
                for fd in self._fds.descriptors():
                    os.close(fd)
            self._fds = handles
            # The input owner, not the receiver, retires the duplicates it
            # selects on. No worker may open part of the next set in between.
            self._changed = True

    def _current(self) -> MaskedHandles:
        if self._changed or self._fds is None:
            raise device.DeviceNotFound("Waiting for masked controller")
        return self._fds

    def _get(self, fd: int) -> tuple[int, str]:
        path = os.readlink(f"/proc/self/fd/{fd}")
        if not os.path.samestat(os.fstat(fd), os.stat(path)):
            raise device.DeviceNotFound("Masked device changed")
        return fd, path

    def begin_open(self) -> str:
        """Select the latest set after the input owner drops its previous one."""
        with self._lock:
            self._changed = False
            return self._get(self._current().control)[1]

    def controller(self, *, motion: bool = False) -> device.Controller:
        with self._lock:
            handles = self._current()
            fd, path = self._get(handles.motion if motion else handles.control)
            return device.Controller(path, fd=fd)

    def reader(self) -> evdev.Reader:
        with self._lock:
            fd, path = self._get(self._current().gamepad)
            return evdev.Reader(path, fd=fd)

    def rumble_fd(self, path: str) -> int:
        with self._lock:
            rumble = self._current().rumble
            if rumble is None:
                raise PermissionError(13, "No writable gamepad handle")
            fd, current = self._get(rumble)
            if current != path:
                raise OSError("Selected gamepad changed")
            return os.dup(fd)


def _receive(peer: socket.socket, nodes: Nodes, *, greeting: bool = False) -> bytes:
    packet, fds, flags, _ = socket.recv_fds(
        peer, MAX_BYTES + TIMED.size, len(MaskedHandles._fields), socket.MSG_CMSG_CLOEXEC)
    try:
        for fd in fds:
            os.set_inheritable(fd, False)
        if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
            raise ValueError("Truncated DualSense packet")
        if greeting:
            if packet == BUSY:
                raise ValueError("Another controller is already attached to this proxy")
            if packet not in (HELLO, MASKED):
                raise ValueError("Incompatible DualSense proxy")
        if packet == (MASKED if greeting else NODES):
            nodes.replace(fds)
            fds = []
        elif fds:
            raise ValueError("Unexpected controller handles")
        return packet
    finally:
        for fd in fds:
            os.close(fd)


class Client:
    """Bidirectional transport only. No USB server, device type or renderer selection."""

    def __init__(self, peer: socket.socket, selector: str, wake: Wakeup, nodes: Nodes | None, meter: bool) -> None:
        self.selector = selector.lower()
        self.nodes = nodes
        self.wake = wake
        self.port = FeedbackPort(meter=meter)
        self._peer = peer
        self._receiver = RelayWorker("DualSense connection", self._receive, unblock=self._shutdown)
        self._receiver.on_exit = wake.notify

    def _shutdown(self) -> None:
        # Wake recv without signalling release to the proxy. connect()
        # closes the socket after the client record and handles are gone.
        with suppress(OSError):
            self._peer.shutdown(socket.SHUT_RD)

    @contextmanager
    def receive(self, sink: FeedbackSink) -> Iterator[None]:
        self.port.bind(sink)
        try:
            self._receiver.start()
            yield
        finally:
            self._receiver.close()
            self.port.bind(None)

    def _receive(self) -> None:
        while not self._receiver.cancelled.is_set():
            packet = (_receive(self._peer, self.nodes) if self.nodes is not None
                      else self._peer.recv(MAX_BYTES + TIMED.size))
            if not packet:
                self._receiver.cancelled.set()
                return
            if packet == NODES:
                continue
            if len(packet) < TIMED.size:
                raise ValueError("Truncated DualSense feedback packet")
            kind, stamp = TIMED.unpack_from(packet)
            received_at = stamp / 1_000_000_000
            if kind == HID:
                self.port.on_output(packet[TIMED.size:], received_at)
            elif kind == PCM:
                size = len(packet) - TIMED.size
                if not size or size % PCM_FRAME:
                    raise ValueError("Invalid DualSense audio packet")
                if time.monotonic() - received_at <= MAX_LATENCY:
                    self.port.on_audio(packet[TIMED.size:], received_at)
            else:
                raise ValueError("Unknown DualSense proxy packet")

    def check(self) -> None:
        self._receiver.check()
        if self._receiver.done.is_set():
            raise KeyboardInterrupt  # proxy stopped, run normal physical cleanup

    def send_input(self, report: bytes) -> bool:
        try:
            self._peer.send(report, socket.MSG_DONTWAIT)
            return True
        except BlockingIOError:
            return False  # The next poll sends current state. Never queue a backlog.
        except (BrokenPipeError, ConnectionResetError):
            raise KeyboardInterrupt from None

    def gamepad_node(self) -> tuple[str | None, str | None]:
        mac = ds5.pairing_address(self.selector)[::-1].hex(":")
        return evdev.find_device(vendor=ds5_usb.VENDOR_ID, product=ds5_usb.PRODUCT_ID,
                                 axes=True, uniq=mac, name="Wireless Controller")


@contextmanager
def connect(selector: str, *, meter: bool = False) -> Iterator[Client]:
    """Open a running user proxy without touching USB/IP or asking for privileges."""
    record = ds5_session.current(selector)
    if not record.get("usb"):
        raise ValueError("No DualSense proxy is running for this UUID")
    nodes = Nodes()
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer, Wakeup() as wake:
        try:
            peer.settimeout(4)
            peer.connect(str(ds5_session.endpoint(selector, ".usb")))
            if peer_pid(peer) != record["pid"]:
                raise ValueError("DualSense proxy changed during attachment")
            hello = _receive(peer, nodes, greeting=True)
            peer.settimeout(None)
            yield Client(peer, selector, wake, nodes if hello == MASKED else None, meter)
        finally:
            nodes.replace([])
