# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bind GPA6 desktop capture and rumble to one controller and running profile."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
import time
from typing import Any, Callable

from .. import gpa6, identity, macros
from ..codecs.gpa6 import macros as gpa6_macros
from .gpa6_editor import ApexEditor


@dataclass(frozen=True)
class Target:
    uid: str
    slot: int

    def check_slot(self, current: int) -> None:
        if type(self.slot) is not int or current != self.slot:
            raise gpa6.ReloadRequired("Active profile changed. Reload before continuing.")

    def verify(self, protocol: gpa6.Protocol) -> None:
        self.check_slot(protocol.slot())
        if protocol.uid() != self.uid:
            raise identity.WrongDevice("Selected controller UUID changed. Reload before continuing.")


def capture(ctrl: Any, protocol: gpa6.Protocol, target: Target, *, stop: Event,
            seconds: float, ready: Callable[[], None] | None = None) -> list[dict[str, Any]] | None:
    """Record under the caller's claim. Reject stale input even on manual Stop."""
    return macros.record_checked(ctrl, seconds, verify=lambda: target.verify(protocol),
                                 stopped=stop.is_set, ready=ready, step_limit=gpa6_macros.LIMITS.steps)


def record_apex(ctrl: Any, target: Target, *, stop: Event, seconds: float,
                ready: Callable[[], None]) -> list[dict[str, Any]] | None:
    if stop.is_set():
        return None
    with ctrl.claim(timeout=0):
        protocol = ApexEditor(ctrl, target.uid)
        return capture(ctrl, protocol, target, stop=stop, seconds=seconds, ready=ready)


def refresh_rumble(tick: Callable[[], bool], stop: Event, seconds: float) -> None:
    """Refresh a finite effect from the worker that owns the HID claim."""
    deadline = time.monotonic() + seconds
    while not stop.is_set() and time.monotonic() < deadline:
        start = time.monotonic()
        tick()
        stop.wait(max(0, .05 - (time.monotonic() - start)))
