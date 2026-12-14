# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Steam launch wrapper: apply a game's trigger config, run it, reset on exit.

Steam launch options:
    /path/to/flydigi-run "DEATH STRANDING 2" -- %command%

The wrapper applies vibration presets at launch, even for renamed processes.
Other routes launch without a preset. Enable DualSense separately per pad.
"""
import os
import signal
import subprocess
import sys
from contextlib import ExitStack

from .common import Effect, run, signal_handlers
from flydigi import effects, games, registry


def log(msg):
    print(f"[flydigi-run] {msg}", file=sys.stderr, flush=True)


def apply_config(name, session):
    """Keep the selected handle for cleanup, including after a partial bind."""
    try:
        game = games.find(name)
    except (KeyError, OSError) as exc:
        log(f"no config: {exc}")
        return

    tier = games.tier(game)
    log(f"{game.get('enGameName')} (id={game.get('id')}, tier={tier})")
    if tier != "vibration":
        log(f"tier '{tier}' not implemented yet; launching without trigger config")
        return

    try:
        effects.vibration_bindings(game)
    except ValueError as exc:
        log(f"invalid preset: {exc}; launching without trigger config")
        return

    try:
        ctrl = session.enter_context(registry.open_capable_pad(None, "adaptive_triggers"))
        session.callback(reset, ctrl)
        for side, ok in effects.apply_game(ctrl, game):
            log(f"  {side}: {'ok' if ok else 'no ack' if ok is False else 'skipped'}")
    except registry.DeviceNotFound as exc:
        log(f"{exc}; launching without trigger config")
    except (OSError, registry.DeviceBusy) as exc:
        log(f"controller error: {exc}; launching anyway")


def reset(ctrl):
    result = effects.reset_triggers(ctrl)
    status = "triggers reset" if result.confirmed else "trigger reset unacknowledged"
    log(f"{status} on {ctrl.path}: {result.summary()}")


EFFECT = Effect.LIVE


def command(argv, context):
    if "--" not in argv:
        sys.exit('usage: flydigi-run "<game name>" -- %command%')
    split = argv.index("--")
    name = " ".join(argv[:split]).strip()
    command = argv[split + 1 :]
    if not name or not command:
        sys.exit('usage: flydigi-run "<game name>" -- %command%')

    with ExitStack() as session:
        apply_config(name, session)
        proc = subprocess.Popen(command)

        def forward(signum, _frame):
            proc.send_signal(signum)

        with signal_handlers(forward, signal.SIGTERM, signal.SIGINT):
            return proc.wait()


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
