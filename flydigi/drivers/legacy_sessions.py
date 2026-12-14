# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Existing legacy handles and guarded RAM operations for the CLI and Qt."""
from __future__ import annotations

from contextlib import contextmanager
from threading import Event
from typing import Any, Callable, Iterator

from ..application.legacy_profiles import Claim
from ..domain.devices import Driver, Operation
from .access import verify_handle
from .legacy_family import claimed_pad


class LegacyProfiles:
    """A caller-owned handle bound to the identity selected before queuing."""

    def __init__(self, ctrl: Any, uid: str, *, dispatched: Event | None = None,
                 check_cancelled: Callable[[], None] | None = None) -> None:
        self.check_cancelled = check_cancelled
        self.ctrl = ctrl
        self.uid = uid
        self.dispatched = dispatched

    @contextmanager
    def claim(self, operation: Operation) -> Iterator[Claim]:
        with self.ctrl.claim():
            target = verify_handle(self.ctrl, expected_uid=self.uid, driver=Driver.LEGACY,
                                   operation=operation)
            if self.check_cancelled is not None:
                self.check_cancelled()
            yield claimed_pad(self.ctrl, target, self.dispatched, self.check_cancelled)
