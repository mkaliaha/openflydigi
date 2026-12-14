# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Select an outgoing GPA6 slot without ever implicitly switching profiles."""
from __future__ import annotations

import argparse
from pathlib import Path


def write_options(parser: argparse.ArgumentParser, *, require_slot: bool = False,
                  require_consent: bool = False, slot_alias: bool = False) -> None:
    names = ("--from-slot", "--slot") if slot_alias else ("--from-slot",)
    parser.add_argument(*names, dest="from_slot", type=int, choices=range(1, 5), required=require_slot,
                        help="require this active profile (1..4), without selecting it")
    parser.add_argument("--recovery", type=Path, metavar="NEW_FILE",
                        help="choose the automatic pre-write backup path")
    parser.add_argument("--yes", "--experimental", action="store_true", dest="experimental",
                        default=argparse.SUPPRESS, required=require_consent,
                        help="allow experimental writes that may persist immediately")


def expected_slot(args: argparse.Namespace) -> int | None:
    outgoing = getattr(args, "from_slot", None)
    if outgoing is None:
        return getattr(args, "slot", None)  # Original zero-based Apex restore option.
    if getattr(args, "slot", None) is not None:
        raise ValueError("Specify only one of --from-slot and the older zero-based --slot")
    return int(outgoing) - 1
