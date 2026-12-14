# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex 5 adaptive-trigger engine: detect a running game, apply its trigger config, reset on exit.

Mirrors Flydigi's own AdapterTriggerRunner.CheckGameRunning (1 s poll on process
names). Covers launchers the Steam wrapper cannot -- Heroic, umu, standalone.

Detection indexes primary process names and aliases. The Steam wrapper
can apply vibration presets immediately, even for a renamed executable.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from threading import Event
import time

from . import effects, games, prefs
from .runtime.engines import apex5_options
from .runtime.supervisor import stop_on_signal
from .runtime.auto import Choice, Engine, Poll, Session
from .runtime.auto_output import Driver, TriggerOutput, attached_nodes, log
from .runtime.processes import Game, Matches, Scanner


def _catalog_stamp(path: Path) -> tuple[int, ...] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns


def _scanner(index: dict[str, Game]) -> Scanner:
    for game in index.values():
        if game.get("isVibration"):
            effects.vibration_bindings(game)
    return Scanner(index)


class Catalog:
    """Replace the process index only after a successful catalog read."""

    def __init__(self) -> None:
        self.shared = games.DATA_DIR / "gamelist.json"
        self.path = games.data_path("gamelist.json")
        self.stamp = _catalog_stamp(self.path)
        index = games.process_index()
        self.scanner = _scanner(index)
        log(f"watching for {len(index)} process names")

    def refresh(self) -> bool:
        stamp = _catalog_stamp(self.shared)
        if stamp is not None:
            self.path = self.shared
        elif self.path != self.shared:
            stamp = _catalog_stamp(self.path)
        if stamp == self.stamp:
            return False
        self.stamp = stamp
        try:
            index = games.process_index(games.load(self.path))
            self.scanner = _scanner(index)
        except (OSError, ValueError) as exc:
            log(f"keeping previous game list: {exc}")
            return False
        log(f"game list reloaded: watching for {len(index)} process names")
        return True


def choices(matches: Matches, settings: prefs.Prefs, active: Session | None) -> tuple[Choice, ...]:
    """Rank the strongest evidence for each ID. Keep same-ID session metadata."""
    selected: dict[str, Choice] = {}
    ranked = sorted(matches.items(), key=lambda row: (row[1][1], row[0]), reverse=True)
    for pid, (game, confidence) in ranked:
        key = prefs.key(game)
        if not confidence or key in selected:
            continue
        if active and active.selected.key == key:
            game = active.selected.game
        selected[key] = Choice(key, game, settings.route(game), settings.auto(game),
                               pid if confidence >= 2 else None)
    return tuple(selected.values())


def watch(args: argparse.Namespace, stopped: Event) -> None:
    try:
        catalog = Catalog()
    except FileNotFoundError as exc:
        sys.exit(exc.strerror)
    settings = prefs.Prefs()
    if settings.error:
        log(f"Auto suspended: {settings.error}")

    engine = Engine(TriggerOutput(stopped.is_set), Driver(), reassert=args.reassert,
                    stopping=stopped.is_set, log=log)
    try:
        while not stopped.is_set():
            if catalog.refresh():
                engine.reload(preferences=False)
            if settings.changed():
                settings = prefs.Prefs()
                engine.reload(preferences=True)
                catalog.scanner.reset()
                log(f"Auto suspended: {settings.error}" if settings.error else "preferences reloaded")

            running = choices(catalog.scanner.refresh(), settings, engine.active)
            primary = args.device if args.device is not None else settings.primary_pad()
            nodes = attached_nodes() if any(item.enabled and item.route == "vibration"
                                            for item in running) else ()
            engine.tick(Poll(time.monotonic(), running, primary, nodes))
            stopped.wait(args.interval)
    finally:
        engine.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    apex5_options(parser)
    args = parser.parse_args()
    with stop_on_signal() as stopped:
        watch(args, stopped)


if __name__ == "__main__":
    main()
