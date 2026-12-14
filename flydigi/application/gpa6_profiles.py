# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Pure decisions common to active GPA6 profiles."""
from __future__ import annotations

from dataclasses import dataclass, replace

from ..codecs.gpa6 import profiles
from ..codecs.gpa6.wire import FEATURES, ProtocolError, ReloadRequired
from ..domain import vader5
from ..domain.devices import Driver
from ..domain.gpa6_plan import Triggers, plan_blocks
from ..domain.gpa6_profile import Plan, Snapshot
from .apex_profiles import check_full_source, mapping_for_profile


def _check_edit(before: Snapshot, after: Snapshot, permitted: tuple[int, ...]) -> None:
    if not isinstance(before, Snapshot) or not isinstance(after, Snapshot):
        raise ProtocolError("A complete reviewed profile is required before editing")
    source = before.source()
    if (type(before.slot) is not int or before.slot not in range(4)
            or (source.get("uid"), source.get("slot")) != (before.uid, before.slot)
            or before.captured_mapping != after.captured_mapping
            or (after.uid, after.slot, after.metadata) != (before.uid, before.slot, before.metadata)):
        raise ProtocolError("Profile source changed. Reload before writing.")
    if (tuple(ram for ram, _ in before.values) not in ((4, 5, 6), (1, 4, 5, 6))
            or tuple(ram for ram, _ in before.values) != tuple(ram for ram, _ in after.values)
            or any(data != after.block(ram) for ram, data in before.values if ram not in permitted)):
        raise ProtocolError("Changes outside the reviewed editor are not permitted")
    if before.captured_mapping is not None and before.captured_mapping != before.block(5):
        raise ProtocolError("The original mapping differs from the active profile. Reload before editing.")


@dataclass(frozen=True)
class BatchWrite:
    """The CLI can submit multiple domains under one review and recovery file."""
    baseline: Snapshot
    candidate: Snapshot
    save: bool
    edit_globals: bool

    def __post_init__(self) -> None:
        if type(self.save) is not bool or type(self.edit_globals) is not bool:
            raise ValueError("Expected explicit Save and settings intent")
        _check_edit(self.baseline, self.candidate, (1, 4, 5, 6) if self.edit_globals else (4, 5, 6))
        if self.baseline.global_data is None:
            raise ProtocolError("A batch requires the complete active profile")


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
        _check_edit(self.baseline, self.candidate, self.written)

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


def plan_active(driver: Driver, edit: EditorWrite | BatchWrite) -> Plan:
    """Qualify edits using the selected loader. File conversions belong to restore."""
    before, after = edit.baseline, edit.candidate
    include_globals = isinstance(edit, BatchWrite) and edit.edit_globals
    if driver is Driver.VADER5:
        # Validate retained factory layouts against the original read, including
        # exact rollback and the restricted persistent trigger records.
        vader5.validate(vader5.Config.thaw(before))
        vader5.validate(vader5.Config.thaw(after))
        triggers = Triggers.VIBRATION
    elif driver is Driver.APEX6:
        current, wanted = profiles.ProfileConfig.thaw(before), profiles.ProfileConfig.thaw(after)
        profiles.validate(current)
        profiles.validate(wanted)
        if include_globals:
            check_full_source(before, after)
        # Lighting Apply does not load XMUL. A7 can persist it even when
        # the editor changed only lighting, so check the layout before Save.
        lighting = isinstance(edit, EditorWrite) and edit.lighting
        if edit.save or current.mapping.blob != wanted.mapping.blob or not (lighting or include_globals):
            mapped = mapping_for_profile(wanted, current)
            if mapped != wanted.mapping.blob:
                wanted.mapping.blob[:] = mapped
                profiles.validate(wanted)
                after = wanted.freeze()
        haptic = current.source["features_raw"] & (1 << FEATURES.index("trigger_haptic"))
        triggers = Triggers.HAPTIC if haptic else Triggers.UNAVAILABLE
    else:
        raise ValueError("Expected a GPA6 profile driver")
    return plan_blocks(before, after, triggers=triggers, save=edit.save, allow_globals=include_globals)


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
