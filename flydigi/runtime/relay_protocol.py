# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Local sockets and packets shared by the USB proxy and controller clients."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import struct
from typing import Iterator, NamedTuple, Optional

HELLO = b"DS5/1"
MASKED = HELLO + b" masked"
BUSY = b"busy"
NODES = b"M"
HID = b"H"
PCM = b"A"
TIMED = struct.Struct("<cQ")  # HID or PCM tag and monotonic USB receipt time in ns

# The DualSense's interrupt IN endpoint declares bInterval 6, i.e. 32 microframes
# = 4 ms. Offering a report more often than the host polls just wastes work; a
# parked URB is the only thing that can carry one.
REPORT_INTERVAL = 0.004

PCM_FRAME = 8  # four signed 16-bit channels at 48 kHz
MAX_LATENCY = 0.040
MAX_BYTES = round(48_000 * MAX_LATENCY) * PCM_FRAME

_CREDENTIALS = struct.Struct("iII")


class MaskedHandles(NamedTuple):
    """SCM_RIGHTS order for the masked greeting and subsequent M packets."""

    control: int
    gamepad: int
    motion: int
    rumble: Optional[int] = None

    def descriptors(self) -> list[int]:
        return [fd for fd in self if fd is not None]


def peer_pid(sock: socket.socket) -> int:
    data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _CREDENTIALS.size)
    pid, uid, _ = _CREDENTIALS.unpack(data)
    if uid != os.getuid():
        raise PermissionError("DualSense connection belongs to another user")
    return pid


@contextmanager
def listen(path: Path) -> Iterator[socket.socket]:
    """The owner holds its UUID lock through stale socket removal and cleanup."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        if path.is_socket():
            path.unlink()
        listener.bind(str(path))
        try:
            path.chmod(0o600)
            listener.setblocking(False)
            listener.listen(4)
            yield listener
        finally:
            path.unlink(missing_ok=True)
