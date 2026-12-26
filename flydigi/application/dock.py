# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CD2 reads, switch confirmation and one-shot lighting transfers."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Protocol

from ..codecs import cd2 as lighting
from ..domain import cd2
from ..domain.dock import DockLights


@dataclass(frozen=True)
class Observation:
    uid: str
    device_type: int
    chip_type: int
    firmware: str | None
    nickname: str | None
    switches: tuple[tuple[str, bool], ...]
    lights: DockLights
    docked: bool | None
    battery: int | None
    usb_product: int | None = None


@dataclass(frozen=True)
class SwitchResult:
    change: cd2.SwitchChange
    value: bool

    @property
    def confirmed(self) -> bool:
        return self.value == self.change.value


@dataclass(frozen=True)
class UploadResult:
    frames: int
    packets: int
    observed: DockLights
    header_confirmed: bool


class DockPort(Protocol):
    """The driver owns a verified claim through each operation's last read."""

    def inspect(self) -> Observation: ...

    def switch(self, change: cd2.SwitchChange) -> bool: ...

    def transfer(self, data: bytes, progress: Callable[[float], None] | None) -> tuple[int, DockLights]: ...


def set_switch(port: DockPort, change: cd2.SwitchChange) -> SwitchResult:
    return SwitchResult(change, port.switch(change))


def upload(port: DockPort, request: DockLights, *,
           prepared: Callable[[int], None] | None = None,
           progress: Callable[[float], None] | None = None) -> UploadResult:
    """Render completely before the first packet. The dock cannot return frame bytes."""
    data = lighting.prepare(request)
    frames = data[0]
    if prepared is not None:
        prepared(frames)
    packets, observed = port.transfer(data, progress)
    return UploadResult(frames, packets, observed, observed == replace(request, frames=b""))
