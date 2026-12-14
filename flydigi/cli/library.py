# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Local GPA6 library commands. Only portable profiles leave the catalog."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable

from ..application.restore import preview
from ..domain.devices import Driver
from ..domain.gpa6_profile import Package, Snapshot
from ..drivers import restore as restores
from ..storage.catalog import Catalog, reviewed_loader
from ..storage.gpa6_packages import Library
from .common import Effect, register
from .gpa6_options import write_options, zero_based_guard


def register_library(commands: argparse._SubParsersAction, driver: Driver, *,
                     backup: Callable[..., Any], restore: Callable[..., Any],
                     arguments: Callable[[Any], argparse.Namespace] | None = None) -> None:
    """Keep local catalog operations independent of the two device-facing leaves."""
    _register_offline(commands, driver, arguments=arguments)
    capture = commands.add_parser("backup", help="add the active profile to the library", allow_abbrev=False)
    register(capture, backup, Effect.INSPECT)
    capture.add_argument("--name", help="local profile name")

    put = commands.add_parser("restore", help="restore only the profile into the active slot", allow_abbrev=False)
    register(put, restore, lambda args: Effect.SAVE if args.save else Effect.WRITE)
    put.add_argument("id", help="library entry ID from list")
    put.add_argument("--save", action="store_true")
    if driver is Driver.VADER5:
        write_options(put, require_slot=True, require_consent=True, slot_alias=True)
    else:
        write_options(put)
        zero_based_guard(put)


def backup_entry(catalog: Catalog, current: Snapshot, *, name: str | None) -> int:
    entry = catalog.add(current, name=name)
    print(json.dumps({"id": entry, **catalog.library.get(entry).describe()}, indent=2, ensure_ascii=False))
    return 0


def restore_profile(catalog: Catalog, args: argparse.Namespace, ctrl: Any,
                    current: Snapshot, package: Package) -> int:
    """Bind the reviewed bytes and recovery destination before claimed dispatch."""
    if args.command == "library":
        catalog.require_entry(args.id, package)
    review = preview(package, current, save=args.save)
    publisher = catalog.publisher("restore", path=args.recovery)

    def backup_before(config: Any) -> None:
        for issue in review.issues:
            print(issue.message, file=sys.stderr)
        path = publisher(config)
        print(f"Recovery profile: {path}", file=sys.stderr, flush=True)

    execute = restores.apex if catalog.driver is Driver.APEX6 else restores.vader
    result = execute(ctrl, review, load=reviewed_loader(package), publish_recovery=backup_before)
    print(json.dumps({"restored_slot": result.slot, "name": review.package.contents.name,
                      "recovery_ids": [publisher.entry] if publisher.entry else [],
                      "saved": args.save}, indent=2, ensure_ascii=False))
    return 0


def _register_offline(commands: argparse._SubParsersAction, driver: Driver, *,
                      arguments: Callable[[Any], argparse.Namespace] | None = None) -> None:
    """Adapt each parser's invocation without requesting a controller handle."""
    def open_library(invocation: Any) -> tuple[argparse.Namespace, Library]:
        args = arguments(invocation) if arguments else invocation
        return args, Catalog(driver, args.directory).library

    def list_profiles(invocation: Any) -> int:
        _, library = open_library(invocation)
        print(json.dumps(library.list(), indent=2, ensure_ascii=False))
        return 0

    def show(invocation: Any) -> int:
        args, library = open_library(invocation)
        print(library.portable_bytes(args.id).decode(), end="")
        return 0

    def import_profile(invocation: Any) -> int:
        args, library = open_library(invocation)
        print(json.dumps({"id": library.import_file(args.input, name=args.name)}))
        return 0

    def export(invocation: Any) -> int:
        args, library = open_library(invocation)
        library.export(args.id, args.output)
        print(json.dumps({"exported": args.output}))
        return 0

    def remove(invocation: Any) -> int:
        args, library = open_library(invocation)
        library.remove(args.id)
        print(json.dumps({"removed": args.id}))
        return 0

    register(commands.add_parser("list", help="list profiles and any invalid entries"),
             list_profiles, Effect.OFFLINE)
    for action, handler, effect in (("show", show, Effect.OFFLINE), ("remove", remove, Effect.FILE),
                                    ("export", export, Effect.FILE)):
        item = commands.add_parser(action)
        register(item, handler, effect)
        item.add_argument("id", help="library entry ID from list")
        if action == "export":
            item.add_argument("output", help="new portable profile file without global settings")
    item = commands.add_parser("import", help="add a portable profile, omitting any global settings")
    register(item, import_profile, Effect.FILE)
    item.add_argument("input")
    item.add_argument("--name", help="local profile name")
