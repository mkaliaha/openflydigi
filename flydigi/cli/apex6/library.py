# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Offline packages and verified backup and restore on the active slot."""
import json
import os
import sys

from ...codecs.gpa6 import rules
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
    profile_to_restore = (apex6.load_config(args.input) if args.command == "restore"
                          else profile_library.get(args.id))
    ctrl, uid = job.device.handle, job.device.uid
    recovery = []

    def backup_before(config):
        if rules.from_info(config.source).measured:
            for warning in profile_to_restore.playback_warnings():
                print(warning, file=sys.stderr)
        entry_id = profile_library.add(config, name=f"Before restore — profile {config.cfg_id + 1}")
        recovery.append(entry_id)
        print(f"Recovery profile: {profile_library.directory / (entry_id + '.json')}", file=sys.stderr, flush=True)
    result = apex_profiles.write_config(ctrl, profile_to_restore, save=args.save,
        expected_uid=uid, expected_slot=args.slot, publish_recovery=backup_before, restore=True)
    print(json.dumps({"restored_slot": result.cfg_id, "name": result.name,
                      "recovery_ids": recovery, "saved": args.save}, indent=2, ensure_ascii=False))
    return 0
