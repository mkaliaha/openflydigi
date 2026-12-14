# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Compatibility entry points for callers that supply a claimed controller handle."""
from __future__ import annotations

from threading import Event
from typing import Callable

from ..application.restore import Preview
from ..codecs.gpa6.profiles import ProfileConfig
from ..domain.gpa6_profile import Package, Snapshot
from ..domain.vader5 import Config
from . import apex_profiles, vader5
from .access import Handle


def apex(ctrl: Handle, review: Preview, *, load: Callable[[str], Package],
         publish_recovery: Callable[[ProfileConfig], object],
         check_cancelled: Callable[[], None] | None = None, dispatched: Event | None = None) -> Snapshot:
    pad = apex_profiles.Apex6(ctrl, review.plan.before.uid)
    return pad.restore(review, load=load, publish_recovery=publish_recovery,
                       check_cancelled=check_cancelled, dispatched=dispatched)


def vader(ctrl: Handle, review: Preview, *, load: Callable[[str], Package],
          publish_recovery: Callable[[Config], object],
          cancelled: Event | None = None, dispatched: Event | None = None,
          check_cancelled: Callable[[], None] | None = None) -> Snapshot:
    pad = vader5.Gpa6Vader5(ctrl, review.plan.before.uid)
    return pad.restore(review, load=load, publish_recovery=publish_recovery, cancelled=cancelled,
                       check_cancelled=check_cancelled, dispatched=dispatched)
