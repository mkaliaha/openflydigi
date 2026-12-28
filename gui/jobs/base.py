# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One immutable submission, one owner, one ordered stream of reports."""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event
from typing import Callable, TYPE_CHECKING

from .reports import Report

if TYPE_CHECKING:
    from .executor import DeviceExecutor


class Task:
    needs_ready = True
    probe = False
    poll = False
    # Resource-owning jobs (recordings, uploads and library operations)
    # release their UI guard only after the actual operation has returned.
    drain_on_retirement = False

    def cancel(self) -> None:
        """Signal a cooperative stop, never interrupting a mutation."""

    def reject(self, publish: Callable[[Report], None]) -> None:
        """Release only this operation's pending state if it could not run."""

    def run(self, io: DeviceExecutor) -> None:
        raise NotImplementedError


@dataclass(frozen=True, eq=False)
class Target:
    selector: str
    generation: int
    retired: Event = field(default_factory=Event)
    ready: Event = field(default_factory=Event)
    offline: Event = field(default_factory=Event)


@dataclass(frozen=True, eq=False)
class Job:
    sequence: int
    task: Task
    target: Target | None
    superseded: Event = field(default_factory=Event)

    def eligible(self) -> bool:
        owner = self.target
        if self.superseded.is_set():
            return False
        if owner is None:
            return True
        if owner.retired.is_set():
            return False
        return not self.task.needs_ready or (owner.ready.is_set() and not owner.offline.is_set())


@dataclass(frozen=True)
class Progress:
    job: Job
    report: Report


@dataclass(frozen=True)
class Completion:
    job: Job
    reports: tuple[Report, ...]
