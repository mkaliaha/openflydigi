# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bounded GPA6 documents, verified recovery files and portable profile catalogs.

The schema distinguishes a three-block profile from a four-block backup.
The scope records the controller family and the intended use. The digest
covers both, the original identity, the name and all block bytes.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
from typing import Any, Callable, Generic, Protocol, TypeVar
import uuid

from ..codecs.gpa6.blocks import RAM_BLOCKS
from ..codecs.gpa6.profiles import ProfileConfig, integer, validate_name
from ..codecs.gpa6.wire import MAX_RAM_SIZE
from ..domain.devices import Driver
from ..domain.native import Package, RestoreScope, Snapshot, validate_provenance
from . import packages

PROFILE_SCHEMA = "openflydigi.gpa6.profile.v2"
BACKUP_SCHEMA = "openflydigi.gpa6.backup.v2"
_APEX_V1 = "openflydigi.apex6.profile.v1"
_VADER_V1 = {"openflydigi.vader5.profile.v1": RestoreScope.VADER_PROFILE,
             "openflydigi.vader5.backup.v1": RestoreScope.VADER_FULL}
_PROFILE = {ram: RAM_BLOCKS[ram] for ram in (4, 5, 6)}


@dataclass(frozen=True)
class Document:
    scope: RestoreScope
    source: dict[str, Any]
    name: str
    blocks: dict[int, bytes]


def _check_provenance(scope: RestoreScope, source: dict[str, Any]) -> None:
    driver = Driver.APEX6 if scope in (RestoreScope.APEX_PROFILE, RestoreScope.APEX_FULL) else Driver.VADER5
    validate_provenance(source, driver)


def pack(scope: RestoreScope, value: Snapshot, *, name: str) -> bytes:
    """Callers validate their hardware fields before passing an immutable capture."""
    source = value.source()
    validate_name(name)
    if scope is RestoreScope.APEX_PROFILE and "mock" not in source:
        # A re-export of an old profile cannot invent its provenance.
        if 1 in value.blocks():
            raise ValueError("A live capture requires explicit mock provenance")
        return _pack_legacy_apex(value, name)
    _check_provenance(scope, source)
    domains = RAM_BLOCKS if scope.full else _PROFILE
    body = {"schema": BACKUP_SCHEMA if scope.full else PROFILE_SCHEMA,
            "scope": scope.value, "source": source, "name": name,
            "blocks": {key: value.block(ram).hex() for ram, key in domains.items()}}
    return packages.encode({**body, "sha256": packages.digest(body)}, sort_keys=True)


def _pack_legacy_apex(value: Snapshot, name: str) -> bytes:
    blocks = {}
    for ram, key in _PROFILE.items():
        data = value.block(ram)
        blocks[key] = {"length": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                       "data_hex": data.hex()}
    return packages.encode({"schema": _APEX_V1, "name": name, "source": value.source(),
                            "blocks": blocks}, sort_keys=True)


def _legacy_apex(doc: dict[str, Any]) -> Document:
    if (set(doc) != {"schema", "name", "source", "blocks"} or not isinstance(doc["blocks"], dict)
            or set(doc["blocks"]) != set(_PROFILE.values())):
        raise ValueError("unexpected or missing profile package fields")
    values = {}
    for ram, key in _PROFILE.items():
        block = doc["blocks"][key]
        if not isinstance(block, dict) or set(block) != {"length", "sha256", "data_hex"}:
            raise ValueError("invalid profile block fields")
        if (not integer(block["length"], 1, MAX_RAM_SIZE) or not isinstance(block["data_hex"], str)
                or len(block["data_hex"]) != block["length"] * 2):
            raise ValueError("profile block length mismatch")
        raw = bytes.fromhex(block["data_hex"])
        if len(raw) != block["length"] or hashlib.sha256(raw).hexdigest() != block["sha256"]:
            raise ValueError("profile block checksum mismatch")
        values[ram] = raw
    return Document(RestoreScope.APEX_PROFILE, doc["source"], doc["name"], values)


def _blocks(raw: object, full: bool) -> dict[int, bytes]:
    domains = RAM_BLOCKS if full else _PROFILE
    if not isinstance(raw, dict) or set(raw) != set(domains.values()):
        raise ValueError("missing or unexpected native configuration blocks")
    blocks = {}
    for ram, name in domains.items():
        value = raw[name]
        if not isinstance(value, str) or not 0 < len(value) <= 2 * MAX_RAM_SIZE:
            raise ValueError(f"invalid {name} block")
        blocks[ram] = bytes.fromhex(value)
        if value != blocks[ram].hex():
            raise ValueError(f"invalid {name} encoding")
    return blocks


