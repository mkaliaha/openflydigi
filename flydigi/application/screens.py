# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Prepare panel images before selecting a controller or entering upgrade mode."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Any, Callable, ContextManager, Iterable, Mapping, Protocol

from ..codecs import panel
from ..domain.devices import Driver, RecoveryPort, valid_uid
from ..domain.models import code_for

APEX6_MAX_FRAMES = 150
LEGACY_MAX_FRAMES = 255
TICK_MS = 10
MAX_INTERVAL_MS = 2500
APEX6_STOCK_MS = 40  # Also the editor preview approximation for Apex 5.
Progress = Callable[[int, int], None]


class OtaError(Exception):
    """Invalid picture, unsafe handover or failed screen transfer."""


class ResetUncertain(OtaError):
    """The screen may already be synchronizing even though the reset ACK was lost."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"Screen reset completion is uncertain ({reason}). "
                         "Keep the controller connected and allow time for synchronization "
                         "and restart before checking the display.")


def frame_rate(interval_ms: float) -> int:
    """Round half up to 10 ms ticks. Only an Apex 5 stock restore can request zero."""
    if interval_ms == 0:
        return 0
    return max(1, min(255, int((interval_ms + TICK_MS // 2) // TICK_MS)))


def editor_interval(value: int) -> int:
    """Expose only positive intervals representable on both panels."""
    return TICK_MS * frame_rate(max(TICK_MS, min(MAX_INTERVAL_MS, value)))


class AfterUpload(Enum):
    REFRESH_SETTINGS = "refresh-settings"
    RECONNECT = "reconnect"


@dataclass(frozen=True)
class PanelFormat:
    """Accepted frame count, interval controls and panel-specific operations."""
    driver: Driver
    max_frames: int
    after_upload: AfterUpload
    stock_interval_ms: int
    idle_settings: bool
    requires_report: bool
    strict_limits: bool

    @property
    def overflow_error(self) -> str:
        return f"Apex 6 supports up to {self.max_frames} frames." if self.strict_limits else ""


# Apex 5 clamps positive delays. Apex 6 rejects out-of-range delays before handover.
LEGACY_PANEL = PanelFormat(Driver.LEGACY, LEGACY_MAX_FRAMES,
                           after_upload=AfterUpload.REFRESH_SETTINGS,
                           stock_interval_ms=0, idle_settings=True,
                           requires_report=False, strict_limits=False)
APEX6_PANEL = PanelFormat(Driver.APEX6, APEX6_MAX_FRAMES,
                          after_upload=AfterUpload.RECONNECT,
                          stock_interval_ms=APEX6_STOCK_MS, idle_settings=False,
                          requires_report=True, strict_limits=True)
_PANELS = {"k5": LEGACY_PANEL, "k6": APEX6_PANEL}
_FORMATS = {spec.driver: spec for spec in _PANELS.values()}


def panel_for(code: str) -> PanelFormat:
    """Choose the format before opening the controller. Handover still verifies the live device."""
    if code not in _PANELS:
        raise OtaError("Unsupported controller screen")
    return _PANELS[code]


def panel_status(info: Mapping[str, Any]) -> tuple[str, PanelFormat, bool, int | None]:
    """Choose panel behavior by family and keep the raw edition for matching stock files."""
    device_type = info.get("device_type")
    code = code_for(device_type, info.get("usb_product")) if type(device_type) is int else None
    panel_format = _PANELS.get(code or "")
    return (info.get("connect_type", ""), panel_format or LEGACY_PANEL, bool(info.get("screen")),
            device_type if panel_format else None)


@dataclass(frozen=True, init=False)
class Picture:
    driver: Driver
    frames: tuple[bytes, ...]
    interval_ms: float
    restore_default: bool

    def __init__(self, driver: Driver, frames: Iterable[bytes], interval_ms: float = 100,
                 restore_default: bool = False) -> None:
        if not isinstance(driver, Driver) or driver not in _FORMATS:
            raise OtaError("Unsupported panel driver")
        spec = _FORMATS[driver]
        if (isinstance(interval_ms, bool) or not isinstance(interval_ms, (int, float))
                or not math.isfinite(interval_ms) or interval_ms < 0):
            raise OtaError("frame interval must be finite and nonnegative")
        # Space Station passes a raw zero to the updater for Apex 5 stock images.
        if interval_ms == 0 and not (spec.stock_interval_ms == 0 and restore_default is True):
            raise OtaError("frame interval 0 requires an Apex 5 stock restore")
        # Keep the existing CLI input range. The editor always supplies whole ticks.
        if spec.strict_limits and not 1 <= interval_ms <= MAX_INTERVAL_MS:
            raise OtaError(f"Apex 6 frame interval must be 1..{MAX_INTERVAL_MS} ms")
        maximum = spec.max_frames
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
