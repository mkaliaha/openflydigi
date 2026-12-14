# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Frozen submissions shared by desktop editors and the device queue."""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event

from flydigi.application.restore import Preview
from flydigi.domain.gpa6_profile import Snapshot
from flydigi.runtime.gpa6_sessions import Gpa6Job
from flydigi.runtime.settings import SettingsRequest, SettingsTarget


@dataclass(frozen=True)
class SettingsReply:
    request: SettingsRequest
    observed: dict | None = None
    confirmed: bool = False
    error: str = ""
    disconnected: bool = False
    recovery_path: str = ""
    global_data: bytes | None = None
    snapshot: Snapshot | None = None
    reload_required: bool = False
    job: Gpa6Job | None = None


@dataclass(frozen=True)
class LegacyProfileWrite:
    """One submission, passed unchanged to the worker and back."""

    cfg_id: int
    blob: bytes
    previous: bytes
    save: bool
    uid: str
    active: int
    raw: int


@dataclass(frozen=True, eq=False)
class LegacySwitchCopy:
    cfg_id: int
    uid: str
    reviewed: bytes


@dataclass(frozen=True, eq=False)
class LegacyReset:
    cfg_id: int
    uid: str
    revision: int
    all_slots: bool


@dataclass(frozen=True)
class VaderRequest:
    """A queued operation owns its copies and can never follow a new selection."""
    action: str
    path: str
    uid: str
    baseline: Snapshot | None = None
    preview: Preview | None = None
    filename: str = ""
    layer: int = 0
    macro_id: int = -1
    stop: Event = field(default_factory=Event)
    cancelled: Event = field(default_factory=Event)
    dispatched: Event = field(default_factory=Event)
    done: Event = field(default_factory=Event)

    @property
    def mutates(self) -> bool:
        return self.preview is not None
