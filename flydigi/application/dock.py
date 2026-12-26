# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CD2 reads, switch confirmation and one-shot lighting transfers."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Protocol

from ..codecs import cd2 as lighting
from ..codecs.cd2_stock import Animation
from ..domain import cd2
from ..domain.dock import DockLights, DockTarget


@dataclass(frozen=True)
class StockUpload:
    """The reviewed source and destination travel together through Apply."""

    source: Animation
    target: DockTarget
    period: int
    restore_default: bool

    def __post_init__(self) -> None:
        if type(self.period) is not int or not 1 <= self.period <= 255:
            raise ValueError("Expected a non-zero dock interval byte.")
        if self.restore_default and (self.target.device_type != self.source.device_type
                                     or self.period != self.source.lights.period):
            raise ValueError("Default requires the unchanged stock animation for this dock edition.")

    @property
    def lights(self) -> DockLights:
        original = self.source.lights
        if self.restore_default:
            return original
        return DockLights(cd2.MODE_CUSTOM, original.brightness, self.period,
                          cd2.DIR_NONE, (), original.frames)


def review_stock(source: Animation, target: DockTarget, *, period: int | None = None,
                 restore_default: bool | None = None) -> StockUpload:
    """Auto-select Default for a matching, unedited preview. Never downgrade a requested restore."""
    if period is None:
        period = source.lights.period
    if restore_default is None:
        restore_default = source.device_type == target.device_type and period == source.lights.period
    return StockUpload(source, target, period, restore_default)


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

    target: DockTarget | None

    def inspect(self) -> Observation: ...

    def switch(self, change: cd2.SwitchChange) -> bool: ...

    def transfer(self, data: bytes, progress: Callable[[float], None] | None) -> tuple[int, DockLights]: ...


def set_switch(port: DockPort, change: cd2.SwitchChange) -> SwitchResult:
    return SwitchResult(change, port.switch(change))


def upload(port: DockPort, request: DockLights | StockUpload, *,
           prepared: Callable[[int], None] | None = None,
           progress: Callable[[float], None] | None = None) -> UploadResult:
    """Render completely before the first packet. The dock cannot return frame bytes."""
    if isinstance(request, StockUpload):
        if request.target != port.target:
            raise ValueError("The reviewed dock changed. Select the animation again.")
        wanted = request.lights
        original = request.source.payload()
        data = original if request.restore_default else lighting.prepare(wanted)
    else:
        wanted = request
        data = lighting.prepare(wanted)
    frames = data[0]
    if prepared is not None:
        prepared(frames)
    packets, observed = port.transfer(data, progress)
    if packets != (len(data) + cd2.PACK_BYTES - 1) // cd2.PACK_BYTES:
        raise ValueError("Incomplete dock transfer. Upload the entire animation again.")
    return UploadResult(frames, packets, observed, observed == replace(wanted, frames=b""))
