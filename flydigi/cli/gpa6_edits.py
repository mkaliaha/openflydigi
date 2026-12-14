# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Shared GPA6 edit-file command grammar and decoded controller readout."""
from __future__ import annotations

import argparse
import json
from typing import Any, Callable

from ..codecs.gpa6 import blocks, inspection, rules
from ..domain.gpa6_profile import Snapshot
from ..storage.gpa6_packages import load_changes
from .common import Effect, register
from .gpa6_options import slot_guard, write_options


def _effect(args: argparse.Namespace) -> Effect:
    if args.preview:
        return Effect.INSPECT
    return Effect.SAVE if args.save else Effect.WRITE


def register_edits(commands: argparse._SubParsersAction, handler: Callable[..., Any], *,
                   slot_alias: bool = False) -> None:
    show = commands.add_parser("show", help="inspect current settings, mapping, lighting and vibration",
                               allow_abbrev=False)
    register(show, handler, Effect.INSPECT)
    show.add_argument("--preview", metavar="EDITS", help="show proposed JSON edits without writing")
    slot_guard(show)
    apply = commands.add_parser("apply", help="preview or apply a GPA6 JSON edit file to the active slot",
                                allow_abbrev=False)
    register(apply, handler, _effect)
    apply.add_argument("file", metavar="EDITS")
    intent = apply.add_mutually_exclusive_group()
    intent.add_argument("--preview", action="store_true", help="show the resulting configuration without writing")
    intent.add_argument("--save", action="store_true", help="also save the active slot after verified edits")
    write_options(apply, slot_alias=slot_alias)


def read_edits(args: argparse.Namespace) -> dict[str, Any] | None:
    path = args.preview if args.command == "show" else args.file
    return None if path is None else load_changes(path)


def show(snapshot: Snapshot, *, preview: bool, vibration: Callable[[str], dict[str, Any]]) -> None:
    source = snapshot.source()
    print(json.dumps({
        "uid": snapshot.uid, "slot": source["slot"] + 1,
        "mock": source["mock"], "preview": preview,
        "settings": blocks.global_config(snapshot.block(1), source["format_versions"][0]),
        "lighting": blocks.lighting_config(snapshot.block(4)),
        "mapping": inspection.describe(snapshot.block(5), rules=rules.from_info(source)),
        "vibration": {target: vibration(target) for target in ("grips", "left", "right")},
    }, ensure_ascii=False, indent=2))
