# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One CLI transaction on a checked GPA6 controller and its active slot."""
from __future__ import annotations

import argparse
from abc import ABC, abstractmethod
from contextlib import ExitStack
from dataclasses import dataclass, replace
from functools import cached_property
import json
import os
from pathlib import Path
import sys
from threading import Event
from typing import Any, ClassVar, Generic

from .. import device, identity
from ..application.gpa6_edit import Draft as C, edited
from ..application.gpa6_profiles import BatchWrite, FactoryReset, plan_active
from ..application.restore import preview
from ..application.settings import SettingChange, set_settings
from ..codecs.gpa6 import rules
from ..codecs.gpa6.wire import ReloadRequired
from ..domain.devices import Driver
from ..domain.gpa6_profile import Snapshot
from ..drivers.gpa6_pad import Gpa6Pad
from ..drivers.settings import ProfileSettings
from ..runtime.gpa6_reset import reset_and_read
from ..storage.catalog import Catalog, Publisher, reviewed_loader
from .common import Command, Context, Effect, register, resolve, run
from .gpa6_edits import read_edits, register_edits, show
from .gpa6_options import check_guards, expected_slot, write_options, zero_based_guard
from .library import backup_entry, register_library


def run_profiles(argv: list[str] | None, context: Context | None, command: Command, *,
                 errors: tuple[type[Exception], ...] = ()) -> int:
    return run(argv, context, command, interrupt=130,
               errors=(device.DeviceNotFound, device.DeviceBusy, identity.WrongDevice, OSError, ValueError, *errors))


@dataclass(frozen=True)
class Invocation(ABC, Generic[C]):
    """Open lazily, after effect checks and external document decoding.

    The adapters bind the permitted transport and existing public output
    for each command. Offline files never select a pad.
    """
    parser: argparse.ArgumentParser
    args: argparse.Namespace
    context: Context
    effect: Effect
    cleanup: ExitStack

    driver: ClassVar[Driver]
    require_origin: ClassVar[bool]
    full_by_default: ClassVar[bool]

    @staticmethod
    def file_options(backup: argparse.ArgumentParser, restore: argparse.ArgumentParser,
                     slot: argparse.ArgumentParser) -> None:
        """Register optional paths and output controls supported by this entry point."""

    @abstractmethod
    def open_pad(self) -> Gpa6Pad[C]: ...

    def batch(self, current: C, wanted: C, *, edit_globals: bool) -> BatchWrite:
        return BatchWrite(current.freeze(), wanted.freeze(), save=self.save, edit_globals=edit_globals)

    def write_config(self, request: BatchWrite) -> C:
        return self.pad.write_editor(request, publish_recovery=self.publish_recovery)

    def save_current(self, current: C) -> C:
        return self.write_config(self.batch(current, current, edit_globals=False))

    @abstractmethod
    def exported(self, snapshot: Snapshot, *, full: bool) -> None: ...

    @abstractmethod
    def selected(self, slot: int, *, unchanged: bool) -> None: ...

    @abstractmethod
    def saved(self, config: C) -> None: ...

    @cached_property
    def pad(self) -> Gpa6Pad[C]:
        if self.effect in (Effect.OFFLINE, Effect.FILE):
            raise ValueError("An offline command cannot open a controller")
        pad = self.open_pad()
        if pad.driver is not self.driver:
            raise ValueError("Selected controller does not match the requested driver")
        return pad

    @cached_property
    def catalog(self) -> Catalog:
        return Catalog(self.driver, getattr(self.args, "directory", None))

    @property
    def expected_slot(self) -> int | None:
        return expected_slot(self.args)

    @property
    def save(self) -> bool:
        return self.effect is Effect.SAVE

    @property
    def full(self) -> bool:
        return self.args.full or (self.full_by_default and not self.args.profile_only)

    def active(self, *, verify_global: bool = False) -> C:
        current = self.pad.read(verify_global=verify_global)
        slot = current.active_slot()
        if self.expected_slot is not None and slot != self.expected_slot:
            raise ReloadRequired(f"expected slot {self.expected_slot + 1}, found slot {slot + 1}. "
                                 "No slot switch sent.")
        return current

    @cached_property
    def recovery(self) -> Publisher:
        operation = "restore" if self.args.command in ("library", "restore") else (
            "switch" if self.args.command == "slot" else "edit")
        return self.catalog.publisher(operation, path=self.args.recovery)

    def publish_recovery(self, before: C) -> Path:
        """Only the driver calls this, under its claim and before dispatch."""
        path = self.recovery(before)
        label = "Recovery profile" if getattr(self.args, "restore_json", False) else "Recovery copy"
        print(f"{label}: {path}", file=sys.stderr, flush=True)
        return path

    @classmethod
    def command(cls, parser: argparse.ArgumentParser, argv: list[str], context: Context) -> int:
        args = parser.parse_args(argv)
        effect = resolve(parser, args)
        check_guards(parser, args, effect)
        if effect in (Effect.SELECT, Effect.WRITE, Effect.SAVE, Effect.LIVE):
            consent = getattr(args, "experimental", False)
            if cls.require_origin and (expected_slot(args) is None or not consent):
                parser.error("Configuration changes require --from-slot and --yes")
            if not consent:
                parser.error("configuration writes and grip output require --experimental")
        if effect is Effect.FACTORY_RESET or (cls.require_origin and effect not in (Effect.OFFLINE, Effect.FILE)):
            args.device = (args.device or "").strip()
            if not args.device:
                parser.error("--device needs a selector")
        try:
            with ExitStack() as cleanup:
                return args.handler(cls(parser, args, context, effect, cleanup))
        except KeyboardInterrupt:
            if effect is Effect.LIVE:
                return 0
            if effect is Effect.FACTORY_RESET:
                print("Interrupted. Factory Reset unverified. Reconnect and reload. Do not repeat the reset.",
                      file=sys.stderr)
            elif effect in (Effect.WRITE, Effect.SAVE, Effect.SELECT):
                print("Interrupted. Controller changes are unconfirmed. Verify before retrying.", file=sys.stderr)
            return 130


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
    job.saved(job.save_current(current))
    return 0


