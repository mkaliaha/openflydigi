# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Preflight GPA6 Apex writes using captured facts only."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..codecs.gpa6 import blocks, inspection, migration, profile
from ..codecs.gpa6.feedback import HapticConfig
from ..codecs.gpa6.profiles import ProfileConfig, validate
from ..codecs.gpa6.wire import ProtocolError
from ..domain.gpa6_plan import Triggers, plan_blocks
from ..domain.gpa6_profile import Plan, RestoreScope, Snapshot, Step
from ..domain.models import APEX6_PRO_SKUS
from .gpa6_profiles import bind_mapping, check_full_source

# IMU, lighting, trigger haptics/vibration and grip technology affect profiles.
PROFILE_FEATURES = 0xb3


def plan_profile(baseline: Snapshot, candidate: Snapshot, *, trigger_haptic: bool,
                 restore: bool, save: bool, full: bool = False, edit_globals: bool = False) -> Plan:
    """Bind the final mapping and motor order to the live destination slot."""
    before = ProfileConfig.thaw(baseline)
    wanted = ProfileConfig.thaw(candidate)
    validate(before)
    validate(wanted)
    if type(full) is not bool or (full and not restore):
        raise ValueError("Full recovery requires explicit restore intent")
    if type(edit_globals) is not bool or edit_globals and restore:
        raise ValueError("A local settings edit cannot be combined with restore")
    include_globals = full or edit_globals
    if "mock" in wanted.source and wanted.source["mock"] != before.source.get("mock"):
        raise ProtocolError("Cannot transfer profiles between mock and physical controllers")
    if include_globals:
        check_full_source(baseline, candidate)
    source_type, target_type = wanted.source["device_type"], before.source["device_type"]
    portable_pro = restore and not full and source_type in APEX6_PRO_SKUS and target_type in APEX6_PRO_SKUS
    if source_type != target_type and not portable_pro:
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
    scope = RestoreScope.APEX_FULL if full else RestoreScope.APEX_PROFILE
    bind_mapping(before, wanted, review_unchanged=save or not include_globals, restore=scope if restore else None)
    if not include_globals:
        wanted.observed_global = before.observed_global
    wanted.source = before.source
    wanted.cfg_id = wanted.mapping.cfg_id = baseline.slot
    validate(wanted)
    return plan_blocks(baseline, wanted.freeze(), save=save, allow_globals=include_globals,
                       triggers=Triggers.HAPTIC if trigger_haptic else Triggers.UNAVAILABLE)


@dataclass(frozen=True)
class RamEdit:
    data: bytes
    required_reads: tuple[int, ...]


def plan_edit(ram_id: int, before: bytes, version: int, transform: Callable[[bytes], bytes], *,
              save: bool, require_v110: bool = False, prepare_analog: bool = False) -> RamEdit:
    """Apply targets one domain. Save must review every domain even without migration."""
    required_reads = (1, 4, 5, 6) if save else (ram_id,)
    if ram_id == 4:
        blocks.lighting_config(before)
        wanted = bytes(transform(before))
        blocks.lighting_config(wanted)
        return RamEdit(wanted, required_reads)
    if ram_id != 5:
        raise ValueError("only lighting and mapping can be edited")
    inspection.describe(before, protocol_version=version)
    # Leave conflicting legacy sections in place for an explicit repair.
    if prepare_analog and blocks.supports_mapping_features(version):
        require_v110 = require_v110 or not migration.zone_migration_conflicts(profile.MappingConfig(before))
    base = migration.mapping_feature_config(before, version).blob if require_v110 else before
    return RamEdit(migration.mapping_for_write(transform(base), version), required_reads)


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


def plan_feedback_edit(baseline: Snapshot, config: HapticConfig, info: dict[str, Any], *, save: bool) -> Plan:
    """Bind the haptic editor's ordered effects to the entire reviewed slot."""
    wanted = ProfileConfig.thaw(baseline)
    steps, mapping = plan_feedback(config, baseline.block(5), info, wanted.source["format_versions"][1], save)
    wanted.mapping.blob[:] = mapping
    wanted.motors.blob[:] = config.motors.blob
    validate(wanted)
    return Plan(baseline, wanted.freeze(), steps, save, (1, 4, 5, 6))
