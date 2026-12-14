# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Shared mapping read, verified edit and save-only paths."""
import json
import sys

from ...codecs.gpa6 import blocks, edits, inspection, profile, rules
from ...drivers import apex_profiles
from .session import Invocation


def report_write(job: Invocation) -> None:
    if job.edited or job.save:
        print("Profile save acknowledged." if job.save else
              "Applied and verified; this firmware can retain edits without explicit save.", file=sys.stderr)


def save_current(job: Invocation, *, require_v110=False):
    args = job.args
    ctrl, uid = job.device.handle, job.device.uid
    # A save-only query must check its selector against the live layout
    # before any conversion, then follow the same policy as plain save.
    current = apex_profiles.read_config(ctrl, expected_uid=uid)
    if job.expected_slot is not None and current.cfg_id != job.expected_slot:
        raise ValueError("active profile changed before save")
    if require_v110:
        blocks.require_mapping_features(current.source["format_versions"][1])
    if hasattr(args, "layer") and args.layer not in current.mapping.layer_ids():
        raise ValueError("selected mapping layer does not exist")
    return apex_profiles.write_config(ctrl, current, expected_uid=uid, expected_slot=current.cfg_id,
                                    expected_config=current, save=True, publish_recovery=job.publish_recovery)


def mapping_config(job: Invocation, transform, **options):
    ctrl, uid, protocol = job.device.handle, job.device.uid, job.device.protocol
    require_v110 = options.get("require_v110", False)
    if job.edited:
        data = apex_profiles.edit_ram(ctrl, 5, transform, save=job.save, expected_uid=uid, expected_slot=job.expected_slot,
                                      publish_recovery=job.publish_recovery, **options).data
    elif job.save:
        return save_current(job, require_v110=require_v110).mapping
    else:
        if require_v110:
            version = protocol.versions()[1]
            blocks.require_mapping_features(version)
        data = protocol.read_ram(5)
        if require_v110:
            blocks.mapping_header(data, protocol_version=version)
    return profile.MappingConfig(data)


def save(job: Invocation) -> int:
    config = save_current(job)
    print(f"Profile {config.cfg_id + 1} save acknowledged")
    return 0


def _show(job: Invocation, transform=None, *, build: rules.BuildRules) -> int:
    if transform is None:
        data = job.device.protocol.read_ram(5)
    else:
        data = apex_profiles.edit_ram(job.device.handle, 5, transform, save=job.save,
                                    expected_uid=job.device.uid, expected_slot=job.expected_slot,
                                      publish_recovery=job.publish_recovery).data
        report_write(job)
    print(json.dumps(inspection.describe(data, rules=build), indent=2))
    return 0


def describe(job: Invocation) -> int:
    return _show(job, build=rules.from_info(job.device.protocol.info()))


def remap(job: Invocation) -> int:
    args = job.args

    build = rules.from_info(job.device.protocol.info())
    policy = edits.EditPolicy(build, edits.Mode.COMMAND)

    def change(data):
        config = profile.MappingConfig(data)
        target = None if args.target == "default" else [{"type": "simple", "target": args.target}]
        policy.set_activators(config, args.source, target, layer=args.layer)
        return config.blob

    return _show(job, change, build=build)


def timing(job: Invocation) -> int:
    args = job.args
    if args.long_ms is None and args.double_ms is None:
        job.parser.error("provide --long-ms and/or --double-ms")
    build = rules.from_info(job.device.protocol.info())
    policy = edits.EditPolicy(build, edits.Mode.COMMAND)
    try:
        policy.check_timing(args.long_ms)
    except ValueError as exc:
        raise ValueError(f"{exc} Omit --long-ms to preserve the stored value.") from exc

    def change(data):
        config = profile.MappingConfig(data)
        policy.set_timing(config, long_ms=args.long_ms, double_ms=args.double_ms)
        return config.blob

    return _show(job, change, build=build)
