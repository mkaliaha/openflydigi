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
from ...storage import apex6
from .session import Invocation


def list_profiles(job: Invocation) -> int:
    args = job.args
    profile_library = apex6.Library(args.directory)
    print(json.dumps(profile_library.list(), indent=2, ensure_ascii=False))
    return 0


def show(job: Invocation) -> int:
    args = job.args
    profile_library = apex6.Library(args.directory)
    print(apex6.pack_config(profile_library.get(args.id)).decode(), end="")
    return 0


def import_profile(job: Invocation) -> int:
    args = job.args
    profile_library = apex6.Library(args.directory)
    print(json.dumps({"id": profile_library.import_file(args.input, name=args.name)}))
    return 0


def export(job: Invocation) -> int:
    args = job.args
    profile_library = apex6.Library(args.directory)
    profile_library.export(args.id, args.output)
    print(json.dumps({"exported": args.output}))
    return 0


def remove(job: Invocation) -> int:
    args = job.args
    profile_library = apex6.Library(args.directory)
    profile_library.remove(args.id)
    print(json.dumps({"removed": args.id}))
    return 0


def backup(job: Invocation) -> int:
    args = job.args
    if args.command == "backup" and os.path.lexists(args.output):
        raise FileExistsError(f"output already exists: {args.output}")
    ctrl, uid = job.device.handle, job.device.uid
    config = apex_profiles.read_config(ctrl, name=args.name, expected_uid=uid)
    if args.command == "backup":
        apex6.export_config(args.output, config)
        print(json.dumps({"exported": args.output, **config.describe()}, indent=2, ensure_ascii=False))
    else:
        print(json.dumps({"id": apex6.Library(args.directory).add(config), **config.describe()}, indent=2, ensure_ascii=False))
    return 0


def restore(job: Invocation) -> int:
    args = job.args
    profile_library = apex6.Library(args.directory)
    path = args.input if args.command == "restore" else profile_library.path(args.id)
    package = apex6.load_package(path)
    ctrl, uid = job.device.handle, job.device.uid
    current = apex_profiles.read_config(ctrl, expected_uid=uid)
    if args.slot is not None and current.cfg_id != args.slot:
        raise ValueError("active slot differs from requested restore slot")
    review = preview(package, current.freeze(), save=args.save)
    recovery = []

    def backup_before(config):
        for issue in review.issues:
            print(issue.message, file=sys.stderr)
        entry_id = profile_library.publish_recovery(config)
        recovery.append(entry_id)
        print(f"Recovery profile: {profile_library.path(entry_id)}", file=sys.stderr, flush=True)

    result = restores.apex(ctrl, review, load=apex6.load_package, publish_recovery=backup_before)
    print(json.dumps({"restored_slot": result.slot, "name": result.name,
                      "recovery_ids": recovery, "saved": args.save}, indent=2, ensure_ascii=False))
    return 0
