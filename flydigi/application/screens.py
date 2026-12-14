# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Prepare panel images before selecting a controller or entering upgrade mode."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable, ContextManager, Iterable, Protocol

from ..codecs import panel
from ..domain.devices import Driver, RecoveryPort, valid_uid

APEX6_MAX_FRAMES = 150
LEGACY_MAX_FRAMES = 255
Progress = Callable[[int, int], None]


class OtaError(Exception):
    """Invalid picture, unsafe handover or failed screen transfer."""


@dataclass(frozen=True, init=False)
class Picture:
    driver: Driver
    frames: tuple[bytes, ...]
    interval_ms: float
    restore_default: bool

    def __init__(self, driver: Driver, frames: Iterable[bytes], interval_ms: float = 100,
                 restore_default: bool = False) -> None:
        if driver not in (Driver.LEGACY, Driver.APEX6):
            raise OtaError("Unsupported panel driver")
        if (isinstance(interval_ms, bool) or not isinstance(interval_ms, (int, float))
                or not math.isfinite(interval_ms) or interval_ms <= 0):
            raise OtaError("frame interval must be finite and positive")
        if driver is Driver.APEX6 and not 1 <= interval_ms <= 2500:
            raise OtaError("Apex 6 frame interval must be 1..2500 ms")
        maximum = APEX6_MAX_FRAMES if driver is Driver.APEX6 else LEGACY_MAX_FRAMES
        if isinstance(frames, (bytes, bytearray, memoryview)):
            raise OtaError("provide a sequence of encoded screen frames")
        frozen: list[bytes] = []
        for image in frames:
            if len(frozen) >= maximum:
                raise OtaError(f"screen upload supports at most {maximum} frames")
            if not isinstance(image, (bytes, bytearray, memoryview)):
                raise OtaError("screen frames must be encoded bytes")
            data = bytes(image)
            if len(data) != panel.FRAME_LEN or data[:4] != panel.frame_header():
                raise OtaError("screen frames must be 160x80 RGB565 LVGL images")
            frozen.append(data)
        if not frozen:
            raise OtaError("nothing to upload")
        object.__setattr__(self, "driver", driver)
        object.__setattr__(self, "frames", tuple(frozen))
        object.__setattr__(self, "interval_ms", interval_ms)
        object.__setattr__(self, "restore_default", restore_default)


class ScreenPort(Protocol):
    def switch(self, uid: str, driver: Driver) -> ContextManager[str]: ...
    def wait(self, usb_root: str, driver: Driver) -> str: ...
    def send(self, picture: Picture, path: str, usb_root: str | None,
             progress: Progress | None) -> int: ...


def upload_screen(picture: Picture, target: str | RecoveryPort, transport: ScreenPort,
                  progress: Progress | None = None) -> int:
    """One explicit recovery or one claimed handover. Never retry a whole image."""
    if isinstance(target, RecoveryPort):
        if not target.path.strip():
            raise ValueError("Provide the screen bootloader port")
        return transport.send(picture, target.path, None, progress)
    if not valid_uid(target, picture.driver):
        raise ValueError("A screen upload needs the original controller's full identity")
    with transport.switch(target, picture.driver) as root:
        path = transport.wait(root, picture.driver)
        return transport.send(picture, path, root, progress)
