# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Select an outgoing GPA6 slot without ever implicitly switching profiles."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ...registry import DEVICE_HELP
from ..common import Effect


class _Guard(argparse.Action):
    """A later flag cannot silently replace the target, slot or recovery path."""

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        if self.dest in ("device", "recovery"):
            if getattr(namespace, self.dest, None) is not None:
                if self.dest == "device":
                    parser.error("Specify --device only once")
                parser.error("Specify the recovery path only once")
        elif expected_slot(namespace) is not None:
            parser.error("Specify the active slot only once with --from-slot or --slot")
        setattr(namespace, self.dest, values)


def device_selector(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--device", metavar="SELECTOR", action=_Guard, help=DEVICE_HELP)


def slot_guard(parser: argparse.ArgumentParser, *, required: bool = False, alias: bool = False) -> None:
    names = ("--from-slot", "--slot") if alias else ("--from-slot",)
    parser.add_argument(*names, dest="from_slot", type=int, choices=range(1, 5), required=required,
                        action=_Guard, help="require this active profile (1..4), without selecting it")


def zero_based_guard(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--slot", type=int, choices=range(4), action=_Guard,
                        help="older zero-based alternative to --from-slot (0..3)")


def write_options(parser: argparse.ArgumentParser, *, required: bool = False,
                  slot_alias: bool = False, live: bool = False) -> None:
    slot_guard(parser, required=required, alias=slot_alias)
    if not live:
        parser.add_argument("--recovery", type=Path, action=_Guard, metavar="NEW_FILE",
                            help="choose the automatic pre-write backup path")
    parser.add_argument("--yes", "--experimental", action="store_true", dest="experimental",
                        default=argparse.SUPPRESS, required=required,
                        help="allow vibration output" if live else "allow experimental writes that may persist immediately")


def expected_slot(args: argparse.Namespace) -> int | None:
    outgoing = getattr(args, "from_slot", None)
    if outgoing is None:
        return getattr(args, "slot", None)  # Original zero-based Apex restore option.
    return int(outgoing) - 1


def check_guards(parser: argparse.ArgumentParser, args: argparse.Namespace, effect: Effect) -> None:
    """Only show and edit previews accept an explicit slot on the inspection path."""
    if effect is Effect.INSPECT:
        if getattr(args, "recovery", None) is not None:
            parser.error("--recovery requires a write")
        if expected_slot(args) is not None and args.command not in ("show", "apply"):
            parser.error("Use show --from-slot for a guarded inspection")
