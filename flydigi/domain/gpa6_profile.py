# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Immutable values shared by GPA6 editors, planners, drivers and package adapters."""
from __future__ import annotations

import binascii
import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Mapping, NamedTuple, Protocol, Sequence

from .devices import Driver, valid_uid
from .models import APEX6_PRODUCT, VADER5_PRODUCT

SOURCE_FIELDS = frozenset({"device_type", "features_raw", "firmware", "format_versions",
                           "uid", "mock", "slot", "captured_at"})


def validate_source_fields(source: dict[str, Any]) -> None:
    """Check fields common to current captures and older portable profiles."""
    if not isinstance(source, dict):
        raise ValueError("Missing profile source metadata")
    for key in ("device_type", "features_raw"):
        if type(source.get(key)) is not int or source[key] not in range(256):
            raise ValueError(f"Invalid profile {key}")
    if "usb_product" in source and (type(source["usb_product"]) is not int
                                    or source["usb_product"] not in (APEX6_PRODUCT, VADER5_PRODUCT)):
        raise ValueError("Invalid GPA6 USB product")
    if (type(source.get("slot")) is not int or source["slot"] not in range(4)
            or not isinstance(source.get("uid"), str) or re.fullmatch(r"[0-9a-f]{32}", source["uid"]) is None
            or not isinstance(source.get("captured_at"), str)
            or ("mock" in source and type(source["mock"]) is not bool)):
        raise ValueError("Invalid profile source metadata")
    for key, size in (("format_versions", 3), ("firmware", 7)):
        values = source.get(key)
        if (not isinstance(values, list) or len(values) != size
                or not all(type(v) is int and 0 <= v <= 65535 for v in values)):
            raise ValueError(f"Invalid profile {key}")


def validate_provenance(source: dict[str, Any], driver: Driver) -> None:
    """Current backups additionally require an exact origin and usable controller UID."""
    if not isinstance(source, dict) or source.keys() - {"usb_product"} != SOURCE_FIELDS:
        raise ValueError("Missing or unexpected GPA6 backup source fields")
    validate_source_fields(source)
    if not valid_uid(source["uid"], driver) or datetime.fromisoformat(source["captured_at"]).tzinfo is None:
        raise ValueError("Invalid GPA6 backup identity, firmware, formats or slot")


class Profile(Protocol):
    source: dict[str, Any]
    cfg_id: int | None

    def blocks(self) -> dict[int, bytes]: ...


@dataclass(frozen=True)
class _Object:
    fields: tuple[tuple[str, object], ...]


def _freeze(value: object) -> object:
    if isinstance(value, dict):
        return _Object(tuple((key, _freeze(item)) for key, item in sorted(value.items())))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError("Unsupported profile metadata")


def _thaw(value: object) -> Any:
    if isinstance(value, _Object):
        return {key: _thaw(item) for key, item in value.fields}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


def matches_active_blocks(state: Sequence[int], slot: int | None, blocks: Mapping[int, bytes], *,
                          mapping_crc: bool, global_crc: bool) -> bool:
    """Compare only A1 fields qualified on the selected build and present in the review."""
    if slot is None or state[0] != slot:
        return False
    if mapping_crc and state[1 + slot] != int.from_bytes(blocks[5][2:4], "little"):
        return False
    return not global_crc or 1 not in blocks or state[5] == binascii.crc_hqx(b"XMUL" + blocks[1][2:], 0xffff)