def switch(job: Invocation[C]) -> int:
    destination = job.args.destination - 1
    # A guarded switch reviews the entire outgoing slot, including RAM 1.
    # An unguarded switch captures it once inside the driver's claim.
    review = job.active().freeze() if job.expected_slot is not None else None
    if job.require_origin and job.expected_slot != destination:
        print("Switching can persist pending edits.", file=sys.stderr)
    selected = job.pad.switch(destination, expected_config=review, expected_slot=job.expected_slot,
                              publish_recovery=job.publish_recovery)
    job.selected(selected.active_slot(), unchanged=job.expected_slot == destination)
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
    job.exported(snapshot, full=job.full)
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


def register_profiles(commands: argparse._SubParsersAction, session: type[Invocation[Any]]) -> None:
    """One grammar with legacy aliases and file-scope defaults set by each entry point."""
    required = session.require_origin

    def write(item: argparse.ArgumentParser, *, alias: bool = True) -> None:
        write_options(item, require_slot=required, require_consent=required, slot_alias=alias and required)

    def scope(item: argparse.ArgumentParser) -> None:
        choices = item.add_mutually_exclusive_group()
        choices.add_argument("--full", action="store_true", help="include global settings for this exact pad and slot"
                             + (" (default)" if session.full_by_default else ""))
        choices.add_argument("--profile-only", action="store_true", help="portable profile without global settings"
                             + ("" if session.full_by_default else " (default)"))

    def put(item: argparse.ArgumentParser) -> None:
        register(item, restore, lambda args: Effect.SAVE if args.save else Effect.WRITE)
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
    load.set_defaults(restore_json=False)
    session.file_options(capture, load, slot)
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
