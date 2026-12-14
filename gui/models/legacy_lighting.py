# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Legacy frame animation and palette edits, independent of Qt and session ownership."""
from __future__ import annotations

from flydigi import lighting


# Space Station's own effect ids and names, with how many colours each consumes.
EFFECTS = [
    ("Static", lighting.EFFECT_STATIC_SINGLE, 1),
    ("Static, multiple colours", lighting.EFFECT_STATIC_MULTI, lighting.MAX_COLOURS),
    ("Breathing", lighting.EFFECT_BREATHING, lighting.MAX_COLOURS),
    ("Flow", lighting.EFFECT_STREAMING, lighting.MAX_COLOURS),
    ("Rotation", lighting.EFFECT_ROTATION, lighting.MAX_COLOURS),
    ("Wave", lighting.EFFECT_WAVE, lighting.MAX_COLOURS),
    ("Flash", lighting.EFFECT_FLASH, lighting.MAX_COLOURS),
    ("Rainbow", lighting.EFFECT_RAINBOW, 0),
    ("Off", lighting.EFFECT_OFF, 0),
]

# The stored mode byte uses Space Station's numbering, not ours, so on load we
# cannot say which of our effects produced what is on the pad. Rather than
# claim one, the picker starts here: leave the frames alone until an effect is
# actually chosen.
KEEP_CURRENT = "(keep what is on the pad)"

EFFECT_NAMES = [KEEP_CURRENT] + [name for name, _id, _n in EFFECTS]

# A slower cycle is a larger stored number, which reads backwards on a control
# labelled "speed", so views show the inverse. The mapping lives here rather
# than in a view so both UIs invert it the same way.
CYCLE_MIN, CYCLE_MAX = 1, 30


def invert_cycle(value):
    """Map between stored cycle time and a speed control, in either direction."""
    return max(CYCLE_MIN, min(CYCLE_MAX, CYCLE_MAX + CYCLE_MIN - int(value)))


class LegacyLightingDraft:
    """Only an explicit effect choice lets a palette rewrite stored frames."""

    effect_names = EFFECT_NAMES
    brightness_max = lighting.BRIGHTNESS_MAX
    speed_min, speed_max = CYCLE_MIN, CYCLE_MAX
    invert = staticmethod(invert_cycle)
    has_speed = has_brightness = True

    def __init__(self, blob: bytes | None = None, slot: int = 0) -> None:
        self.verified = blob
        self.current = lighting.LedConfig(blob, slot) if blob is not None else None
        self.mode = 0
        # The first frame of a breathing animation is often black.
        self.colours = [self._first_lit()]

    def _first_lit(self) -> tuple[int, int, int]:
        if self.current is not None:
            for frame in range(self.current.frames):
                for led in self.current.frame(frame):
                    if any(led):
                        return led
        return lighting.DEFAULT_COLOUR

    @property
    def colour_limit(self) -> int:
        return EFFECTS[self.mode - 1][2] if self.mode else 1

    @property
    def cycle_time(self) -> int:
        return self.current.cycle_time if self.current is not None else CYCLE_MIN

    def edit(self, field: str, value: object) -> bool:
        if self.current is None:
            return False
        if field == "brightness" and type(value) is int:
            self.current.brightness = value
        elif field == "speed" and type(value) is int:
            self.current.cycle_time = invert_cycle(value)
        elif field == "grip_sync":
            self.current.grip_sync = bool(value)
        elif field in ("mode", "colours"):
            mode, colours = self.mode, self.colours
            if field == "mode":
                if type(value) is not int or value not in range(len(EFFECT_NAMES)):
                    return False
                mode = value
                maximum = EFFECTS[mode - 1][2] if mode else 1
                if maximum:
                    colours = colours[:maximum]
            elif isinstance(value, list) and 1 <= len(value) <= self.colour_limit:
                colours = list(value)
            else:
                return False
            if mode:
                candidate = self.current.copy()
                candidate.apply_effect(EFFECTS[mode - 1][1], colours)
                self.current = candidate
            elif field == "mode":
                self.current.restore_effect(self.verified)
                colours = [self._first_lit()]
            self.mode, self.colours = mode, colours
        else:
            return False
        return True
