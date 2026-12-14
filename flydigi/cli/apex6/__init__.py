# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Experimental Apex 6 / 6 Pro settings, profiles, snapshots and grip output."""
from __future__ import annotations

from contextlib import ExitStack
import sys
import wave

from ... import device, identity
from ..common import Context, Effect, resolve, run
from ..gpa6_options import check_guards
from .parser import build_parser
from .session import Invocation


def command(argv: list[str], context: Context) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    effect = resolve(parser, args)
    check_guards(parser, args, effect)
    if effect not in (Effect.OFFLINE, Effect.FILE, Effect.INSPECT) and not args.experimental:
        parser.error("configuration writes and grip output require --experimental")
    try:
        with ExitStack() as cleanup:
            return args.handler(Invocation(parser, args, context, effect, cleanup))
    except KeyboardInterrupt:
        if effect is Effect.LIVE:
            return 0
        if effect in (Effect.WRITE, Effect.SAVE, Effect.SELECT):
            print("Interrupted. Controller changes are unconfirmed. Verify before retrying.", file=sys.stderr)
        return 130


def main(argv: list[str] | None = None, context: Context | None = None) -> int:
    return run(argv, context, command, interrupt=130,
               errors=(OSError, ValueError, wave.Error, identity.WrongDevice,
                       device.DeviceNotFound, device.DeviceBusy))
