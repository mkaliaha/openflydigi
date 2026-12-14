# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Frozen submissions shared by desktop editors and the device queue."""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event

from flydigi.application.gpa6_profiles import EditorWrite
from flydigi.application.restore import Preview
from flydigi.application.settings import SettingChange
from flydigi.domain.devices import Driver, SettingsRoute
from flydigi.domain.native import Snapshot

from flydigi.runtime.gpa6_jobs import NativeRequest, Poll, Read, Setting, Switch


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
    baseline: Snapshot | None = None


@dataclass(frozen=True)
class SettingsReply:
    request: SettingsRequest
    observed: dict | None = None
    confirmed: bool = False
    error: str = ""
    disconnected: bool = False
    recovery_path: str = ""
    global_data: bytes | None = None
    review_stale: bool = False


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


@dataclass(frozen=True, eq=False, init=False)
class NativeJob:
    """One immutable editor request and its queue-owned lifetime signals."""
    request: NativeRequest
    settings_request: SettingsRequest | None
    path: str
    preserve_edits: bool
    background: bool
    stop: Event
    cancelled: Event
    dispatched: Event
    done: Event

    def __init__(self, request: NativeRequest, *, path: str = "", preserve_edits: bool = False,
                 background: bool = False, settings_request: SettingsRequest | None = None) -> None:
        op = request.operation
        if not isinstance(op, (Poll, Read, EditorWrite, Switch, Setting)):
            raise ValueError("Expected a native profile operation")
        if background and not isinstance(op, (Poll, Read)):
            raise ValueError("A write cannot run as a background check")
        if isinstance(op, Setting) and op.save:
            raise ValueError("A desktop setting cannot save a profile")
        if settings_request is not None:
            target = settings_request.target
            if (request.driver.settings is not SettingsRoute.INDEPENDENT or target.driver is not request.driver
                    or target.uid != request.uid or not isinstance(op, Setting)
                    or settings_request.change is not op.change or settings_request.baseline is not op.baseline):
                raise ValueError("Expected the original independent settings request")
        elif isinstance(op, Setting) and request.driver.settings is SettingsRoute.INDEPENDENT:
            raise ValueError("Independent settings must retain the selected controller generation")
        object.__setattr__(self, "request", request)
        object.__setattr__(self, "settings_request", settings_request)
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "preserve_edits", preserve_edits)
        object.__setattr__(self, "background", background)
        object.__setattr__(self, "cancelled", settings_request.target.retired if settings_request else Event())
        for name in ("stop", "dispatched", "done"):
            object.__setattr__(self, name, Event())

    @property
    def operation(self) -> Poll | Read | EditorWrite | Switch | Setting:
        op = self.request.operation
        assert isinstance(op, (Poll, Read, EditorWrite, Switch, Setting))
        return op

    @property
    def uid(self) -> str:
        return self.request.uid

    @property
    def driver(self) -> Driver:
        return self.request.driver

    @property
    def mutates(self) -> bool:
        return isinstance(self.operation, (EditorWrite, Switch, Setting))

    @property
    def action(self) -> str:
        op = self.operation
        if isinstance(op, Poll):
            return "poll"
        if isinstance(op, Read):
            return "verify" if self.background else "read"
        if isinstance(op, Switch):
            return "switch"
        if isinstance(op, Setting):
            return "setting"
        return "lighting" if op.lighting else "profile"

    @property
    def baseline(self) -> Snapshot | None:
        op = self.operation
        return op.baseline if isinstance(op, (Switch, EditorWrite, Setting)) else None

    @property
    def candidate(self) -> Snapshot | None:
        op = self.operation
        return op.candidate if isinstance(op, EditorWrite) else None

    @property
    def save(self) -> bool:
        op = self.operation
        return isinstance(op, EditorWrite) and op.save

    @property
    def setting(self) -> SettingChange | None:
        op = self.operation
        return op.change if isinstance(op, Setting) else None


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
