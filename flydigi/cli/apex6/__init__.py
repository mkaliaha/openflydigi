# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Experimental Apex 6 / 6 Pro settings, profiles, snapshots and grip output."""
from __future__ import annotations

import wave

from ..common import Context
from ..gpa6_profiles import run_profiles
from .parser import build_parser
from .session import Invocation


def command(argv: list[str], context: Context) -> int:
    return Invocation.command(build_parser(), argv, context)


def main(argv: list[str] | None = None, context: Context | None = None) -> int:
    return run_profiles(argv, context, command, errors=(wave.Error,))
