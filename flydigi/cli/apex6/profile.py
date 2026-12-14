# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Shared mapping read, verified edit and save-only paths."""
import json
import sys

from ... import gpa6, gpa6_backup, gpa6_config, gpa6_profile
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
    current = gpa6_backup.read_config(ctrl, expected_uid=uid)
    if require_v110 and not gpa6_config.supports_mapping_features(current.source["format_versions"][1]):
        raise gpa6.ProtocolError("these mappings require Apex 6 mapping protocol 110")
    if hasattr(args, "layer") and args.layer not in current.mapping.layer_ids():
        raise ValueError("selected mapping layer does not exist")
    return gpa6_backup.write_config(ctrl, current, expected_uid=uid, expected_slot=current.cfg_id,
                                    expected_config=current, save=True)


def mapping_config(job: Invocation, transform, **options):
    ctrl, uid, protocol = job.device.handle, job.device.uid, job.device.protocol
    require_v110 = options.get("require_v110", False)
    if job.edited:
        data = gpa6_config.edit_ram(ctrl, 5, transform, save=job.save, expected_uid=uid, **options)
    elif job.save:
        return save_current(job, require_v110=require_v110).mapping
    else:
        if require_v110:
            version = protocol.versions()[1]
            if not gpa6_config.supports_mapping_features(version):
                raise gpa6.ProtocolError("these mappings require Apex 6 mapping protocol 110")
        data = protocol.read_ram(5)
        if require_v110:
            gpa6_config.mapping_header(data, protocol_version=version)
    return gpa6_profile.MappingConfig(data)


def save(job: Invocation) -> int:
    config = save_current(job)
    print(f"Profile {config.cfg_id + 1} save acknowledged")
    return 0


def _show(job: Invocation, transform=None, *, limits: bool) -> int:
    if transform is None:
        data = job.device.protocol.read_ram(5)
    else:
        data = gpa6_config.edit_ram(job.device.handle, 5, transform, save=job.save,
                                    expected_uid=job.device.uid)
        report_write(job)
    print(json.dumps(gpa6_profile.describe(data, press_limits=limits), indent=2))
    return 0


def describe(job: Invocation) -> int:
    return _show(job, limits=gpa6_profile.has_press_limits(job.device.protocol.info()))


def remap(job: Invocation) -> int:
    args = job.args

    def change(data):
        return gpa6_profile.remap(data, args.source, args.target, layer=args.layer)

    return _show(job, change, limits=gpa6_profile.has_press_limits(job.device.protocol.info()))


def timing(job: Invocation) -> int:
    args = job.args
    if args.long_ms is None and args.double_ms is None:
        job.parser.error("provide --long-ms and/or --double-ms")
    limits = gpa6_profile.has_press_limits(job.device.protocol.info())
    if limits and args.long_ms is not None:
        raise ValueError(f"This firmware fixes long press at {gpa6_profile.FIXED_LONG_PRESS_MS} ms. "
                         "Omit --long-ms to preserve the stored value.")

    def change(data):
        return gpa6_profile.timing(data, long_ms=args.long_ms, double_ms=args.double_ms)

    return _show(job, change, limits=limits)
