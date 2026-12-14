# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One native LGHT draft for a single verified controller profile."""
from __future__ import annotations

from copy import deepcopy

from flydigi.codecs.gpa6.lighting import MODES, LightingConfig


LIGHT_EFFECTS = [mode.title() for mode in MODES]


class Gpa6LightingDraft:
    """Only the selected mode is encoded. Keep other palettes until Apply."""

    effect_names = LIGHT_EFFECTS
    brightness_max = 100
    speed_min, speed_max = 0, 100

    def __init__(self, blob: bytes | None, *, allow_sync: bool) -> None:
        self.allow_sync = allow_sync
        self._original = self.current = LightingConfig(blob) if blob is not None else None
        self._modes: dict[int, LightingConfig] = {}
        if self.current is not None:
            self._modes[self.current.mode] = self.current

    @property
    def mode(self) -> int:
        return self.current.mode if self.current is not None else 0

    @property
    def colours(self) -> list:
        return self.current.colours if self.current is not None else []

    @property
    def colour_limit(self) -> int:
        return {1: 1, 2: 8, 3: 8}.get(self.mode, 0)

    @property
    def has_brightness(self) -> bool:
        return self.mode != 0

    @property
    def has_speed(self) -> bool:
        return self.mode in (2, 3, 4, 5)

    @staticmethod
    def invert(value: int) -> int:
        return 100 - value

    @property
    def cycle_time(self) -> int:
        return self.invert(self.current.speed) if self.current is not None else 50

    def rebase(self, blob: bytes) -> None:
        """Keep all palettes and newer edits, but undo to the verified bytes."""
        if self._original is not None and self._original.blob != blob:
            self._original = LightingConfig(blob)

    def edit(self, field: str, value: object) -> bool:
        if self.current is None or self._original is None:
            return False
        if field == "mode":
            if type(value) is not int or value not in range(len(MODES)):
                return False
            candidate = deepcopy(self._modes.get(value, self.current))
            candidate.mode = value
            if value == 1:
                candidate.colours = candidate.colours[:1]
            # Vibration sync belongs to the profile, not to one mode.
            candidate.grip_sync = self.current.grip_sync
        else:
            candidate = deepcopy(self.current)
            if field == "grip_sync":
                if not self.allow_sync:
                    return False
                candidate.grip_sync = bool(value)
            elif field == "colours":
                if not isinstance(value, list) or not 1 <= len(value) <= self.colour_limit:
                    return False
                candidate.colours = value
            elif field == "speed" and type(value) is int:
                candidate.speed = value
            elif field == "brightness" and type(value) is int:
                candidate.brightness = value
            else:
                return False

        # A capture may have no envelope or no trailing sync byte. Undo
        # restores those exact bytes instead of canonicalizing the capture.
        if (candidate.base() == self._original.base()
                and candidate.grip_sync == self._original.grip_sync):
            candidate.blob = self._original.blob
        else:
            candidate.encode()
        self._modes[candidate.mode] = self.current = candidate
        return True