def decode(raw: bytes | str) -> Document:
    """Read both current schemas and each family's existing v1 documents."""
    doc = packages.decode(raw)
    if not isinstance(doc, dict) or not isinstance(doc.get("schema"), str):
        raise ValueError("Expected a native profile or controller backup")
    schema = doc["schema"]
    if schema == _APEX_V1:
        return _legacy_apex(doc)
    if schema in _VADER_V1:
        scope = _VADER_V1[schema]
        fields = {"schema", "source", "blocks"}
        if not scope.full:
            fields.add("name")
    elif schema in (PROFILE_SCHEMA, BACKUP_SCHEMA):
        scope = RestoreScope(doc.get("scope"))
        if scope.full != (schema == BACKUP_SCHEMA):
            raise ValueError("Native document scope and schema disagree")
        fields = {"schema", "scope", "source", "name", "blocks"}
    else:
        raise ValueError("Expected a native profile or controller backup")
    digest = doc.pop("sha256", None)
    if set(doc) != fields or digest != packages.digest(doc):
        raise ValueError("Invalid native document fields or checksum")
    _check_provenance(scope, doc["source"])
    name = doc.get("name", "Controller backup")
    validate_name(name)
    return Document(scope, doc["source"], name, _blocks(doc["blocks"], scope.full))


def folder(family: str, kind: str) -> Path:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "openflydigi" / family / kind


def recovery_path(family: str) -> Path:
    return folder(family, "recovery") / (uuid.uuid4().hex + ".json")


class Capture(Protocol):
    def freeze(self) -> Snapshot: ...


C = TypeVar("C", bound=Capture)


def publish_recovery(path: Path | str, before: C, *, export: Callable[[Path, C], None],
                     load: Callable[[Path], C]) -> Path:
    """Reopen the durable file and verify every original byte before dispatch."""
    original = before.freeze()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    export(path, before)
    recovered = load(path).freeze()
    if (recovered.source() != original.source() or recovered.name != original.name
            or recovered.blocks().keys() != RAM_BLOCKS.keys() or not recovered.same_baseline(original)):
        raise ValueError(f"Native recovery backup did not verify at {path}")
    return path


P = TypeVar("P", bound=ProfileConfig)


class Library(packages.Library, Generic[P]):
    """One immutable catalog contract. All public library actions are profile-only."""
    def __init__(self, directory: Path | str, scope: RestoreScope, *,
                 project: Callable[[Document], P], pack_profile: Callable[[P], bytes]) -> None:
        super().__init__(directory)
        self._scope = scope
        self._project = project
        self._pack = pack_profile

    def _add(self, profile: P, name: str | None) -> str:
        if name is not None:
            profile = profile.copy()
            profile.name = name
        content = self._pack(profile)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = uuid.uuid4().hex
        packages.publish_bytes(self.path(entry), content)
        return entry

    def get(self, entry_id: str) -> P:
        return self._project(decode(packages.read(self.path(entry_id))))

    def list(self, *, include_playback: bool = False, include_packages: bool = False) -> list[dict[str, Any]]:
        result = []
        for entry_id, path in self.entries():
            try:
                data = packages.read(path)
                document = decode(data)
                config = self._project(document)
                entry = {"id": entry_id, **config.describe()}
                if document.scope.full:
                    entry["full_backup"] = True
                if include_packages:
                    entry["package"] = Package(str(path.absolute()), hashlib.sha256(data).hexdigest(),
                                               self._scope, config.freeze())
                if include_playback:
                    entry["playback_warnings"] = config.playback_warnings()
                result.append(entry)
            except (OSError, ValueError) as exc:
                result.append({"id": entry_id, "error": str(exc)})
        return result

    def import_file(self, path: Path | str, *, name: str | None = None) -> str:
        return self._add(self._project(decode(packages.read(path))), name)

    def portable_bytes(self, entry_id: str) -> bytes:
        """Exports and offline inspection never include controller settings."""
        return self._pack(self.get(entry_id))

    def export(self, entry_id: str, path: Path | str) -> None:
        packages.publish_bytes(path, self.portable_bytes(entry_id))


def load_changes(path: Path | str) -> dict[str, Any]:
    """Decode a bounded edit object before device discovery for preview or Apply."""
    changes = packages.decode(packages.read(path), label="GPA6 edit file")
    if not isinstance(changes, dict) or not changes:
        raise ValueError("edit requires a nonempty object")
    return changes
