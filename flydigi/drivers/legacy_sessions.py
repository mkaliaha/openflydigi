# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Existing legacy handles and guarded RAM operations for the CLI and Qt."""
from __future__ import annotations

from contextlib import contextmanager
from threading import Event
from typing import Any, Callable, Iterator

from .. import effects, identity, macros, motion
from ..application.legacy_profiles import Claim
from ..domain.devices import Driver, Operation, ResolvedTarget
from .access import verify_handle
from .legacy_family import claimed_pad


def third_party_available(code: str | None, firmware: str | None) -> bool:
    minimum = motion.THIRD_PARTY_MIN_FIRMWARE.get(code or "")
    return minimum is not None and motion.version_at_least(firmware, minimum)


def read_versions(ctrl: Any, code: str | None) -> dict[str, Any] | None:
    versions = motion.read_versions(ctrl)
    if not versions:
        return None
    info = dict(versions, code=code)
    if "third_party_available" not in info:
        info["third_party_available"] = third_party_available(code, info.get("main"))
    return info


class LegacyProfiles:
    """A caller-owned handle bound to the identity selected before queuing."""

    def __init__(self, ctrl: Any, uid: str, *, dispatched: Event | None = None,
                 check_cancelled: Callable[[], None] | None = None) -> None:
        self.check_cancelled = check_cancelled
        self.ctrl = ctrl
        self.uid = uid
        self.dispatched = dispatched

    def _verify(self, operation: Operation) -> ResolvedTarget:
        return verify_handle(self.ctrl, expected_uid=self.uid, driver=Driver.LEGACY,
                             operation=operation)

    def _check_cancelled(self) -> None:
        if self.check_cancelled is not None:
            self.check_cancelled()

    def change_takeover(self, enabled: bool) -> dict[str, Any] | None:
        """Only change the permission. Read back the flags and current holder together."""
        with self.ctrl.claim():
            peer = self._verify(Operation.SETTING).observation
            if not third_party_available(peer.code, peer.firmware):
                raise identity.WrongDevice("This firmware does not support third-party control.")
            self._check_cancelled()
            motion.set_raw_data(self.ctrl, third_party=1 if enabled else 0)
            return motion.read_transport(self.ctrl)

    def apply_binding(self, game: dict[str, Any]) -> list[tuple[str, bool | None]]:
        """Keep both trigger writes under one claim and verify before each side."""
        def guard() -> None:
            self._verify(Operation.LIVE)
            self._check_cancelled()

        with self.ctrl.claim():
            return effects.apply_game(self.ctrl, game, guard=guard)

    def record(self, raw: int, seconds: float, *, stopped: Callable[[], bool] = lambda: False,
               ready: Callable[[], None] | None = None) -> list[dict[str, Any]] | None:
        """Observe the reviewed bank without selecting it or replaying effects."""
        with self.claim(Operation.EDIT) as pad:
            return macros.record_checked(self.ctrl, seconds, verify=lambda: pad.require(raw),
                                         stopped=stopped, ready=ready)

    @contextmanager
    def claim(self, operation: Operation) -> Iterator[Claim]:
        with self.ctrl.claim():
            target = self._verify(operation)
            self._check_cancelled()
            yield claimed_pad(self.ctrl, target, self.dispatched, self.check_cancelled)