@dataclass(frozen=True)
class Snapshot:
    """A working slot is independent of the source recorded by a package."""
    uid: str
    slot: int | None
    name: str
    metadata: _Object
    values: tuple[tuple[int, bytes], ...]
    captured_mapping: bytes | None = None

    @classmethod
    def capture(cls, config: Profile, *, captured_mapping: bytes | None = None,
                global_data: bytes | bytearray | None = None) -> Snapshot:
        source = _freeze(config.source)
        if not isinstance(source, _Object):
            raise ValueError("Missing profile source")
        values = config.blocks()
        if global_data is not None:
            values = {**values, 1: bytes(global_data)}
        return cls(config.source["uid"], config.cfg_id, getattr(config, "name", ""), source,
                   tuple(sorted((ram, bytes(blob)) for ram, blob in values.items())),
                   None if captured_mapping is None else bytes(captured_mapping))

    def source(self) -> dict[str, Any]:
        return _thaw(self.metadata)

    def blocks(self) -> dict[int, bytes]:
        return dict(self.values)

    def block(self, ram: int) -> bytes:
        return self.blocks()[ram]

    @property
    def global_data(self) -> bytes | None:
        return self.blocks().get(1)

    @property
    def lighting(self) -> bytes:
        return self.block(4)

    def matches_active_state(self, state: Sequence[int], *, mapping_crc: bool = True,
                             global_crc: bool = True) -> bool:
        """A1 hints at changes to the running slot, XMUL and global settings.

        A portable profile omits globals. Lighting and motors have no A1
        fingerprint, so even a match cannot authorize a write.
        """
        return matches_active_blocks(state, self.slot, self.blocks(),
                                     mapping_crc=mapping_crc, global_crc=global_crc)

    def same_baseline(self, other: Snapshot) -> bool:
        """Capture timestamps and a library label carry no write authority."""
        current, previous = self.source(), other.source()
        for source in (current, previous):
            source.pop("captured_at", None)
        return (self.uid == other.uid and self.slot == other.slot
                and self.values == other.values and current == previous)


class RestoreScope(Enum):
    APEX_PROFILE = "apex-profile"
    APEX_FULL = "apex-backup"
    VADER_PROFILE = "vader-profile"
    VADER_FULL = "vader-backup"

    @property
    def driver(self) -> Driver:
        return {
            RestoreScope.APEX_PROFILE: Driver.APEX6,
            RestoreScope.APEX_FULL: Driver.APEX6,
            RestoreScope.VADER_PROFILE: Driver.VADER5,
            RestoreScope.VADER_FULL: Driver.VADER5,
        }[self]

    @property
    def full(self) -> bool:
        """Only explicit same-controller backups can restore RAM 1."""
        return self in (RestoreScope.APEX_FULL, RestoreScope.VADER_FULL)


@dataclass(frozen=True)
class Package:
    """The exact document and the authorized interpretation of its contents."""
    path: str
    sha256: str
    scope: RestoreScope
    contents: Snapshot


class Step(NamedTuple):
    """One reversible mutation. Only a global field or motor side has a selector."""
    ram: int
    previous: bytes
    after: bytes
    selector: str | None = None


@dataclass(frozen=True)
class Plan:
    before: Snapshot
    wanted: Snapshot
    steps: tuple[Step, ...]
    save: bool
    required_reads: tuple[int, ...]

    def __post_init__(self) -> None:
        if (type(self.save) is not bool or not self.before.uid
                or type(self.before.slot) is not int or self.before.slot not in range(4)):
            raise ValueError("Expected an active slot, identity and explicit persistence intent")
        if self.before.uid != self.wanted.uid or self.before.slot != self.wanted.slot:
            raise ValueError("A profile plan cannot switch controller or slot")
        current = self.before.blocks()
        for step in self.steps:
            if step.ram not in self.required_reads or current.get(step.ram) != step.previous:
                raise ValueError("Inconsistent configuration write sequence")
            current[step.ram] = step.after
        if current != self.wanted.blocks():
            raise ValueError("Planned mutations do not produce the reviewed bytes")

    @property
    def touched(self) -> tuple[int, ...]:
        return tuple(dict.fromkeys(step.ram for step in self.steps))


@dataclass(frozen=True)
class EditResult:
    """Observed bytes from a narrow edit, optionally widened for a whole-slot Save."""
    data: bytes
    slot: int
    save_acknowledged: bool
    before: Snapshot | None = None
    after: Snapshot | None = None
