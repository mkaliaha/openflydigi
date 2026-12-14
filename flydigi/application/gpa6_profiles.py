# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Pure decisions common to active GPA6 profiles."""
from __future__ import annotations

from dataclasses import dataclass, replace

from ..codecs.gpa6.wire import ProtocolError, ReloadRequired
from ..domain.gpa6_profile import Snapshot


@dataclass(frozen=True)
class EditorWrite:
    """Only one editor can contribute changes to the reviewed running profile."""
    baseline: Snapshot
    candidate: Snapshot
    lighting: bool
    save: bool

    def __post_init__(self) -> None:
        if type(self.save) is not bool or type(self.lighting) is not bool:
            raise ValueError("Expected a lighting flag and a save flag")
        before, after = self.baseline, self.candidate
        if not isinstance(before, Snapshot) or not isinstance(after, Snapshot):
            raise ProtocolError("A complete reviewed profile is required before editing")
        source = before.source()
        if (type(before.slot) is not int or before.slot not in range(4)
                or (source.get("uid"), source.get("slot")) != (before.uid, before.slot)
                or (after.uid, after.slot, after.metadata) != (before.uid, before.slot, before.metadata)):
            raise ProtocolError("Profile source changed. Reload before writing.")
        permitted = self.written
        if (tuple(ram for ram, _ in before.values) not in ((4, 5, 6), (1, 4, 5, 6))
                or tuple(ram for ram, _ in before.values) != tuple(ram for ram, _ in after.values)
                or any(data != after.block(ram) for ram, data in before.values if ram not in permitted)):
            raise ProtocolError("Changes outside the reviewed editor are not permitted")

    @property
    def written(self) -> tuple[int, ...]:
        return (4,) if self.lighting else (5, 6)

    @classmethod
    def for_profile(cls, baseline: Snapshot, draft: Snapshot, *, save: bool) -> EditorWrite:
        """Save can commit applied lighting. Keep an unsubmitted palette out of the write."""
        candidate = replace(draft, values=tuple(
            (key, baseline.block(4) if key == 4 else data) for key, data in draft.values))
        return cls(baseline, candidate, lighting=False, save=save)

    @classmethod
    def for_lighting(cls, baseline: Snapshot, blob: bytes, *, save: bool) -> EditorWrite:
        values = tuple((ram, bytes(blob) if ram == 4 else data) for ram, data in baseline.values)
        return cls(baseline, replace(baseline, values=values), lighting=True, save=save)


@dataclass(frozen=True)
class SwitchPlan:
    """Authority to leave the reviewed profile and select one other slot."""
    before: Snapshot
    destination: int

    def verify_destination(self, result: Snapshot) -> None:
        original, selected = self.before.source(), result.source()
        # A profile library entry omits globals. The driver checks RAM 1
        # separately and never infers it from the saved profile.
        if (result.slot != self.destination or result.uid != self.before.uid
                or original.get("mock") != selected.get("mock")
                or any(original[key] != selected[key] for key in
                       ("device_type", "features_raw", "firmware", "format_versions"))):
            raise ReloadRequired("controller, firmware or profile changed during selection")


def plan_switch(current: Snapshot, destination: int, *, expected_slot: int | None,
                expected_config: Snapshot | None) -> SwitchPlan:
    """Even a no-op cannot acknowledge a stale selection or profile review."""
    if type(destination) is not int or destination not in range(4):
        raise ValueError("slot must be an integer in 0..3")
    if expected_slot is not None and (type(expected_slot) is not int or expected_slot not in range(4)):
        raise ValueError("expected slot must be an integer in 0..3")
    if ((expected_slot is not None and current.slot != expected_slot)
            or (expected_config is not None and not current.same_baseline(expected_config))):
        raise ReloadRequired("Active profile or configuration changed before switch. No switch was sent.")
    return SwitchPlan(current, destination)
