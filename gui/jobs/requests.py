# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Frozen submissions shared by desktop editors and the device queue."""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event

from flydigi.application.restore import Preview
from flydigi.application.settings import SettingChange
from flydigi.domain.devices import Driver
from flydigi.domain.native import Snapshot


@dataclass(frozen=True)
class LibraryRequest:
    action: str
    path: str = ""
    entry: str = ""
    name: str = ""
    selector: str = ""
    slot: int = -1
    preview: Preview | None = None


@dataclass(frozen=True, eq=False)
class SettingsTarget:
    """A connection generation. Even A → B → A retires the first target."""
    uid: str
    driver: Driver
    retired: Event = field(default_factory=Event)


@dataclass(frozen=True, eq=False)
class SettingsRequest:
    target: SettingsTarget
    sequence: int
    name: str = ""  # Page field, empty for an explicit refresh.
    change: SettingChange | None = None


@dataclass(frozen=True)
class SettingsReply:
    request: SettingsRequest
    observed: dict | None = None
    confirmed: bool = False
    error: str = ""
    disconnected: bool = False
    recovery_path: str = ""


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
    candidate: Snapshot | None = None
    preview: Preview | None = None
    setting: SettingChange | None = None
    filename: str = ""
    slot: int = -1
    save: bool = False
    preserve_edits: bool = False
    layer: int = 0
    macro_id: int = -1
    stop: Event = field(default_factory=Event)
    cancelled: Event = field(default_factory=Event)
    dispatched: Event = field(default_factory=Event)
    done: Event = field(default_factory=Event)

    @property
    def mutates(self) -> bool:
        return (self.action == "switch" or self.candidate is not None
                or self.preview is not None or self.setting is not None)


@dataclass(frozen=True, eq=False)
class ApexSwitch:
    """The outgoing profile reviewed when the user confirmed the switch."""
    baseline: Snapshot
    destination: int


@dataclass(frozen=True, eq=False)
class ProfileWrite:
    """One exact submission. Conversion belongs to the writer's plan."""
    baseline: Snapshot
    candidate: Snapshot
    save: bool
