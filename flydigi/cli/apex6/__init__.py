# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Experimental Apex 6 / 6 Pro settings, profiles, snapshots and grip output."""
from __future__ import annotations

import wave

from ... import device, identity
from ..common import Context, run
from .parser import build_parser
from .session import Invocation


def command(argv: list[str], context: Context) -> int:
    return Invocation.command(build_parser(), argv, context)


def main(argv: list[str] | None = None, context: Context | None = None) -> int:
    return run(argv, context, command, interrupt=130,
               errors=(OSError, ValueError, wave.Error, identity.WrongDevice,
                       device.DeviceNotFound, device.DeviceBusy))
