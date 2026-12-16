# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Pure decisions common to active GPA6 profiles."""
from __future__ import annotations

from dataclasses import dataclass, replace

from ..codecs.gpa6 import blocks, migration, profiles, rules
from ..codecs.gpa6.wire import ProtocolError, ReloadRequired
from ..domain import builds, models, vader5
from ..domain.devices import Driver, Observation, Operation, driver_for, support
from ..domain.gpa6_plan import plan_blocks
from ..domain.gpa6_profile import Plan, RestoreScope, Snapshot
from ..domain.vader5_profile import Profile as VaderProfile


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
class FactoryReset:
    """A controller-wide review. No slot or firmware reset type is selectable."""
    baseline: Snapshot

    @classmethod
    def review(cls, driver: Driver, baseline: Snapshot) -> FactoryReset:
        info = baseline.source()
        sku = info["device_type"]
        obs = Observation("pad", "", uid=baseline.uid, code=models.code_for(sku), device_type=sku,
                          dialect="gpa6", firmware=builds.firmware_name(info["firmware"][0]),
                          features=info["features_raw"], versions=tuple(info["format_versions"]))
        decision = support(obs, Operation.FACTORY_RESET)
        if not decision.available or driver_for(obs) is not driver:
            raise ProtocolError(decision.reason or "Factory Reset requires a supported GPA6 controller")
        if baseline.global_data is None or baseline.slot is None:
            raise ProtocolError("Read the active profile and global settings before Factory Reset")
        return cls(baseline)

    @property
    def warning(self) -> str:
        info = self.baseline.source()
        name = models.APEX6_SKUS.get(info["device_type"], models.PRODUCT_NAMES["f5"])
        firmware = builds.firmware_name(info["firmware"][0])
        slot = self.baseline.slot
        assert slot is not None
        return (f"{name} · Firmware {firmware}\nUUID {self.baseline.uid}\n\n"
                "This permanently resets all four profiles and controller settings. You will lose unsaved edits, "
                "user calibration and pairing information. The controller may disconnect and need pairing again.\n\n"
                f"OpenFlydigi will back up only profile {slot + 1} on the controller and global settings. "
                "Back up other profiles first. Backups cannot restore calibration or pairing. "
                "Local profiles and existing backups will be kept.")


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


def check_full_source(baseline: Snapshot, candidate: Snapshot) -> None:
    sources = []
    for value in (baseline, candidate):
        source = value.source()
        source.pop("captured_at", None)
        if (type(source.get("mock")) is not bool or type(value.slot) is not int
                or (source["uid"], source["slot"]) != (value.uid, value.slot)):
            raise ProtocolError("Full recovery requires the original controller, provenance and slot")
        data = value.blocks().get(1)
        if data is None or data[:2] != bytes([1, source["slot"]]):
            raise ProtocolError("Missing or mismatched global settings for this slot")
        blocks.global_config(data, source["format_versions"][0])
        sources.append(source)
    if sources[0] != sources[1]:
        raise ProtocolError("Full backup differs from the active controller, firmware or slot")


def bind_mapping(current: profiles.Gpa6Config, wanted: profiles.Gpa6Config, *, review_unchanged: bool,
                 restore: RestoreScope | None = None) -> None:
    """Bind the final XMUL on a private validated draft, never on a file or live pad."""
    # An exact-layout loader has already verified activation, the captured
    # bytes and the writable version. Never migrate its rollback evidence.
    if rules.from_info(current.source).loader is rules.Loader.VADER:
        return
    blob = wanted.mapping.blob
    unchanged = blob == current.mapping.blob
    # Applying just lighting or settings does not load XMUL. Save can.
    if unchanged and not review_unchanged:
        return
    same_origin = all(wanted.source[key] == current.source[key]
                      for key in ("uid", "device_type", "slot", "firmware", "format_versions"))
    retain = same_origin and (restore is not None or unchanged)
    mapped = migration.mapping_for_write(blob, current.source["format_versions"][1],
                                         retain_for=current.source if retain else None)
    if restore is not None and restore.full and mapped != blob:
        raise ProtocolError("Full recovery cannot migrate XMUL. Review a portable profile instead.")
    blob[:] = mapped


