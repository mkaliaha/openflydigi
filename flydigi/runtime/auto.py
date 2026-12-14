# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One Apex 5 game owner. All discovery and external effects are supplied by ports."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, NamedTuple, Protocol, Sequence

from .processes import Game


@dataclass(frozen=True)
class Node:
    path: str
    incarnation: tuple[int, ...] = ()


class Target(NamedTuple):
    path: str
    selector: str


@dataclass(frozen=True)
class Choice:
    key: str
    game: Game
    route: str
    enabled: bool
    mapped_pid: int | None

    @property
    def title(self) -> str:
        return self.game.get("enGameName") or "?"


@dataclass(frozen=True)
class Poll:
    now: float
    games: tuple[Choice, ...]  # highest confidence first, one per game ID
    primary: str | None
    nodes: tuple[Node, ...]


class Helper(Protocol):
    last_run_seconds: float

    def start(self, game: Game, argv: Sequence[str]) -> bool: ...
    def stop(self) -> None: ...
    def died(self) -> bool: ...


@dataclass
class Session:
    """The actual route stays pinned across preference and catalog reloads."""

    selected: Choice
    helper: Helper | None = None
    attempted: set[Target] = field(default_factory=set)
    # None caches an incompatible node. Only complete binds get a selector.
    bound: dict[Node, str | None] = field(default_factory=dict)
    last_assert: float = 0.0


@dataclass(frozen=True)
class Cleanup:
    acknowledged: frozenset[str]
    unresolved: frozenset[str]


class Outputs(Protocol):
    def command(self, game: Game, route: str) -> Sequence[str] | None: ...
    def resolve(self, selector: str | None) -> Target | None: ...
    def refresh(self, session: Session, nodes: tuple[Node, ...], reassert: bool) -> None: ...
    def clear(self, attempted: set[Target]) -> Cleanup: ...


DRIVER_RESTARTS = 3
DRIVER_SETTLED_SECONDS = 60.0


@dataclass
class Restarts:
    """Three short-lived retries per game. A settled run earns a fresh budget."""

    spent: dict[str, int] = field(default_factory=dict)

    def failed(self, key: str, ran_for: float) -> int:
        previous = 0 if ran_for >= DRIVER_SETTLED_SECONDS else self.spent.get(key, 0)
        self.spent[key] = previous + 1
        return previous + 1

    def refused(self, key: str) -> bool:
        return self.spent.get(key, 0) > DRIVER_RESTARTS


class Engine:
    """Settle a previous owner before considering the next eligible route."""

    def __init__(self, outputs: Outputs, helper: Helper, *, reassert: float,
                 stopping: Callable[[], bool], log: Callable[[str], None]) -> None:
        self.outputs = outputs
        self.helper = helper
        self.reassert = reassert
        self.stopping = stopping
        self.log = log
        self.active: Session | None = None
        self.last_cleanup: Cleanup | None = None
        self.waiting_nodes: dict[Node, str | None] = {}
        self.notices: set[tuple[str, str]] = set()
        self.restarts = Restarts()

    def reload(self, *, preferences: bool) -> None:
        self.notices.clear()
        if preferences:
            self.restarts.spent.clear()

    def _notice(self, choice: Choice, message: str) -> None:
        if (choice.key, message) not in self.notices:
            self.notices.add((choice.key, message))
            self.log(f"{choice.title}: {message}")

    def _failure(self, choice: Choice, ran_for: float) -> None:
        spent = self.restarts.failed(choice.key, ran_for)
        if self.restarts.refused(choice.key):
            self.log(f"{choice.title}: driver has failed {spent} times without settling — "
                     "not starting it again this session. Run it by hand to see why")
        else:
            self.log(f"{choice.title}: restarting its driver ({spent} of {DRIVER_RESTARTS})")

    def close(self) -> None:
        active = self.active
        if active is None:
            return
        if active.helper is not None:
            active.helper.stop()
        # Clear once even if the first bind lost its reply. A missing pad or
        # an incomplete ACK remains explicit evidence, never a delayed replay.
        self.active = None
        if active.attempted:
            self.last_cleanup = self.outputs.clear(active.attempted)

    def tick(self, poll: Poll) -> None:
        running = {choice.key: choice for choice in poll.games}
        for key in self.restarts.spent.keys() - running.keys():
            del self.restarts.spent[key]
        active = self.active
        if active is not None:
            selected = active.selected
            desired = running.get(selected.key)
            if desired is None:
                reason = "exited"
            elif not desired.enabled:
                reason = "disabled in Auto"
            elif desired.route != selected.route:
                reason = "changed route"
            else:
                reason = ""
            if reason:
                self.log(f"{selected.title} {reason}")
                self.close()
            elif self.stopping():
                return
            elif active.helper is not None:
                if active.helper.died():
                    self._failure(selected, active.helper.last_run_seconds)
                    self.close()
                return
            else:
                due = bool(self.reassert and poll.now - active.last_assert >= self.reassert)
                self.outputs.refresh(active, poll.nodes, due)
                if due:
                    active.last_assert = poll.now
                return

        if poll.games and not self.stopping():
            self._start(poll.games[0], poll)

    def _start(self, choice: Choice, poll: Poll) -> None:
        if not choice.enabled:
            self._notice(choice, "auto mode off, leaving it alone")
            return
        if self.restarts.refused(choice.key):
            return
        if choice.route == "vibration":
            # Make the cleanup owner visible *before* handing off any effects.
            session = Session(choice, bound=self.waiting_nodes, last_assert=poll.now)
            self.active = session
            self.outputs.refresh(session, poll.nodes, False)
            if session.attempted:
                self.waiting_nodes = {}
            else:
                # A desk without a compatible pad must not monopolize Auto.
                self.active = None
            return
        argv = self.outputs.command(choice.game, choice.route)
        if argv is None:
            self._notice(choice, f"nothing to start for the '{choice.route}' route — "
                         "start it before the game (see tools/flydigi-run)")
            return
        if choice.route == "monitor" and choice.mapped_pid is None:
            self._notice(choice, "launching — waiting for the game itself before starting the driver")
            return
        target = self.outputs.resolve(poll.primary)
        if target is None or self.stopping():
            return
        # A nickname, default choice or node path can move between here and
        # the child opening the controller. Only the full identity crosses.
        self.active = Session(choice, self.helper, attempted={target})
        if not self.helper.start(choice.game, [*argv, "--device", target.selector]):
            self.active = None  # Popen failed. No child owned the output.
            self._failure(choice, 0.0)
