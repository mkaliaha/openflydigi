# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Offline packages and verified backup and restore on the active slot."""
import json
import os

from ...drivers import apex_profiles
from ...storage.catalog import restore_loader
from ..library import backup_entry, restore_profile
from .session import Invocation


def backup(job: Invocation) -> int:
    args = job.args
    if args.command == "backup" and os.path.lexists(args.output):
        raise FileExistsError(f"output already exists: {args.output}")
    ctrl, uid = job.device.handle, job.device.uid
    config = apex_profiles.read_config(ctrl, name=args.name, expected_uid=uid)
    if args.command == "backup":
        job.catalog.export(args.output, config.freeze(), full=args.full)
        print(json.dumps({"exported": args.output, **config.describe()}, indent=2, ensure_ascii=False))
        return 0
    return backup_entry(job.catalog, config.freeze(), name=args.name)


def restore(job: Invocation) -> int:
    args = job.args
    catalog = job.catalog
    if args.command == "library":
        package = catalog.load_entry(args.id)
    else:
        scope = catalog.backup_scope if args.full else catalog.profile_scope
        package = restore_loader(scope, allow_backup=args.profile_only)(args.input)
    ctrl, uid = job.device.handle, job.device.uid
    current = apex_profiles.read_config(ctrl, expected_uid=uid)
    if job.expected_slot is not None and current.cfg_id != job.expected_slot:
        raise ValueError("active slot differs from requested restore slot")
    return restore_profile(catalog, args, ctrl, current.freeze(), package)
