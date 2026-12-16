# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""GPA6 command dispatch for both installed controller tools."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import sys
from typing import Generic
import wave

from ... import device, identity
from ...application.gpa6_edit import Draft as C
from ...domain.devices import Driver
from ...drivers.gpa6_pad import Gpa6Pad
from ..common import Context, Effect, resolve, run
from .options import check_guards, expected_slot
from .parser import build_parser
from .session import Invocation


class Commands(Generic[C]):
    def __init__(self, pad_type: type[Gpa6Pad[C]]) -> None:
        self.pad_type: type[Gpa6Pad[C]] = pad_type

    def build_parser(self) -> argparse.ArgumentParser:
        return build_parser(self.pad_type.driver)

    def main(self, argv: list[str] | None = None, context: Context | None = None) -> int:
        return run(argv, context, self.command, interrupt=130,
                   errors=(device.DeviceNotFound, device.DeviceBusy, identity.WrongDevice, OSError, ValueError, wave.Error))

    def command(self, argv: list[str], context: Context) -> int:
        parser = self.build_parser()
        required = self.pad_type.driver is Driver.VADER5
        args = parser.parse_args(argv)
        effect = resolve(parser, args)
        check_guards(parser, args, effect)
        if effect in (Effect.SELECT, Effect.WRITE, Effect.SAVE, Effect.LIVE):
            consent = getattr(args, "experimental", False)
            if required and (expected_slot(args) is None or not consent):
                parser.error("Configuration changes require --from-slot and --yes")
            if not consent:
                parser.error("configuration writes and grip output require --experimental")
        if effect is Effect.FACTORY_RESET or (required and effect not in (Effect.OFFLINE, Effect.FILE)):
            args.device = (args.device or "").strip()
            if not args.device:
                parser.error("--device needs a selector")
        try:
            with ExitStack() as cleanup:
                return args.handler(Invocation(self.pad_type, parser, args, context, effect, cleanup))
        except KeyboardInterrupt:
            if effect is Effect.LIVE:
                return 0
            if effect is Effect.FACTORY_RESET:
                print("Interrupted. Factory Reset unverified. Reconnect and reload. Do not repeat the reset.",
                      file=sys.stderr)
            elif effect in (Effect.WRITE, Effect.SAVE, Effect.SELECT):
                print("Interrupted. Controller changes are unconfirmed. Verify before retrying.", file=sys.stderr)
            return 130
