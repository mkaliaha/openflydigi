# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Deterministic editor transitions for verified controller data.

Each editor owns one session. Only immutable snapshots cross this boundary.
An adapter may cache a mutable view to drive controls. It publishes the new
snapshot when an edit finishes and projects the returned draft on completion.
No queued work runs here and an operation token is opaque to this module.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Sequence, Union

from .gpa6_profile import Snapshot

Value = Union[bytes, Snapshot]


class Observation(Enum):
    """What to do with A1 after checking the sender and request ownership."""
    IGNORE = "ignore"
    AWAY = "away"
    READ = "read"


class Review(Enum):
    KEEP = "keep"
    REPLACE = "replace"
    MERGE = "merge"
    AWAY = "away"
    CONFLICT = "conflict"


class Recovery(str, Enum):
    NORMAL = ""
    AWAY = "away"
    VERIFY = "verify"
    CONFLICT = "conflict"
    RELOAD = "reload"


@dataclass(frozen=True, eq=False)
class Submission:
    serial: int
    generation: int
    uid: str
    slot: int
    raw: int
    revision: int
    baseline: Value | None
    candidate: Value | None
    token: object


@dataclass(frozen=True)
class Merge:
    draft: Snapshot
    replaced: frozenset[int]
    conflicting: frozenset[int]

    @property
    def mapping_replaced(self) -> bool:
        return 5 in self.replaced

    @property
    def lighting_replaced(self) -> bool:
        return 4 in self.replaced


def reconcile(baseline: Snapshot, draft: Snapshot, observed: Snapshot, *,
              submitted: Snapshot | None = None, written: tuple[int, ...] = (),
              before: Snapshot | None = None, child_dirty: bool = False) -> Merge:
    """Merge whole GPA6 domains. Never splice independently edited XMUL bytes.

    A widened save can normalize an *unsubmitted* block. The pre-write
    snapshot distinguishes normalization from an external edit to that block.
    """
    for value in (draft, observed, submitted, before):
        if value is not None and (value.uid, value.slot) != (baseline.uid, baseline.slot):
            raise ValueError("A write result cannot change controller or profile")
    if written and submitted is None:
        raise ValueError("Missing submitted draft")
    prior = baseline.blocks()
    current = draft.blocks()
    seen = observed.blocks()
    external = before.blocks() if before is not None else seen
    requested = submitted.blocks() if submitted else {}
    if seen.keys() != prior.keys() or current.keys() != prior.keys() or external.keys() != prior.keys():
        raise ValueError("Incomplete profile snapshot")
    replaced: set[int] = set()
    conflicting: set[int] = set()
    for ram, actual in seen.items():
        local = current[ram]
        if ram in written:
            if local == requested[ram]:
                current[ram] = actual
                replaced.add(ram)
        elif local == actual:
            continue
        elif prior[ram] == local and not (ram == 5 and child_dirty):
            current[ram] = actual
            replaced.add(ram)
        elif actual != prior[ram] and external[ram] != prior[ram]:
            conflicting.add(ram)
    return Merge(replace(observed, values=tuple(sorted(current.items()))),
                 frozenset(replaced), frozenset(conflicting))