def draft(driver: Driver, snapshot: Snapshot) -> profiles.ProfileConfig | vader5.Config:
    """Open an editable copy using the original selection, never a presentation layout."""
    if driver is Driver.VADER5:
        return vader5.Config.thaw(snapshot)
    if driver is Driver.APEX6:
        return profiles.ProfileConfig.thaw(snapshot)
    raise ValueError("Expected a GPA6 profile driver")


def _apex_transfer(current: profiles.ProfileConfig, wanted: profiles.ProfileConfig, *,
                   portable: bool) -> None:
    """Check Apex editions and the one compatible XMUL protocol upgrade."""
    origin, target = wanted.source, current.source
    if "mock" in origin and origin["mock"] != target.get("mock"):
        raise ProtocolError("Cannot transfer profiles between mock and physical controllers")
    source_type, target_type = origin["device_type"], target["device_type"]
    siblings = source_type in models.APEX6_SKUS and target_type in models.APEX6_SKUS
    if source_type != target_type and not (portable and siblings):
        raise ProtocolError("backup device_type is incompatible with the selected controller")
    old, new = origin["format_versions"], target["format_versions"]
    if old != new and not (old == [22, 19, 10] and new == [25, 110, 10]):
        raise ProtocolError("backup format_versions is incompatible with the selected controller")
    # Portable profiles can cross between rotary and linear grips. Keep
    # the destination's two grip records in both halves of motor RAM.
    changed = origin["features_raw"] ^ target["features_raw"]
    if changed & 0x33 or (not portable and changed & 0x80):
        raise ProtocolError("backup capabilities are incompatible with the selected controller")
    if changed & 0x80:
        for offset in (23, 55):
            wanted.motors.blob[offset:offset + 4] = current.motors.blob[offset:offset + 4]


def plan_profile(scope: RestoreScope, baseline: Snapshot, candidate: Snapshot, *,
                 save: bool = False, restore: bool = True) -> Plan:
    """Check a complete backup or project a portable profile onto the active slot."""
    if not isinstance(scope, RestoreScope):
        raise ValueError("Unknown GPA6 restore scope")
    if scope.full:
        return _plan_slot(scope.driver, baseline, candidate, save=save, include_globals=True,
                          restore=scope if restore else None)

    current = draft(scope.driver, baseline)
    current.validate()
    wanted: profiles.ProfileConfig | vader5.Config
    if isinstance(current, vader5.Config):
        wanted = VaderProfile.thaw(candidate).project(current)
    else:
        wanted = profiles.ProfileConfig.thaw(candidate)
        wanted.validate()
        _apex_transfer(current, wanted, portable=restore)
        bind_mapping(current, wanted, review_unchanged=True, restore=scope if restore else None)
        wanted.observed_global = current.observed_global
        wanted.source = current.source
        wanted.cfg_id = wanted.mapping.cfg_id = baseline.slot
    wanted.validate()
    return plan_blocks(baseline, wanted.freeze(), save=save)


def plan_active(driver: Driver, edit: EditorWrite | BatchWrite) -> Plan:
    """Apply the same reviewed edit contract to any qualified live loader."""
    return _plan_slot(driver, edit.baseline, edit.candidate, save=edit.save,
                      include_globals=isinstance(edit, BatchWrite) and edit.edit_globals,
                      lighting=isinstance(edit, EditorWrite) and edit.lighting)


def _plan_slot(driver: Driver, before: Snapshot, after: Snapshot, *, save: bool,
               include_globals: bool, lighting: bool = False, restore: RestoreScope | None = None) -> Plan:
    """Active edits and full backups must already belong to this controller and slot."""
    current, wanted = draft(driver, before), draft(driver, after)
    current.validate()
    wanted.validate()
    if include_globals:
        check_full_source(before, after)
    bind_mapping(current, wanted, review_unchanged=save or not (lighting or include_globals), restore=restore)
    if wanted.mapping.blob != after.block(5):
        wanted.validate()
        after = wanted.freeze()
    return plan_blocks(before, after, save=save, allow_globals=include_globals)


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
