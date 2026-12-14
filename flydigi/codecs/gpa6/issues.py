# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Stable reasons for refusing a mapping or asking for playback review."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Handling(Enum):
    BLOCK = "loader refusal"
    REPAIR = "reject newly authored issue"
    REVIEW = "playback review"


def freeze(value: Any) -> Any:
    """Canonical identity for nested decoded targets, preserving sequence order."""
    if isinstance(value, dict):
        return tuple(sorted((k, freeze(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(freeze(v) for v in value)
    if isinstance(value, bytearray):
        return bytes(value)
    return value


@dataclass(frozen=True)
class Issue:
    code: str
    location: tuple[str | int, ...]
    values: tuple[Any, ...]
    handling: Handling
    message: str = field(compare=False)

    @property
    def identity(self) -> tuple[Any, ...]:
        """An ordered multiset of these keys survives label changes and translations."""
        return self.code, self.location, self.values, self.handling.name

    @property
    def repair_identity(self) -> tuple[Any, ...]:
        """Deleting a broken record can move another occurrence within its section."""
        where = self.location
        if len(where) >= 4 and where[0] in ("binding", "macro", "zone") and isinstance(where[-1], int):
            where = where[:-1]
        return self.code, where, self.values, self.handling.name
