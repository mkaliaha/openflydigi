# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One CLI transaction on a checked GPA6 controller and its active slot."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
import sys
from threading import Event

from ...application.gpa6_edit import Draft as C, edited
from ...application.gpa6_profiles import FactoryReset, plan_active
from ...application.restore import preview
from ...application.settings import SettingChange, set_settings
from ...codecs.gpa6 import rules
from ...codecs.gpa6.profiles import ProfileConfig
from ...domain.devices import Driver
from ...drivers.settings import ProfileSettings
from ...runtime.gpa6_reset import reset_and_read
from ...storage.catalog import reviewed_loader
from ..common import Effect, register
from .edits import read_edits, register_edits, show
from .library import backup_entry, register_library
from .options import write_options, zero_based_guard
from .session import Invocation, ProfileOptions


def report_verified(save: bool) -> None:
    print("Verified active RAM. Playback is unconfirmed.")
    print("Save acknowledged. Recheck after reconnect to verify persistence." if save else
          "No Save requested. Applied edits may still persist.")


def apply(job: Invocation[C]) -> int:
    changes = read_edits(job.args)
    current = job.active(verify_global=True)
    if changes is None:
        if job.effect is not Effect.INSPECT:
            raise ValueError("Expected an edit document")
        show(current, preview=False)
        return 0

    # Preview the same qualified bytes that Apply will submit. The driver
    # repeats qualification under its claim before publishing recovery.
    wanted = edited(current, changes)
    request = job.batch(current, wanted, edit_globals="settings" in changes)
    plan = plan_active(job.driver, request)
    if plan.wanted != request.candidate:
        request = replace(request, candidate=plan.wanted)
        wanted = type(current).thaw(plan.wanted)
    if job.effect is Effect.INSPECT:
        show(wanted, preview=True)
        return 0
    before, after = request.baseline, request.candidate
    if before.values == after.values and not job.save:
        print("Already matches. No changes sent.")
        return 0
    for issue in wanted.issues_for(rules.from_info(current.source)):
        print(issue.message, file=sys.stderr)
    if set(changes) == {"settings"} and changes["settings"]:
        requests = tuple(SettingChange(before.uid, name, value) for name, value in changes["settings"].items())
        port = ProfileSettings(job.pad, baseline=before, publish_recovery=job.publish_recovery, save=job.save)
        if not set_settings(requests, port).confirmed:
            raise ValueError("unconfirmed setting readback")
    else:
        # Keep a mixed edit under one baseline, backup and Save.
        job.write_config(request)
    report_verified(job.save)
    return 0


