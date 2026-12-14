# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Legacy vendor reports with the report ID included.

Effect commands count only the payload. Checksummed config commands count
the command and length bytes too. The unnumbered 2401 interface translates
the report ID at the transport boundary.
"""
from typing import Callable, Sequence

from .layout import CMD_SAVE_SWITCH

# NewXInput moves 20 bytes per packet; older protocols use 10.
PKG_SIZE = 20
PACKET_LEN = 32
MAGIC1 = 0x5A
MAGIC2 = 0xA5
REPORT_ID_OUT = 0x03


class ProtocolError(Exception):
    """An incomplete or unexpected legacy packet or configuration."""


def checksum(buf: Sequence[int], start: int, end: int) -> int:
    """8-bit sum over [start, end). Matches Flydigi ByteExtension.Crc."""
    return sum(buf[start:end]) & 0xFF


def build(cmd_id: int, payload: bytes = b"") -> bytearray:
    buf = bytearray(PACKET_LEN)
    buf[0] = REPORT_ID_OUT
    buf[1] = MAGIC1
    buf[2] = MAGIC2
    buf[3] = cmd_id
    buf[4] = len(payload)
    buf[5:5 + len(payload)] = payload
    return buf


def checksummed(cmd_id: int, payload: bytes = b"") -> bytearray:
    """Build a config command with the checksum at 3 + length."""
    buf = build(cmd_id, payload)
    length = len(payload) + 2
    buf[4] = length
    buf[3 + length] = checksum(buf, 3, 3 + length)
    return buf


def ack_ok(reply: bytes, cmd_id: int) -> bool:
    """Interpret a report as Flydigi's ParseAckData does."""
    return bool(reply and len(reply) >= 7 and reply[3] == cmd_id and reply[6] == 1)


def acked(cmd_id: int) -> Callable[[Sequence[bytes]], bool]:
    """Stop collecting reports once the latest one is the expected ACK."""
    def check(replies: Sequence[bytes]) -> bool:
        return ack_ok(replies[-1], cmd_id)
    return check


def build_save_switch(cfg_id: int, version: int) -> bytearray:
    """171's frame, which Flydigi's own builder writes inconsistently.

    The length byte says 4, exactly as command 166's does -- and 166 carries two
    payload bytes with its checksum at 7. 171 carries *three*: the version, then
    the target slot at offset 7, where 166 puts the checksum. The checksum then
    lands at 8, over `Crc(3, 3 + length)` -- a range that stops at 6 and so
    excludes the slot id it is supposed to protect.

    Reproduced literally rather than corrected. The pad answers the bytes it is
    sent and not the arithmetic behind them, and a frame this module built
    "properly" -- length 5, checksum covering the slot -- would be a different
    packet from the one Space Station is known to get an ACK for.
    """
    buf = build(CMD_SAVE_SWITCH)
    buf[4] = 4
    buf[5] = version & 0xFF
    buf[6] = (version >> 8) & 0xFF
    buf[7] = cfg_id
    buf[8] = checksum(buf, 3, 7)
    return buf
