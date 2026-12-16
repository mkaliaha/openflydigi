# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Local GPA6 library commands. Only portable profiles leave the catalog."""
from __future__ import annotations

import argparse
import json

from ...domain.gpa6_profile import Snapshot
from ...storage.catalog import Catalog
from ..common import Effect, register
from .session import Invocation


def backup_entry(catalog: Catalog, current: Snapshot, *, name: str | None) -> int:
    entry = catalog.add(current, name=name)
    print(json.dumps({"id": entry, **catalog.library.get(entry).describe()}, indent=2, ensure_ascii=False))
    return 0


def list_profiles(job: Invocation) -> int:
    print(json.dumps(job.catalog.library.list(), indent=2, ensure_ascii=False))
    return 0


def show(job: Invocation) -> int:
    print(job.catalog.library.portable_bytes(job.args.id).decode(), end="")
    return 0


def import_profile(job: Invocation) -> int:
    entry = job.catalog.library.import_file(job.args.input, name=job.args.name)
    print(json.dumps({"id": entry}))
    return 0


def export(job: Invocation) -> int:
    job.catalog.library.export(job.args.id, job.args.output)
    print(json.dumps({"exported": job.args.output}))
    return 0


def remove(job: Invocation) -> int:
    job.catalog.library.remove(job.args.id)
    print(json.dumps({"removed": job.args.id}))
    return 0


def register_library(commands: argparse._SubParsersAction) -> None:
    """Library files are accessible without discovery, selector or controller handle."""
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