def factory_reset(job: Invocation[C]) -> int:
    review = FactoryReset.review(job.driver, job.active(verify_global=True).freeze())
    print(review.warning, flush=True)
    try:
        answer = job.context.prompt("Type RESET to erase this controller, or press Enter to cancel: ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer != "RESET":
        print("Factory Reset cancelled. No changes sent.", file=sys.stderr)
        return 1
    result = reset_and_read(job.pad, review, publish_recovery=job.publish_recovery,
                            check_cancelled=lambda: None, dispatched=Event())
    print(result.message, file=sys.stdout if result.acknowledged else sys.stderr)
    return 0 if result.acknowledged else 1


def save(job: Invocation[C]) -> int:
    current = job.active()
    for issue in current.issues_for(rules.from_info(current.source)):
        print(issue.message, file=sys.stderr)
    result = job.save_current(current)
    if job.driver is Driver.APEX6:
        print(f"Profile {result.active_slot() + 1} save acknowledged")
    else:
        report_verified(True)
    return 0


def switch(job: Invocation[C]) -> int:
    destination = job.args.destination - 1
    # A guarded switch reviews the entire outgoing slot, including RAM 1.
    # An unguarded switch captures it once inside the driver's claim.
    review = job.active().freeze() if job.expected_slot is not None else None
    unchanged = job.expected_slot == destination
    if job.driver is Driver.VADER5 and not unchanged:
        print("Switching can persist pending edits.", file=sys.stderr)
    selected = job.pad.switch(destination, expected_config=review, expected_slot=job.expected_slot,
                              publish_recovery=job.publish_recovery)
    number = selected.active_slot() + 1
    if job.driver is Driver.APEX6:
        print(f"Selected profile {number}")
    elif unchanged:
        print(f"Profile {number} is already active. No changes sent.")
    else:
        print(f"Verified active profile {number}.")
    return 0


def backup(job: Invocation[C]) -> int:
    args = job.args
    if args.command == "library":
        return backup_entry(job.catalog, job.active().freeze(), name=args.name)
    if os.path.lexists(args.output):
        raise FileExistsError(f"output already exists: {args.output}")
    snapshot = job.active().freeze()
    if args.name:
        snapshot = replace(snapshot, name=args.name)
    job.catalog.export(args.output, snapshot, full=job.full)
    if job.driver is Driver.APEX6:
        config = ProfileConfig.thaw(snapshot)
        print(json.dumps({"exported": args.output, **config.describe()}, indent=2, ensure_ascii=False))
    elif job.full:
        print(f"Backed up {snapshot.uid} slot {snapshot.source()['slot'] + 1} and global settings to {args.output}")
    else:
        print(f"Exported profile {snapshot.source()['slot'] + 1} without global settings to {args.output}")
    return 0


def restore(job: Invocation[C]) -> int:
    args, catalog = job.args, job.catalog
    if args.command == "library":
        package = catalog.load_entry(args.id)
        catalog.require_entry(args.id, package)
    elif job.full:
        package = catalog.load_backup(args.input)
    else:
        package = catalog.load_profile(args.input, extract=args.profile_only)
    review = preview(package, job.active().freeze(), save=job.save)
    if review.plan.steps or job.save:
        for issue in review.issues:
            print(issue.message, file=sys.stderr)
    result = job.pad.restore(review, load=reviewed_loader(package), publish_recovery=job.publish_recovery)
    if args.restore_json:
        entry = job.recovery.entry
        print(json.dumps({"restored_slot": result.slot, "name": package.contents.name,
                          "recovery_ids": [entry] if entry else [], "saved": job.save},
                         indent=2, ensure_ascii=False))
    elif not review.plan.steps and not job.save:
        print("Already matches. No changes sent.")
    else:
        report_verified(job.save)
    return 0


def register_profiles(commands: argparse._SubParsersAction, driver: Driver) -> None:
    """One grammar with legacy aliases and file-scope defaults set by each entry point."""
    required = driver is Driver.VADER5

    def write(item: argparse.ArgumentParser, *, alias: bool = True) -> None:
        write_options(item, required=required, slot_alias=alias and required)

    def scope(item: argparse.ArgumentParser) -> None:
        choices = item.add_mutually_exclusive_group()
        choices.add_argument("--full", action="store_true", help="include global settings for this exact pad and slot"
                             + (" (default)" if required else ""))
        choices.add_argument("--profile-only", action="store_true", help="portable profile without global settings"
                             + ("" if required else " (default)"))

    def put(item: argparse.ArgumentParser) -> None:
        register(item, restore, ProfileOptions())
        item.add_argument("--save", action="store_true", help="also save the active slot after verified edits")
        write(item)
        if not required:
            zero_based_guard(item)

    register_edits(commands, apply, slot_alias=required)
    reset = commands.add_parser("factory-reset", allow_abbrev=False,
                                help="reset the entire controller to factory defaults",
                                description="Requires --device and typed confirmation. Erases all four profiles, "
                                            "settings, unsaved edits, user calibration and pairing information.")
    register(reset, factory_reset, Effect.FACTORY_RESET)
    reset.set_defaults(recovery=None)
    slot = commands.add_parser("slot", allow_abbrev=False,
                               help="back up then switch profiles, which may persist pending edits")
    register(slot, switch, Effect.SELECT)
    slot.add_argument("destination", type=int, choices=range(1, 5))
    write(slot, alias=False)
    persist = commands.add_parser("save", allow_abbrev=False, help="save the current RAM including global settings")
    register(persist, save, Effect.SAVE)
    write(persist)
    capture = commands.add_parser("backup", allow_abbrev=False, help="export a restorable active profile")
    register(capture, backup, Effect.INSPECT)
    capture.add_argument("output", help="new file, existing files are never overwritten")
    capture.set_defaults(name=None)
    scope(capture)
    load = commands.add_parser("restore", allow_abbrev=False, help="restore a package into the active slot")
    load.add_argument("input", help="backup file or portable profile with --profile-only")
    put(load)
    scope(load)
    load.set_defaults(restore_json=not required)
    if not required:
        capture.add_argument("--name", help="local profile name")
        for command in (load, slot):
            command.add_argument("--directory", help="library directory for the automatic recovery copy")
    packages = commands.add_parser("library", allow_abbrev=False,
                                   help="local portable profiles (offline except backup/restore)")
    packages.add_argument("--directory", help="override the local profile directory")
    items = packages.add_subparsers(dest="library_command", required=True)
    register_library(items)
    add = items.add_parser("backup", help="add the active profile to the library", allow_abbrev=False)
    register(add, backup, Effect.INSPECT)
    add.add_argument("--name", help="local profile name")
    copy = items.add_parser("restore", help="restore only the profile into the active slot", allow_abbrev=False)
    copy.add_argument("id", help="library entry ID from list")
    put(copy)
    copy.set_defaults(restore_json=True)
