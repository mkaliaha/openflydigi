# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Shared mapping read, verified edit and save-only paths."""
from __future__ import annotations

import json
import sys
from typing import Callable

from ...application import gpa6_draft
from ...codecs.gpa6 import blocks, inspection, playback
from ...codecs.gpa6.profile import MappingConfig
from .session import Invocation


def report_write(job: Invocation) -> None:
    if job.edited or job.save:
        print("Profile save acknowledged." if job.save else
              "Applied and verified; this firmware can retain edits without explicit save.", file=sys.stderr)


def mapping_config(job: Invocation, transform: Callable[[MappingConfig], None], *,
                   require_v110: bool = False, analog: bool = False) -> MappingConfig:
    current = job.current
    if job.edited:
        if require_v110:
            mapping = gpa6_draft.feature_config(current)
        elif analog:
            mapping = gpa6_draft.analog_config(current)
        else:
            mapping = current.mapping.copy()
        if analog:
            job.policy.apply_analog(mapping, transform, previous=current.mapping)
        else:
            transform(mapping)
        wanted, repair = gpa6_draft.checked_mapping(current, mapping, current)
        if repair:
            raise ValueError(repair.detail or "Clear conflicting zones or reset their curves before applying.")
        result = job.write_profile(wanted).mapping
    else:
        if require_v110:
            blocks.require_mapping_features(current.source["format_versions"][1])
        if job.save and hasattr(job.args, "layer") and job.args.layer not in current.mapping.layer_ids():
            raise ValueError("selected mapping layer does not exist")
        result = job.save_current(current).mapping if job.save else current.mapping
    report_write(job)
    if analog and job.policy.rules.measured:
        for warning in playback.zone_playback_warnings(result, rules=job.policy.rules):
            print(warning, file=sys.stderr)
    return result


def _show(job: Invocation, transform: Callable[[MappingConfig], None] | None = None) -> int:
    config = job.current.mapping if transform is None else mapping_config(job, transform)
    print(json.dumps(inspection.describe(config.blob, rules=job.policy.rules), indent=2))
    return 0


def describe(job: Invocation) -> int:
    return _show(job)


def remap(job: Invocation) -> int:
    args = job.args

    def change(config: MappingConfig) -> None:
        target = None if args.target == "default" else [{"type": "simple", "target": args.target}]
        job.policy.set_activators(config, args.source, target, layer=args.layer)

    return _show(job, change)


def timing(job: Invocation) -> int:
    args = job.args
    if args.long_ms is None and args.double_ms is None:
        job.parser.error("provide --long-ms and/or --double-ms")

    def change(config: MappingConfig) -> None:
        try:
            job.policy.set_timing(config, long_ms=args.long_ms, double_ms=args.double_ms)
        except ValueError as exc:
            if args.long_ms is not None:
                raise ValueError(f"{exc} Omit --long-ms to preserve the stored value.") from exc
            raise

    return _show(job, change)
