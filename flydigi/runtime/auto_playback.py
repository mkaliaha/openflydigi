# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One xHaptics owner per UUID. Audio sources and the single UDP listener differ."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol


Routes = dict[str, dict[str, str]]
Sources = dict[tuple[str, str], list[str]]
RETRY_DELAY = 5.0


@dataclass(frozen=True)
class Poll:
    now: float
    enabled: Routes
    running: frozenset[str]
    sources: Sources


@dataclass(frozen=True)
class Owners:
    busy: frozenset[str]
    udp: bool


class Process(Protocol):
    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


@dataclass
class Session:
    game: str
    mode: str
    source: str
    process: Process
    missing_since: float | None = None


class Output(Protocol):
    def owners(self, selectors: set[str]) -> Owners: ...
    def audible(self, streams: set[str]) -> set[str]: ...
    def start(self, selector: str, game: str, mode: str, source: str) -> Process | None: ...
    def stop(self, process: Process) -> None: ...


def choose(serials: list[str], current: str | None, active: set[str]) -> str | None:
    """Keep the current stream through quiet scenes unless another is audible."""
    if current in serials and (len(serials) == 1 or current in active):
        return current
    return next((s for s in serials if s in active), current if current in serials else None)


class Sessions:
    def __init__(self, output: Output, *, grace: float, stopping: Callable[[], bool]) -> None:
        self.output = output
        self.grace = grace
        self.stopping = stopping
        self.players: dict[str, Session] = {}
        self.retry: dict[str, float] = {}

    def stop(self, selector: str) -> None:
        self.output.stop(self.players[selector].process)
        del self.players[selector]

    def close(self) -> None:
        for selector in tuple(self.players):
            self.stop(selector)

    def _settle(self, poll: Poll) -> None:
        for selector, session in list(self.players.items()):
            mode = poll.enabled.get(selector, {}).get(session.game)
            available = poll.sources.get((session.game, session.mode), [])
            result = session.process.poll()
            if result is not None:
                # Even a clean but unexpected exit must not spin up a new
                # renderer every poll while the same source remains visible.
                if session.source in available and mode == session.mode:
                    self.retry[selector] = poll.now + RETRY_DELAY
                self.stop(selector)
            elif mode != session.mode:
                self.stop(selector)
            elif session.source in available:
                session.missing_since = None
            else:
                # A launcher distinguishes game exit from capture loss. Give
                # it time to report the result before requesting a clean stop.
                if session.missing_since is None:
                    session.missing_since = poll.now
                if session.game not in poll.running or poll.now - session.missing_since >= self.grace:
                    self.stop(selector)

    def tick(self, poll: Poll) -> None:
        self._settle(poll)
        if not poll.sources or self.stopping():
            return
        owners = self.output.owners(poll.enabled.keys() - self.players.keys())
        udp_taken = owners.udp or any(item.mode != "audio" for item in self.players.values())
        probes: set[str] = set()
        targets: dict[str, Sources] = {}
        for selector, routes in poll.enabled.items():
            current = self.players.get(selector)
            if current is None:
                if selector in owners.busy or poll.now < self.retry.get(selector, 0):
                    continue
            else:
                if current.missing_since is not None:
                    continue
                if len(poll.sources[current.game, current.mode]) == 1:
                    continue
                routes = {current.game: current.mode}
            choices: Sources = {}
            for game, mode in routes.items():
                streams = poll.sources.get((game, mode))
                if streams:
                    choices[game, mode] = streams
                    if mode == "audio":
                        probes.update(streams)
            targets[selector] = choices
        active = self.output.audible(probes) if probes else set()
        for selector, choices in targets.items():
            current = self.players.get(selector)
            for (game, mode), available in choices.items():
                source = (choose(available, current.source if current else None, active)
                          if mode == "audio" else None if udp_taken else mode)
                if not source:
                    continue
                if self.stopping():
                    return
                if current and current.source == source:
                    break
                if current:
                    self.stop(selector)
                    if self.stopping():
                        return
                process = self.output.start(selector, game, mode, source)
                if process is None:
                    # A failed launch on one pad must not tear down the others.
                    self.retry[selector] = poll.now + RETRY_DELAY
                else:
                    self.players[selector] = Session(game, mode, source, process)
                    self.retry.pop(selector, None)
                    if mode != "audio":
                        udp_taken = True
                break
