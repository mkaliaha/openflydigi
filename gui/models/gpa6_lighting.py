# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One native LGHT draft for a single verified controller profile."""
from __future__ import annotations

from copy import deepcopy

from flydigi.codecs.gpa6.lighting import MODES, LightingConfig


LIGHT_EFFECTS = [mode.title() for mode in MODES]


class Gpa6LightingDraft:
    """Only the selected mode is encoded. Keep other palettes until Apply."""

    def __init__(self, blob: bytes, *, allow_sync: bool) -> None:
        self.allow_sync = allow_sync
        self._original = self.current = LightingConfig(blob)
        self._modes: dict[int, LightingConfig] = {self.current.mode: self.current}

    @property
    def colour_limit(self) -> int:
        return {1: 1, 2: 8, 3: 8}.get(self.current.mode, 0)

    def verified(self, blob: bytes) -> bool:
        """A reply for an earlier submission must leave later edits intact."""
        self._original = LightingConfig(blob)
        if self.current.blob != blob:
            return False
        # A mode such as Streaming does not encode the previous palette.
        self.current = self._original
        self._modes = {self.current.mode: self.current}
        return True

    def edit(self, field: str, value: object) -> bool:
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
