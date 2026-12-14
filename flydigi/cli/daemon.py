# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Start and supervise the selected game auto-mode engines."""
import argparse

from .common import Effect, register, resolve, run
from flydigi.runtime.engines import ENGINES
from flydigi.runtime.supervisor import stop_on_signal, supervise


def command(argv, context):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", action="append", choices=ENGINES,
                        help="engine to supervise (repeatable, defaults to all registered engines)")
    for engine in ENGINES.values():
        if engine.add_options:
            engine.add_options(parser)
    register(parser, execute, Effect.LIVE)
    args = parser.parse_args(argv)
    resolve(parser, args)
    return args.handler(args, parser, context)


def execute(args, parser, context):
    selected = dict.fromkeys(args.engine or ENGINES)
    commands = {name: ENGINES[name].command(args) for name in selected}
    with stop_on_signal() as stopped:
        supervise(commands, stopped, cwd=context.root)


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