@dataclass
class EditSession:
    """One current target, with an independent staging ledger for each raw bank."""

    byte_domain: int = 5
    uid: str = ""
    generation: int = 0
    revision: int = 0
    slot: int = -1
    raw: int = -1
    active: int = -1
    recovery: Recovery = Recovery.NORMAL
    baseline: Value | None = None
    draft: Value | None = None
    saved: bool = True
    staged: dict[int, bytes] = field(default_factory=dict)
    child_dirty: bool = False
    dirty_domains: frozenset[int] = frozenset()
    pending: Submission | None = None
    probe: Submission | None = None
    _serial: int = 0

    @property
    def dirty(self) -> bool:
        return bool(self.dirty_domains or self.child_dirty)

    @property
    def request(self) -> object | None:
        return self.pending.token if self.pending is not None else None

    def invalidate(self) -> None:
        """Invalidate decodes *before* handing out a mutable editor view."""
        self.revision += 1

    def select(self, uid: str, *, retain: bool = False) -> None:
        """A new connection invalidates submissions even on an A → B → A trip."""
        if retain and uid != self.uid:
            raise ValueError("Cannot retain another controller's draft")
        self.generation += 1
        self.uid = uid
        self.active = -1
        self.pending = self.probe = None
        if retain:
            self.invalidate()
            if self.baseline is not None:
                self.failed()
        else:
            self.staged.clear()
            self.recovery = Recovery.NORMAL
            self.browse(-1)

    def browse(self, slot: int) -> None:
        self.slot = slot
        self.raw = -1
        self.pending = self.probe = None
        self.baseline = self.draft = None
        self.dirty_domains = frozenset()
        self.child_dirty = False
        self.saved = True
        self.invalidate()

    def opened(self, value: Value, slot: int, raw: int, *, contents: bytes | None = None) -> None:
        if isinstance(value, Snapshot):
            if (self.uid and value.uid != self.uid) or value.slot != slot:
                raise ValueError("Profile belongs to a different target")
            self.uid = value.uid
        self.slot, self.raw = slot, raw
        self.pending = self.probe = None
        self.baseline = self.draft = value
        self.dirty_domains = frozenset()
        self.child_dirty = False
        self.recovery = Recovery.NORMAL
        self.saved = contents is None or self.staged.get(raw) != contents
        if self.saved:
            self.staged.pop(raw, None)
        self.invalidate()

    def edited(self, draft: Value | None, *, child_dirty: bool = False) -> None:
        # Multiple edits to an unfinished child draft keep its dirty bit
        # set without changing the enclosing profile bytes.
        if draft != self.draft or child_dirty or self.child_dirty:
            self.invalidate()
        self.draft, self.child_dirty = draft, child_dirty
        if isinstance(draft, Snapshot) and isinstance(self.baseline, Snapshot):
            prior = self.baseline.blocks()
            self.dirty_domains = frozenset(ram for ram, value in draft.values if value != prior[ram])
        else:
            self.dirty_domains = (frozenset((self.byte_domain,))
                                  if draft is not None and draft != self.baseline else frozenset())

    def submit(self, token: object, candidate: Value | None = None, *, background: bool = False) -> Submission:
        if self.pending is not None or self.probe is not None:
            raise ValueError("An operation is already in flight")
        self._serial += 1
        job = Submission(self._serial, self.generation, self.uid, self.slot, self.raw,
                         self.revision, self.baseline, self.draft if candidate is None else candidate,
                         token)
        if background:
            self.probe = job
        else:
            self.pending = job
        return job

    def finish(self, token: object) -> Submission | None:
        """Retire only the exact submission. Byte equality is never authority."""
        job = self.pending or self.probe
        if job is None or token is not job.token:
            return None
        self.pending = self.probe = None
        if (job.generation, job.uid, job.slot, job.raw) != (self.generation, self.uid, self.slot, self.raw):
            return None
        return job

    def failed(self, *, dispatched: bool = False, conflict: bool = False,
               verification: bool = False) -> None:
        """A failed poll or reload must never weaken an existing recovery lock."""
        if dispatched:
            self.recovery = Recovery.RELOAD
        elif self.recovery == Recovery.RELOAD:
            return
        elif conflict or (verification and self.recovery in (Recovery.AWAY, Recovery.VERIFY)):
            # One full verification can follow a transient failure or return
            # shortcut. Leave further attempts to an explicit recheck.
            self.recovery = Recovery.CONFLICT
        elif self.recovery == Recovery.NORMAL:
            self.recovery = Recovery.VERIFY

    def _away(self, slot: int) -> None:
        self.active = slot
        self.recovery = Recovery.AWAY
        self.invalidate()

    def observe_gpa6(self, state: Sequence[int], *, mapping_crc: bool = True, global_crc: bool = True,
                       independent: frozenset[int] = frozenset()) -> Observation:
        """A1 is a read hint. It cannot grant write authority.

        A shortcut away from a draft is reversible. Keep watching A1 while
        away, then require a complete read even if the slot and CRCs match.
        A known conflict or an unconfirmed write requires user intervention.
        """
        prior = self.baseline
        if not isinstance(prior, Snapshot) or self.recovery in (Recovery.CONFLICT, Recovery.RELOAD):
            return Observation.IGNORE
        slot = state[0]
        if slot != self.slot and (self.dirty or independent):
            if self.recovery == Recovery.AWAY and self.active == slot:
                return Observation.IGNORE
            self._away(slot)
            return Observation.AWAY
        if (self.recovery == Recovery.NORMAL and slot == self.active
                and prior.matches_active_state(state, mapping_crc=mapping_crc, global_crc=global_crc)):
            return Observation.IGNORE
        return Observation.READ

    def review_external(self, observed: Snapshot, *, verification: bool,
                        independent: frozenset[int] = frozenset()) -> Review:
        """Decide how to project a complete read of a selected GPA6 slot.

        The original authority remains frozen on conflicts. Repeating the
        same conflicting read must never turn it into the reviewed baseline.
        """
        prior = self.baseline
        if self.recovery == Recovery.RELOAD:
            return Review.CONFLICT
        if self.uid and observed.uid != self.uid:
            self.failed(conflict=True)
            return Review.CONFLICT
        if not isinstance(prior, Snapshot) or not isinstance(self.draft, Snapshot):
            return Review.REPLACE
        if observed.same_baseline(prior):
            if verification:
                self.recovery = Recovery.NORMAL
                self.active = self.slot
            return Review.KEEP
        if self.recovery == Recovery.CONFLICT:
            return Review.CONFLICT
        if not self.dirty and not independent:
            return Review.REPLACE
        if observed.slot is not None and observed.slot != self.slot:
            # A second shortcut can land between the hint and the full read.
            self._away(observed.slot)
            return Review.AWAY
        # A global or build change affects all domains. Reverification after
        # a failure requires the original controller, slot and full baseline.
        if (self.recovery != Recovery.NORMAL
                or not replace(observed, values=prior.values).same_baseline(prior)
                or observed.blocks().get(1) != prior.blocks().get(1)
                or any(observed.block(ram) != prior.block(ram) for ram in independent)
                or reconcile(prior, self.draft, observed, child_dirty=self.child_dirty).conflicting):
            self.failed(conflict=True)
            return Review.CONFLICT
        return Review.MERGE

    def verified_bytes(self, verified: bytes, *, saved: bool, contents: bytes | None = None) -> None:
        self.baseline = verified
        self.saved = saved
        if saved:
            self.staged.pop(self.raw, None)
        else:
            self.staged[self.raw] = verified if contents is None else contents
        self.edited(self.draft, child_dirty=self.child_dirty)

    def verified_gpa6(self, observed: Snapshot, *, submitted: Snapshot | None = None,
                        written: tuple[int, ...] = (), before: Snapshot | None = None) -> Merge:
        if not isinstance(self.baseline, Snapshot) or not isinstance(self.draft, Snapshot):
            raise ValueError("Missing GPA6 baseline")
        merged = reconcile(self.baseline, self.draft, observed, submitted=submitted,
                           written=written, before=before, child_dirty=self.child_dirty)
        self.baseline = observed
        self.edited(merged.draft, child_dirty=self.child_dirty)
        if merged.conflicting:
            self.failed(conflict=True)
        return merged
