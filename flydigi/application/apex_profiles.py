# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Preflight native Apex writes using captured facts only."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..codecs.gpa6 import blocks, inspection, migration, profile
from ..codecs.gpa6.feedback import HapticConfig
from ..codecs.gpa6.motors import MotorConfig, SIDES
from ..codecs.gpa6.profiles import ProfileConfig, validate
from ..codecs.gpa6.wire import ProtocolError, ReloadRequired
from ..domain.native import Plan, Snapshot, Step

# IMU, lighting, trigger haptics/vibration and grip technology affect profiles.
PROFILE_FEATURES = 0xb3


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


def _steps(before: ProfileConfig, wanted: ProfileConfig, trigger_haptic: bool) -> tuple[Step, ...]:
    """Preflight every transition and quiesce changed trigger modes first."""
    old, new = before.blocks(), wanted.blocks()
    if old[6][:1] != new[6][:1] or old[6][23:] != new[6][23:]:
        raise ProtocolError("backup differs in motor bytes without a supported persistent write path")
    motors = MotorConfig(old[6])
    destination = MotorConfig(new[6])
    steps: list[Step] = []

    def motor(side: str, mode: int, params: bytes = b"") -> None:
        previous = bytes(motors.blob)
        motors.set_trigger(side, mode, params)
        after = bytes(motors.blob)
        if previous != after:
            if not trigger_haptic:
                raise ProtocolError("controller does not report trigger haptics")
            steps.append(Step(6, previous, after, side))

    # An unchanged mode is already correct on both sides of the mapping
    # commit. Turning it off can strand it there if an on-pad remap then
    # interrupts staging and makes automatic rollback unsafe.
    for side in SIDES:
        if motors.trigger(side)["record"] != destination.trigger(side)["record"]:
            motor(side, 0)
    for ram in (5, 4):
        if old[ram] != new[ram]:
            steps.append(Step(ram, old[ram], new[ram], None))
    for side in SIDES:
        entry = destination.trigger(side)
        if motors.trigger(side)["record"] != entry["record"]:
            # Reject a destination whose unused bytes the command would clear.
            motor(side, entry["mode"], entry["params"])
    if bytes(motors.blob) != new[6]:
        raise ProtocolError("backup has a non-restorable trigger record")
    return tuple(steps)


def mapping_for_profile(wanted: ProfileConfig, current: ProfileConfig, *, restore: bool = False) -> bytes:
    """Keep a known working 1.9 mapping for recovery or an unrelated edit."""
    version = current.source["format_versions"][1]
    blob = wanted.mapping.blob
    same_origin = all(wanted.source[key] == current.source[key]
                      for key in ("uid", "slot", "firmware", "format_versions"))
    retain = same_origin and (restore or blob == current.mapping.blob)
    return migration.mapping_for_write(blob, version, retain_for=current.source if retain else None)


def plan_profile(baseline: Snapshot, candidate: Snapshot, *, trigger_haptic: bool,
                 restore: bool, save: bool) -> Plan:
    """Bind the final mapping and motor order to the live destination slot."""
    before = ProfileConfig.thaw(baseline)
    wanted = ProfileConfig.thaw(candidate)
    validate(before)
    validate(wanted)
    if wanted.source["device_type"] != before.source["device_type"]:
        raise ProtocolError("backup device_type is incompatible with the selected controller")
    source_formats = wanted.source["format_versions"]
    target_formats = before.source["format_versions"]
    # A pre-update package contains XMUL 1.9, LGHT v2 and motor layout 2.
    # These are retained across this upgrade. Globals aren't in a package.
    upgrade = source_formats == [22, 19, 10] and target_formats == [25, 110, 10]
    if source_formats != target_formats and not upgrade:
        raise ProtocolError("backup format_versions is incompatible with the selected controller")
    if (wanted.source["features_raw"] ^ before.source["features_raw"]) & PROFILE_FEATURES:
        raise ProtocolError("backup capabilities are incompatible with the selected controller")
    wanted.mapping.blob[:] = mapping_for_profile(wanted, before, restore=restore)
    wanted.source = before.source
    wanted.cfg_id = wanted.mapping.cfg_id = baseline.slot
    validate(wanted)
    return Plan(baseline, wanted.freeze(), _steps(before, wanted, trigger_haptic),
                save, (1, 4, 5, 6))


@dataclass(frozen=True)
class RamEdit:
    data: bytes
    required_reads: tuple[int, ...]


def plan_edit(ram_id: int, before: bytes, version: int, transform: Callable[[bytes], bytes], *,
              save: bool, require_v110: bool = False, prepare_analog: bool = False) -> RamEdit:
    """Read the whole slot before a lighting Save that must review the mapping."""
    if ram_id == 4:
        blocks.lighting_config(before)
        wanted = bytes(transform(before))
        blocks.lighting_config(wanted)
        widen = save and migration.requires_slot_review(version)
        return RamEdit(wanted, (1, 4, 5, 6) if widen else (4,))
    if ram_id != 5:
        raise ValueError("only lighting and mapping can be edited")
    inspection.describe(before, protocol_version=version)
    # Leave conflicting legacy sections in place for an explicit repair.
    if prepare_analog and blocks.supports_mapping_features(version):
        require_v110 = require_v110 or not migration.zone_migration_conflicts(profile.MappingConfig(before))
    base = migration.mapping_feature_config(before, version).blob if require_v110 else before
    return RamEdit(migration.mapping_for_write(transform(base), version), (5,))


def plan_feedback(config: HapticConfig, original: bytes, info: dict[str, Any],
                  version: int, save: bool) -> tuple[tuple[Step, ...], bytes]:
    """Preserve scene order and the actual bytes on each side of the first migration."""
    steps: list[Step] = []
    mapping = original
    for ram, old, new, side in config.steps:
        if ram == 5:
            old, new = mapping, migration.mapping_for_write(new, version)
            mapping = new
        steps.append(Step(ram, old, new, side))
    if save:
        final = migration.mapping_for_write(mapping, version, retain_for=info)
        if final != mapping:
            steps.append(Step(5, mapping, final, None))
            mapping = final
    return tuple(steps), mapping
