# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Execute a validated GPA6 plan on one claimed, family-qualified handle."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
import time
from typing import Any, Callable, Protocol, Sequence, TypeVar
import zlib

from .. import gpa6
from ..codecs.gpa6.blocks import RAM_BLOCKS
from ..codecs.gpa6.rules import BuildRules
from ..domain.gpa6_profile import Plan, Snapshot, matches_active_blocks
from . import journal


C = TypeVar("C", bound="Configuration")
C_co = TypeVar("C_co", bound="Configuration", covariant=True)
Blocks = dict[int, bytes]
Check = Callable[[], None]


R = TypeVar("R")


def read_retry(operation: Callable[..., R], *args: Any, **kwargs: Any) -> R:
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

    Both drivers call this after the last identity check. A4 Begin and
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


class Configuration(Protocol):
    def blocks(self) -> Blocks: ...
    def freeze(self) -> Snapshot: ...
    def copy(self: C) -> C: ...


@dataclass(frozen=True)
class WriteProtocol:
    """The family adapter owns the writer's permissions and dispatch guards."""
    writer: gpa6.Protocol
    check_identity: Callable[[], Any]
    read_ram: Callable[[int], bytes]
    build: BuildRules
    arm_step_guard: Callable[[Blocks, Check | None], None]
    recovery_required: bool = False


class WritePad(Protocol[C_co]):
    uid: str

    def snapshot(self) -> dict[str, Any]: ...
    def from_snapshot(self, capture: dict[str, Any]) -> C_co: ...
    def write_protocol(self, capture: dict[str, Any], *, check_cancelled: Check | None,
                       dispatched: Event | None) -> WriteProtocol: ...


def check_active(state: Sequence[int], slot: int, expected: Blocks, build: BuildRules) -> None:
    """A local remap or settings change can complete after the A3 sweep."""
    if not matches_active_blocks(state, slot, expected, mapping_crc=5 in expected and build.verify_mapping_crc,
                                 global_crc=build.verify_global_crc):
        raise gpa6.ReloadRequired("Active slot, settings or mapping changed. Reload the active profile.")


def check_ram(reader: gpa6.Protocol, slot: int, expected: Blocks) -> None:
    """A1 misses lighting and motor edits. Check XMUL last for late remaps."""
    # Standalone A0 edits guard just their global block. Full transactions
    # are checked separately and may never omit a domain.
    if expected.keys() != RAM_BLOCKS.keys() and expected.keys() != {1}:
        raise ValueError("Expected complete profile RAM or one global block")
    for ram in (4, 6, 1, 5):
        if ram not in expected:
            continue
        data = expected[ram]
        if reader.ram_info(ram) != (slot, len(data), zlib.crc32(data)):
            raise gpa6.ReloadRequired(f"{RAM_BLOCKS[ram]} changed or active slot changed. Reload the active profile.")


def _blocks(capture: dict[str, Any]) -> Blocks:
    return {entry["ram_id"]: bytes.fromhex(entry["data_hex"]) for entry in capture["blocks"].values()}


def execute(pad: WritePad[C], capture: dict[str, Any], plan: Plan, *,
            publish_recovery: Callable[[C], object] | None = None,
            check_cancelled: Check | None = None, cancelled: Event | None = None,
            dispatched: Event | None = None) -> C:
    """Keep publication, reversible effects, deferred Save and final read under one claim.

    The caller has already checked the model and built a family-specific plan.
    An Apex portable profile omits globals, but a full-profile transaction
    still guards them. No profile write is permitted to implicitly select a slot.
    """
    before = pad.from_snapshot(capture)
    slot = plan.before.slot
    if slot is None or pad.uid != plan.before.uid or not before.freeze().same_baseline(plan.before):
        raise gpa6.ReloadRequired("Configuration or slot changed before write. No changes were sent.")
    initial = _blocks(capture)
    if initial.keys() != RAM_BLOCKS.keys() or set(plan.required_reads) != initial.keys():
        raise ValueError("A full profile write requires all four active RAM blocks")
    expected = {**initial, **plan.wanted.blocks()}
    port = pad.write_protocol(capture, check_cancelled=cancellation(check_cancelled, cancelled),
                              dispatched=dispatched)
    if plan.steps or plan.save:
        if port.recovery_required and publish_recovery is None:
            raise ValueError("A recovery backup is required before writing")
        if publish_recovery is not None:
            publish_recovery(before.copy())

    journal.write_profile_steps(
        port.writer, slot, initial, plan.steps, check_identity=port.check_identity,
        read_ram=port.read_ram, save=plan.save, verify_staged=port.build.verify_staged,
        arm_step_guard=port.arm_step_guard, verify_mapping_crc=port.build.verify_mapping_crc)

    # A7 may already be queued. A failed or mismatched final read can never
    # justify repeating it or reversing the preceding verified RAM changes.
    try:
        port.check_identity()
        final = pad.snapshot()
        verified = pad.from_snapshot(final)
        state = (final["active_slot"], *final["slot_crc16"], final["global_crc16"])
        check_active(state, slot, expected, port.build)
    except Exception as exc:
        raise gpa6.ReloadRequired(f"Write verification failed. Reload before continuing. {exc}") from exc
    if _blocks(final) != expected or not verified.freeze().same_baseline(plan.wanted):
        raise gpa6.ReloadRequired("Configuration changed after write. Reload before continuing.")
    return verified
