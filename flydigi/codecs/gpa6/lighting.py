# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Editable LGHT parameters shared by native lighting clients."""
from __future__ import annotations

from typing import Any

from . import blocks

MODES = ("off", "solid", "breathing", "gradient", "streaming", "default")
RGB = tuple[int, int, int]


def _channels(colour: dict[str, int]) -> RGB:
    return colour["r"], colour["g"], colour["b"]


class LightingConfig:
    """Keep the original bytes until an edit, including an absent sync flag.

    The wire format stores just the active mode's parameters. A draft can
    remember a palette and speed while a different mode is selected.
    """

    def __init__(self, data: bytes) -> None:
        self.blob = bytes(data)
        decoded = blocks.lighting_config(data)
        base = decoded["base"]
        options = base["config"] or {}
        self.mode: int = base["mode"]
        self.brightness: int = options.get("brightness", 50)
        self.speed: int = options.get("speed", 50)
        self.grip_sync: bool = decoded["vibration"]
        self.colours = [_channels(item) for item in options.get("colors", ())]
        if "colors" not in options:
            solid = options.get("color")
            self.colours = [_channels(solid) if solid else (255, 255, 255)]

    def base(self) -> dict[str, Any]:
        options: dict[str, Any] | None = None
        if self.mode != 0:
            options = {"brightness": self.brightness}
            if self.mode == 1:
                if not self.colours:
                    raise ValueError("solid lighting requires one color")
                options["color"] = dict(zip("rgb", self.colours[0]))
            else:
                options["speed"] = self.speed
                if self.mode in (2, 3):
                    options["colors"] = [dict(zip("rgb", rgb)) for rgb in self.colours]
        return {"mode": self.mode, "config": options}

    def encode(self) -> bytes:
        self.blob = blocks.encode_lighting({"base": self.base(), "vibration": self.grip_sync})
        return self.blob
