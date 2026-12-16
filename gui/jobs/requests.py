# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Frozen submissions shared by desktop editors and the device queue."""
from __future__ import annotations

from dataclasses import dataclass

from flydigi.domain.devices import Driver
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
class BackupPreview:
    driver: Driver
    filename: str
    baseline: Snapshot
    mutates = False
