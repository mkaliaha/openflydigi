# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Offline packages and verified backup and restore on the active slot."""
import json
import os
import sys

from ...application.restore import preview
from ...drivers import restore as restores
from ...drivers import apex_profiles
from ...storage.catalog import restore_loader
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
    else:
        print(json.dumps({"id": job.catalog.add(config.freeze()), **config.describe()}, indent=2, ensure_ascii=False))
    return 0


def restore(job: Invocation) -> int:
    args = job.args
    catalog = job.catalog
    path = args.input if args.command == "restore" else catalog.library.path(args.id)
    scope = catalog.backup_scope if getattr(args, "full", False) else catalog.profile_scope
    load = restore_loader(scope, allow_backup=args.command == "library" or args.profile_only)
    package = load(path)
    ctrl, uid = job.device.handle, job.device.uid
    current = apex_profiles.read_config(ctrl, expected_uid=uid)
    if job.expected_slot is not None and current.cfg_id != job.expected_slot:
        raise ValueError("active slot differs from requested restore slot")
    review = preview(package, current.freeze(), save=args.save)
    recovery = []
    publisher = catalog.publisher("restore", path=args.recovery)

    def backup_before(config):
        for issue in review.issues:
            print(issue.message, file=sys.stderr)
        path = publisher(config)
        if publisher.entry is not None:
            recovery.append(publisher.entry)
        print(f"Recovery profile: {path}", file=sys.stderr, flush=True)

    result = restores.apex(ctrl, review, load=load, publish_recovery=backup_before)
    print(json.dumps({"restored_slot": result.slot, "name": result.name,
                      "recovery_ids": recovery, "saved": args.save}, indent=2, ensure_ascii=False))
    return 0
