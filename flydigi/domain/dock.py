# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CD2 editor transitions. A new session represents each selection generation."""
from __future__ import annotations

from dataclasses import dataclass, field

from .devices import Driver, valid_uid
from .models import is_cd2

Colour = tuple[int, int, int]


@dataclass(frozen=True)
class DockTarget:
    uid: str
    device_type: int
    usb_product: int | None = None

    def __post_init__(self) -> None:
        if not valid_uid(self.uid, Driver.DOCK) or not is_cd2(self.device_type, self.usb_product):
            raise ValueError("Select an identified CD2 dock.")


@dataclass(frozen=True)
class DockLights:
    mode: int
    brightness: int
    period: int
    direction: int
    colours: tuple[Colour, ...]
    frames: bytes = b""


@dataclass(frozen=True, eq=False)
class DockSelection:
    """A later return to this UID has a distinct owner."""

    selector: str


@dataclass(frozen=True, eq=False)
class DockRequest:
    """One action authorized by exactly one selection."""

    selection: DockSelection

    @property
    def selector(self) -> str:
        return self.selection.selector


@dataclass(frozen=True, eq=False)
class DockUpload(DockRequest):
    target: DockTarget | None


@dataclass(frozen=True, eq=False)
class DockRefresh(DockRequest):
    recovering: bool


@dataclass(frozen=True, eq=False)
class SwitchRequest(DockRequest):
    name: str
    previous: bool
    value: bool
    target: DockTarget | None = None


@dataclass
class DockSession:
    selection: DockSelection
    draft: DockLights
    observed: DockLights | None = None
    target: DockTarget | None = None
    read: DockRefresh | None = None
    upload: DockUpload | None = None
    submitted: DockLights | None = None
    confirmed: dict[str, bool] = field(default_factory=dict)
    pending: dict[str, SwitchRequest] = field(default_factory=dict)
    _wanted: dict[str, bool] = field(default_factory=dict)
    _uncertain: set[str] = field(default_factory=set)

    @property
    def selector(self) -> str:
        return self.selection.selector

    def refresh(self, *, recovering: bool = False) -> DockRefresh:
        self.read = DockRefresh(self.selection, recovering)
        return self.read

    def current(self, request: DockRequest) -> bool:
        return request is self.read or request is self.upload or request in self.pending.values()

    def switches_read(self, values: dict[str, bool]) -> None:
        for name, value in values.items():
            if name not in self.pending:
                self.confirmed[name] = value
                self._uncertain.discard(name)

    def switch(self, name: str) -> bool:
        return self._wanted.get(name, self.confirmed.get(name, False))

    def toggle(self, name: str, value: bool) -> SwitchRequest | None:
        if name not in self.pending and name not in self._uncertain and self.confirmed.get(name) == value:
            return None
        self._wanted[name] = value
        if name in self.pending:
            return None
        request = SwitchRequest(self.selection, name, self.confirmed.get(name, False), value, self.target)
        self.pending[name] = request
        return request

    def complete_switch(self, request: SwitchRequest, ok: bool) -> SwitchRequest | None:
        name = request.name
        if self.pending.get(name) is not request:
            return None
        del self.pending[name]
        # On lost acknowledgement the old level is provisional. Do not retry
        # the write or suppress an explicit user choice before a fresh read.
        if ok:
            self._uncertain.discard(name)
        else:
            self._uncertain.add(name)
        confirmed = request.value if ok else request.previous
        self.confirmed[name] = confirmed
        wanted = self._wanted.pop(name)
        if ok and wanted != confirmed:
            return self.toggle(name, wanted)
        return None

    @property
    def dirty(self) -> bool:
        return self.observed is not None and self.draft != self.observed

    def start_upload(self) -> DockUpload:
        if self.upload is not None:
            raise ValueError("A dock upload is already in progress.")
        self.upload = DockUpload(self.selection, self.target)
        self.submitted = self.draft
        return self.upload

    def finish_upload(self, request: DockRequest, ok: bool, observed: DockLights | None) -> bool:
        if request is not self.upload:
            return False
        if observed is not None:
            # Even reverting to the old baseline during upload is a newer edit.
            if ok and self.draft == self.submitted:
                self.draft = observed
            self.observed = observed
        self.upload = None
        self.submitted = None
        return True

    def lighting_read(self, fresh: DockLights, *, keep_draft: bool = False) -> None:
        # The worker delivers accepted jobs in order. A refresh arriving
        # during an upload predates it. A refresh arriving after it is newer.
        if self.upload is not None:
            return
        if not keep_draft and not self.dirty:
            self.draft = fresh
        self.observed = fresh
