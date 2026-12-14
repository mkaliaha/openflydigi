# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Prepare a legacy profile against one controller snapshot without any I/O."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..codecs import legacy
from ..codecs.legacy.macros import MACRO_STORE_SIZES


class MacroChoice(Enum):
    KEEP = "keep"
    CLEAR = "clear"


def separate_recording_warning(code: str, config: legacy.MappingConfig) -> str:
    """A mixed-layout Vader slot can play recordings outside its v3.1 page."""
    if code == "f5" and config.macros_in_blob:
        return ("This Vader profile uses v3.1. Onboard recordings may live in a separate store "
                "that this profile cannot display, back up or restore.")
    return ""


@dataclass(frozen=True)
class Review:
    """A raw separate-store profile cannot become a draft by omission."""

    source: bytes
    destination: bytes
    bank: int
    _draft: bytes
    _cleared: bytes | None = None

    @property
    def needs_choice(self) -> bool:
        return self._cleared is not None

    def resolve(self, choice: MacroChoice | None = None) -> bytes:
        if self._cleared is None:
            if choice is not None:
                raise ValueError("This backup already includes its macros.")
        elif choice is MacroChoice.CLEAR:
            return self._cleared
        elif choice is not MacroChoice.KEEP:
            raise ValueError("Choose whether to keep or clear the current macros.")
        return self._draft


@dataclass(frozen=True)
class Backup:
    """Validate the source before even a selecting controller read."""

    data: bytes

    def __post_init__(self) -> None:
        if len(self.data) - legacy.PROFILE_BYTES not in (0, *MACRO_STORE_SIZES):
            raise ValueError(f"Unexpected profile size of {len(self.data)} bytes.")
        object.__setattr__(self, "data", bytes(self.data))
        config = legacy.unpack_config(self.data)
        if config.proto_version not in (0x0301, legacy.PROTO_V32):
            raise ValueError("Unsupported profile format.")
        if config.macros_in_blob and config.macro_store is not None:
            raise ValueError("An inline profile cannot have a separate macro store.")
        config.validate_macros()

    @property
    def includes_store(self) -> bool:
        return len(self.data) > legacy.PROFILE_BYTES

    def review(self, destination: bytes, bank: int) -> Review:
        destination = bytes(destination)
        target = legacy.unpack_config(destination, bank)
        candidate = legacy.unpack_config(self.data, bank)
        if len(target.blob) != legacy.PROFILE_BYTES or candidate.proto_version != target.proto_version:
            raise ValueError("This profile uses a different format from the controller.")
        if not target.macros_in_blob:
            current = target.macro_store
            if current is None:
                raise ValueError("Reload the controller's macro store before restoring.")
            if candidate.macro_store is None:
                # The CLI keeps the entire live store, including any unknown
                # records. Clearing it requires a separate desktop decision.
                candidate.data_version = target.data_version
                candidate.macro_store = current
                keep = legacy.pack_config(candidate)
                candidate.macro_store = current.empty_copy()
                return Review(self.data, destination, bank, keep, legacy.pack_config(candidate))
            source = candidate.macro_store.blob
            if len(source) > len(current.blob):
                raise ValueError("This backup has a larger macro store than the controller.")
            # Old single-slot resets erased the entire 81-packet store after
            # its version. Keep empty_copy's zero count when expanding those
            # backups: 7.1.5.4 returns zero after Save even if sent 0xffff.
            candidate.macro_store = current.empty_copy()
            erased_reset = len(source) < len(current.blob) and all(b == 0xff for b in source[2:])
            if not erased_reset:
                candidate.macro_store.blob[:len(source)] = source
            # Firmware enforces tighter bounds than SDK-sized stores do.
            candidate.validate_macros()
        candidate.adopt_metadata(target)
        return Review(self.data, destination, bank, legacy.pack_config(candidate))
