# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One claimed restore path for desktop and CLI, with injected file operations."""
from __future__ import annotations

from threading import Event
from typing import Callable, TypeVar

from ..application.restore import Preview
from ..codecs.gpa6.profiles import ProfileConfig
from ..domain.gpa6_profile import Package, RestoreScope, Snapshot
from ..domain.vader5 import Config
from . import apex_profiles, vader5
from .access import Handle

ConfigT = TypeVar("ConfigT", ProfileConfig, Config)


def _guard(review: Preview, load: Callable[[str], Package],
           publish: Callable[[ConfigT], object]) -> Callable[[ConfigT], None]:
    """The writer invokes this under its claim before its first mutation."""
    def reopen() -> Package:
        return load(review.package.path)

    def authorize(live: ConfigT) -> None:
        review.verify(reopen(), live.freeze())
        publish(live)
        # Disk publication may block. Do not silently use a replaced package.
        if reopen() != review.package:
            raise ValueError("Profile package changed during recovery. Review it again before restoring.")

    # A true no-op sends nothing and the writer skips recovery. Still reject
    # a changed source instead of claiming the requested restore succeeded.
    if not review.plan.steps and not review.plan.save:
        review.verify(reopen(), review.plan.before)
    return authorize


def apex(ctrl: Handle, review: Preview, *, load: Callable[[str], Package],
         publish_recovery: Callable[[ProfileConfig], object],
         check_cancelled: Callable[[], None] | None = None, dispatched: Event | None = None) -> Snapshot:
    if review.package.scope not in (RestoreScope.APEX_PROFILE, RestoreScope.APEX_FULL):
        raise ValueError("Expected an Apex profile or full backup restore")
    target = review.plan.before
    verified = apex_profiles.write_config(
        ctrl, ProfileConfig.thaw(review.package.contents), restore=True,
        full=review.package.scope.full, save=review.plan.save,
        expected_uid=target.uid, expected_slot=target.slot, expected_config=ProfileConfig.thaw(target),
        publish_recovery=_guard(review, load, publish_recovery), check_cancelled=check_cancelled,
        dispatched=dispatched)
    return verified.freeze()


def vader(ctrl: Handle, review: Preview, *, load: Callable[[str], Package],
          publish_recovery: Callable[[Config], object],
          cancelled: Event | None = None, dispatched: Event | None = None,
          check_cancelled: Callable[[], None] | None = None) -> Snapshot:
    if review.package.scope not in (RestoreScope.VADER_PROFILE, RestoreScope.VADER_FULL):
        raise ValueError("Expected a Vader profile or full backup restore")
    target = review.plan.before
    if target.slot is None:
        raise ValueError("A Vader restore requires an active profile")
    verified = vader5.write_config(
        ctrl, Config.thaw(review.plan.wanted), save=review.plan.save, expected_uid=target.uid,
        expected_slot=target.slot, expected_config=Config.thaw(target),
        publish_recovery=_guard(review, load, publish_recovery), cancelled=cancelled, dispatched=dispatched,
        check_cancelled=check_cancelled)
    return verified.freeze()
