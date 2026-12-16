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
from ..domain.gpa6_profile import Plan, Snapshot, Step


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
