# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Launch commands for the engines shipped with game auto mode."""
import argparse
from dataclasses import dataclass
import math
import sys
from typing import Callable, Optional, Sequence


@dataclass(frozen=True)
class Engine:
    """Build argv for one foreground process. Optional CLI flags belong to the engine."""

    command: Callable[[argparse.Namespace], Sequence[str]]
    add_options: Optional[Callable[[argparse.ArgumentParser], None]] = None


def _seconds(value: str) -> float:
    seconds = float(value)
    if not math.isfinite(seconds) or seconds < 0:
        raise argparse.ArgumentTypeError("expected a finite, nonnegative number of seconds")
    return seconds


def apex5_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("Apex 5 adaptive triggers")
    group.add_argument("--interval", type=_seconds, default=1.0,
                       help="seconds between Apex 5 game scans (default: 1)")
    group.add_argument("--reassert", type=_seconds, default=0.0,
                       help="reapply the Apex 5 vibration bind every N seconds (0 disables)")
    group.add_argument("--device", metavar="SELECTOR",
                       help="override the Apex 5 primary pad for single-pad routes")


def apex5_command(args: argparse.Namespace) -> list[str]:
    command = [sys.executable, "-m", "flydigi.auto_apex5",
               "--interval", str(args.interval), "--reassert", str(args.reassert)]
    if args.device is not None:
        command.append("--device=" + args.device)
    return command


# Each factory returns argv for one long-running foreground process. Configuration,
# game detection, hardware and any helper processes belong to that engine.
ENGINES = {
    "apex5": Engine(apex5_command, apex5_options),
    "apex6": Engine(lambda _args: [sys.executable, "-m", "flydigi.auto_apex6"]),
}
