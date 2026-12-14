# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Local GPA6 library commands. Only portable profiles leave the catalog."""
from __future__ import annotations

import argparse
import json
from typing import Any

from ..domain.gpa6_profile import Snapshot
from ..storage.catalog import Catalog
from ..storage.gpa6_packages import Library
from .common import Effect, register


def backup_entry(catalog: Catalog, current: Snapshot, *, name: str | None) -> int:
    entry = catalog.add(current, name=name)
    print(json.dumps({"id": entry, **catalog.library.get(entry).describe()}, indent=2, ensure_ascii=False))
    return 0


def register_library(commands: argparse._SubParsersAction) -> None:
    """Library files are accessible without discovery, selector or controller handle."""
    def open_library(invocation: Any) -> tuple[argparse.Namespace, Library]:
        return invocation.args, invocation.catalog.library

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
