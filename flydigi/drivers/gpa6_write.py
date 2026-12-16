# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Read retries, cancellation and last-moment checks for GPA6 mutations."""
from __future__ import annotations

from threading import Event
import time
from typing import Any, Callable, Sequence, TypeVar
import zlib

from .. import gpa6
from ..codecs.gpa6.blocks import RAM_BLOCKS
from ..codecs.gpa6.rules import BuildRules
from ..domain.gpa6_profile import matches_active_blocks
from .gpa6_capture import Blocks

Check = Callable[[], None]


R = TypeVar("R")


def read_retry(operation: Callable[..., R], /, *args: Any, **kwargs: Any) -> R:
    """Retry unanswered read-only operations. Never replay a mutation or a stale review."""
    for _ in range(2):
        try:
            return operation(*args, **kwargs)
        except gpa6.ReplyTimeout:
            time.sleep(.05)
    return operation(*args, **kwargs)


def cancellation(check: Check | None, retired: Event | None) -> Check:
    """Honor both the owner's selection and a per-request retirement signal."""
    def verify() -> None:
        if check is not None:
            check()
        if retired is not None and retired.is_set():
            raise gpa6.ProtocolError("Profile operation cancelled before transmission")
    return verify


class MutationGate:
    """Check cancellation through staging, then finish verification and rollback.

    Both drivers call this after checking the destination. A4 Begin and
    chunks still permit cancellation. Abort bypasses the gate entirely.
    Only a commit, direct command or Save may change the reviewed state.
    """

    def __init__(self, check_cancelled: Check | None, dispatched: Event | None) -> None:
        self._check_cancelled = check_cancelled
        self._dispatched = dispatched
        self._record: Check | None = None

    def arm(self, record: Check | None) -> None:
        self._record = record

    def before_send(self, *, staging: bool) -> None:
        if self._check_cancelled is not None:
            self._check_cancelled()
        if staging:
            return
        self._check_cancelled = None
        if self._dispatched is not None:
            self._dispatched.set()
            self._dispatched = None
        if self._record is not None:
            self._record()
            self._record = None


def check_active(state: Sequence[int], slot: int, expected: Blocks, build: BuildRules) -> None:
    """A local remap or settings change can complete after the A3 sweep."""
    if not matches_active_blocks(state, slot, expected, mapping_crc=5 in expected and build.verify_mapping_crc,
                                 global_crc=build.verify_global_crc):
        raise gpa6.ReloadRequired("Active slot, settings or mapping changed. Reload the active profile.")


def check_ram(reader: gpa6.Protocol, slot: int, expected: Blocks, *, motors_first: bool = False) -> None:
    """A1 misses lighting and motor edits. Check XMUL last for late remaps."""
    # The editor requires the exact set bound by the review at dispatch.
    if not expected or not expected.keys() <= RAM_BLOCKS.keys():
        raise ValueError("Expected known profile RAM")
    # A4 starts by checking lighting or mapping. Avoid an identical A3
    # immediately afterwards on a full-slot write.
    order = (6, 4, 1, 5) if motors_first else (4, 6, 1, 5)
    for ram in order:
        if ram not in expected:
            continue
        data = expected[ram]
        if reader.ram_info(ram) != (slot, len(data), zlib.crc32(data)):
            raise gpa6.ReloadRequired(f"{RAM_BLOCKS[ram]} changed or active slot changed. Reload the active profile.")
