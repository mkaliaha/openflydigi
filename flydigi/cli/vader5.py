# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Experimental configuration for Vader 5 Pro GPA6 (130, 7.2.2.8)."""
from __future__ import annotations

import argparse

from .. import registry
from ..domain.devices import Driver
from ..domain.gpa6_profile import Snapshot
from ..domain.vader5 import Config
from ..drivers import bus, vader5
from .common import Context
from .gpa6_options import device_selector
from .gpa6_profiles import Invocation, register_profiles, report_verified, run_profiles


class VaderCommands(Invocation[Config]):
    """Require the original selector and slot before lending a restricted handle."""
    driver = Driver.VADER5
    require_origin = True
    full_by_default = True

    def open_pad(self) -> vader5.Gpa6Vader5:
        target = registry.resolve_vader5(self.args.device)
        ctrl = self.cleanup.enter_context(bus.open_gpa6_pad(target.observation.path))
        return vader5.Gpa6Vader5(ctrl, target.uid)

    def exported(self, snapshot: Snapshot, *, full: bool) -> None:
        slot = snapshot.source()["slot"] + 1
        if full:
            print(f"Backed up {snapshot.uid} slot {slot} and global settings to {self.args.output}")
        else:
            print(f"Exported profile {slot} without global settings to {self.args.output}")

    def selected(self, slot: int, *, unchanged: bool) -> None:
        if unchanged:
            print(f"Profile {slot + 1} is already active. No changes sent.")
        else:
            print(f"Verified active profile {slot + 1}.")

    def saved(self, config: Config) -> None:
        report_verified(True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
        epilog="Tested in firmware emulation only. Apply can persist without Save. "
               "See docs/reference/vader5-cli.md for the edit format.")
    device_selector(parser)
    register_profiles(parser.add_subparsers(dest="command", required=True), VaderCommands)
    return parser


def command(argv: list[str], context: Context) -> int:
    return VaderCommands.command(build_parser(), argv, context)


def main(argv: list[str] | None = None, context: Context | None = None) -> int:
    return run_profiles(argv, context, command)
