# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CD2 editor transitions. A new session represents each selection generation."""
from __future__ import annotations

from dataclasses import dataclass, field

Colour = tuple[int, int, int]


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
class SwitchRequest(DockRequest):
    name: str
    previous: bool
    value: bool


@dataclass
class DockSession:
    selection: DockSelection
    draft: DockLights
    observed: DockLights | None = None
    read: DockRequest | None = None
    upload: DockRequest | None = None
    submitted: DockLights | None = None
    confirmed: dict[str, bool] = field(default_factory=dict)
    pending: dict[str, SwitchRequest] = field(default_factory=dict)
    _wanted: dict[str, bool] = field(default_factory=dict)
    _changed_since_read: set[str] = field(default_factory=set)

    @property
    def selector(self) -> str:
        return self.selection.selector

    def refresh(self) -> DockRequest:
        self.read = DockRequest(self.selection)
        self._changed_since_read.clear()
        return self.read

    def current(self, request: DockRequest) -> bool:
        return request is self.read or request is self.upload or request in self.pending.values()

    def switches_read(self, values: dict[str, bool]) -> None:
        for name, value in values.items():
            if name not in self.pending and name not in self._changed_since_read:
                self.confirmed[name] = value

    def switch(self, name: str) -> bool:
        return self._wanted.get(name, self.confirmed.get(name, False))

    def toggle(self, name: str, value: bool) -> SwitchRequest | None:
        self._wanted[name] = value
        if name in self.pending:
            return None
        self._changed_since_read.add(name)
        request = SwitchRequest(self.selection, name, self.confirmed.get(name, False), value)
        self.pending[name] = request
        return request

    def complete_switch(self, request: SwitchRequest, ok: bool) -> SwitchRequest | None:
        name = request.name
        if self.pending.get(name) is not request:
            return None
        del self.pending[name]
        self._changed_since_read.add(name)
        confirmed = request.value if ok else request.previous
        self.confirmed[name] = confirmed
        wanted = self._wanted.pop(name)
        if wanted != request.value and wanted != confirmed:
            return self.toggle(name, wanted)
        return None

    @property
    def dirty(self) -> bool:
        return self.observed is not None and self.draft != self.observed

    def start_upload(self) -> DockRequest:
        if self.upload is not None:
            raise ValueError("A dock upload is already in progress.")
        self.upload = DockRequest(self.selection)
        self.submitted = self.draft
        return self.upload

    def finish_upload(self, request: DockRequest, ok: bool) -> bool:
        if request is not self.upload:
            return False
        self.upload = None
        if not ok:
            self.submitted = None
        return True

    def lighting_read(self, fresh: DockLights) -> None:
        # The acknowledgement lacks a header. Wait for a later read, even
        # when the user has since reverted the controls to the old baseline.
        if self.upload is not None:
            return
        keep = self.dirty if self.submitted is None else self.draft != self.submitted
        self.observed = fresh
        self.submitted = None
        if not keep:
            self.draft = fresh
