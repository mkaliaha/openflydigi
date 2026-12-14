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
from ..domain.gpa6_profile import Plan, Snapshot, Step
from ..domain.gpa6_plan import Triggers, plan_blocks
from .gpa6_profiles import EditorWrite

# IMU, lighting, trigger haptics/vibration and grip technology affect profiles.
PROFILE_FEATURES = 0xb3


def mapping_for_profile(wanted: ProfileConfig, current: ProfileConfig, *, restore: bool = False) -> bytes:
    """Keep a known working 1.9 mapping for recovery or an unrelated edit."""
    version = current.source["format_versions"][1]
    blob = wanted.mapping.blob
    same_origin = all(wanted.source[key] == current.source[key]
                      for key in ("uid", "slot", "firmware", "format_versions"))
    retain = same_origin and (restore or blob == current.mapping.blob)
    return migration.mapping_for_write(blob, version, retain_for=current.source if retain else None)


def _check_full_source(baseline: Snapshot, candidate: Snapshot) -> None:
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
        _check_full_source(baseline, candidate)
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
    if not include_globals or save or before.mapping.blob != wanted.mapping.blob:
        mapped = mapping_for_profile(wanted, before, restore=restore)
        if full and mapped != wanted.mapping.blob:
            raise ProtocolError("Full recovery cannot migrate XMUL. Review a portable profile instead.")
        wanted.mapping.blob[:] = mapped
    if not include_globals:
        wanted.observed_global = before.observed_global
    wanted.source = before.source
    wanted.cfg_id = wanted.mapping.cfg_id = baseline.slot
    validate(wanted)
    return plan_blocks(baseline, wanted.freeze(), save=save, allow_globals=include_globals,
                       triggers=Triggers.HAPTIC if trigger_haptic else Triggers.UNAVAILABLE)


def plan_editor(edit: EditorWrite, *, trigger_haptic: bool) -> Plan:
    if not edit.lighting or edit.save:
        return plan_profile(edit.baseline, edit.candidate, trigger_haptic=trigger_haptic,
                            restore=False, save=edit.save)

    # Lighting Apply does not load the mapping. In particular it must not
    # convert a working XMUL 1.9 just because the pad advertises 1.10.
    before, wanted = ProfileConfig.thaw(edit.baseline), ProfileConfig.thaw(edit.candidate)
    validate(before)
    validate(wanted)
    return plan_blocks(edit.baseline, edit.candidate, save=False,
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
