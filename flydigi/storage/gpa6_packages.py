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
from typing import Any, Callable, Generic, TypeVar
import uuid

from ..codecs.gpa6.blocks import RAM_BLOCKS, global_config
from ..codecs.gpa6.profiles import Gpa6Config, ProfileConfig, integer, validate_name
from ..codecs.gpa6.wire import MAX_RAM_SIZE
from ..domain.gpa6_profile import Package, RestoreScope, Snapshot, validate_provenance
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


def _pack(scope: RestoreScope, value: Snapshot, *, name: str) -> bytes:
    """Callers validate their hardware fields before passing an immutable capture."""
    source = value.source()
    validate_name(name)
    if scope is RestoreScope.APEX_PROFILE and "mock" not in source:
        # A re-export of an old profile cannot invent its provenance.
        if 1 in value.blocks():
            raise ValueError("A live capture requires explicit mock provenance")
        return _pack_legacy_apex(value, name)
    validate_provenance(source, scope.driver)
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
        raise ValueError("missing or unexpected GPA6 configuration blocks")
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
        raise ValueError("Expected a GPA6 profile or controller backup")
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
            raise ValueError("GPA6 document scope and schema disagree")
        fields = {"schema", "scope", "source", "name", "blocks"}
    else:
        raise ValueError("Expected a GPA6 profile or controller backup")
    digest = doc.pop("sha256", None)
    if set(doc) != fields or digest != packages.digest(doc):
        raise ValueError("Invalid GPA6 document fields or checksum")
    validate_provenance(doc["source"], scope.driver)
    name = doc.get("name", "Controller backup")
    validate_name(name)
    return Document(scope, doc["source"], name, _blocks(doc["blocks"], scope.full))


def folder(family: str, kind: str) -> Path:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "openflydigi" / family / kind


def recovery_path(family: str, *, kind: str = "recovery") -> Path:
    return folder(family, kind) / (uuid.uuid4().hex + ".json")


C = TypeVar("C", bound=Gpa6Config)
P = TypeVar("P", bound=ProfileConfig)


@dataclass(frozen=True)
class Format(Generic[C]):
    """A trusted interpretation of a document, chosen before opening a file."""
    scope: RestoreScope
    model: type[C]
    label: str
    construct: Callable[[Document], C]
    title: Callable[[C], str]
    validate: Callable[[C], None] | None

    def require(self, value: object) -> C:
        # A portable type can inherit another model's editing operations.
        # Sharing a base class does not make its files interchangeable.
        if type(value) is not self.model:
            raise ValueError(f"Expected {self.label}")
        return value

    def checked(self, config: C) -> C:
        self.require(config)
        if self.validate:
            self.validate(config)
        return config

    def _encode(self, config: C) -> tuple[Snapshot, bytes]:
        verified = self.checked(config)
        original = verified.freeze()
        return original, _pack(self.scope, original, name=self.title(verified))

    def pack(self, config: C) -> bytes:
        return self._encode(config)[1]

    def export(self, path: Path | str, config: C) -> None:
        packages.publish_bytes(path, self.pack(config))

    def from_document(self, document: Document, *, allow_backup: bool = False) -> C:
        if document.scope is not self.scope:
            raise ValueError(f"Expected {self.label}")
        return self.checked(self.construct(document))

    def unpack(self, data: bytes | str, *, allow_backup: bool = False) -> C:
        return self.from_document(decode(data), allow_backup=allow_backup)

    def load(self, path: Path | str, *, allow_backup: bool = False) -> C:
        return self.unpack(packages.read(path), allow_backup=allow_backup)

    def package(self, path: Path, raw: bytes, config: C) -> Package:
        """Bind the authorized projection to the exact reviewed file, including its metadata."""
        return Package(str(path.absolute()), hashlib.sha256(raw).hexdigest(), self.scope, config.freeze())

    def load_package(self, path: Path | str, *, allow_backup: bool = False) -> Package:
        source = Path(path).absolute()
        raw = packages.read(source)
        return self.package(source, raw, self.unpack(raw, allow_backup=allow_backup))


@dataclass(frozen=True)
class Backup(Format[C]):
    """All four RAM blocks for the original controller and slot."""
    family: str
    thaw: Callable[[Snapshot], C]

    def __post_init__(self) -> None:
        if not self.scope.full:
            raise ValueError("A controller backup requires full scope")

    def checked(self, config: C) -> C:
        super().checked(config)
        validate_provenance(config.source, self.scope.driver)
        slot = config.active_slot()
        data = config.require_global()
        if slot != config.source["slot"] or data[:2] != bytes((1, slot)):
            raise ValueError("A full backup requires the original controller slot")
        # A malformed file cannot establish that the selected pad changed.
        global_config(data, config.source["format_versions"][0])
        return config

    def recovery_path(self) -> Path:
        return recovery_path(self.family)

    def publish_recovery(self, path: Path | str, before: C) -> Path:
        """Verify both the original file and its interpretation as a full restore."""
        original, content = self._encode(before)
        path = Path(path)
        raw = packages.publish_recovery(path, content, label="GPA6 recovery backup")
        recovered = self.unpack(raw).freeze()
        if (recovered.source() != original.source() or recovered.name != original.name
                or recovered.blocks().keys() != RAM_BLOCKS.keys() or not recovered.same_baseline(original)):
            raise ValueError(f"GPA6 recovery backup did not verify at {path}")
        return path


@dataclass(frozen=True)
class Portable(Format[P], Generic[P, C]):
    """Only explicit extraction may omit the global block of a verified backup."""
    backup: Backup[C]

    def __post_init__(self) -> None:
        if self.scope.full or self.scope.driver is not self.backup.scope.driver:
            raise ValueError("A portable profile requires the same controller's backup format")

    def _project(self, verified: C) -> P:
        # Use the portable constructor even when both formats share a model.
        # It sets the working slot without inheriting RAM 1 or changing the source.
        document = Document(self.scope, verified.source, self.backup.title(verified), verified.profile_blocks())
        return super().checked(self.construct(document))

    def checked(self, config: P) -> P:
        # The direct export and library APIs also accept a live ProfileConfig.
        # Never discard a mismatched global block just because the type matches.
        if self.require(config).observed_global is not None:
            return self.from_capture(self.backup.require(config))
        return super().checked(config)

    def from_capture(self, config: C) -> P:
        return self._project(self.backup.checked(config))

    def from_document(self, document: Document, *, allow_backup: bool = False) -> P:
        if allow_backup is True and document.scope is self.backup.scope:
            return self._project(self.backup.from_document(document))
        return super().from_document(document)


class Library(packages.Library, Generic[P, C]):
    """One immutable catalog contract. All public library actions are profile-only."""
    profile: Portable[P, C]

    def __init__(self, directory: Path | str | None, *, publish: Callable[[C, Path | str | None], Path],
                 publish_entry: Callable[[C, str], str] | None = None) -> None:
        self.backup = self.profile.backup
        super().__init__(folder(self.backup.family, "profiles") if directory is None else directory)
        self._publish = publish
        self._publish_entry = publish_entry

    def _capture(self, snapshot: Snapshot, expected_slot: int | None) -> C:
        """A live catalog operation always starts from the complete selected slot."""
        source = snapshot.source()
        if (type(snapshot.slot) is not int or snapshot.slot not in range(4)
                or snapshot.uid != source.get("uid") or snapshot.slot != source.get("slot")
                or (expected_slot is not None and (type(expected_slot) is not int or snapshot.slot != expected_slot))):
            raise ValueError("The active profile changed. No backup was created.")
        if (len(snapshot.values) != len(RAM_BLOCKS) or snapshot.blocks().keys() != RAM_BLOCKS.keys()
                or any(type(ram) is not int for ram, _ in snapshot.values)):
            raise ValueError("A live capture requires all four GPA6 configuration blocks")
        return self.backup.thaw(snapshot)

    def add_capture(self, snapshot: Snapshot, *, name: str | None, expected_slot: int | None) -> str:
        return self.add(self.profile.from_capture(self._capture(snapshot, expected_slot)), name=name)

    def export_capture(self, path: Path | str, snapshot: Snapshot, *, full: bool,
                       expected_slot: int | None) -> None:
        if type(full) is not bool:
            raise ValueError("Choose a portable profile or a full backup")
        config = self._capture(snapshot, expected_slot)
        if full:
            self.backup.export(path, config)
        else:
            self.profile.export(path, self.profile.from_capture(config))

    def recover(self, before: Gpa6Config, operation: str, destination: Path | str | None) -> tuple[Path, str | None]:
        """An explicit file takes precedence over an automatic entry or recovery path."""
        current = self.backup.require(before)
        if destination is None and operation in ("switch", "restore") and self._publish_entry is not None:
            entry = self._publish_entry(current, operation)
            return self.path(entry), entry
        return self._publish(current, destination), None

    def add(self, config: P | C, *, name: str | None = None) -> str:
        profile = (config if type(config) is self.profile.model
                   else self.profile.from_capture(self.backup.require(config)))
        if name is not None:
            profile = profile.copy()
            profile.name = name
        content = self.profile.pack(profile)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = uuid.uuid4().hex
        packages.publish_bytes(self.path(entry), content)
        return entry

    def get(self, entry_id: str) -> P:
        return self.profile.load(self.path(entry_id), allow_backup=True)

    def list(self, *, include_playback: bool = False, include_packages: bool = False) -> list[dict[str, Any]]:
        result = []
        for entry_id, path in self.entries():
            try:
                data = packages.read(path)
                document = decode(data)
                config = self.profile.from_document(document, allow_backup=True)
                entry = {"id": entry_id, **config.describe()}
                if document.scope.full:
                    entry["full_backup"] = True
                if include_packages:
                    entry["package"] = self.profile.package(path, data, config)
                if include_playback:
                    entry["playback_warnings"] = config.playback_warnings()
                result.append(entry)
            except (OSError, ValueError) as exc:
                result.append({"id": entry_id, "error": str(exc)})
        return result

    def import_file(self, path: Path | str, *, name: str | None = None) -> str:
        return self.add(self.profile.load(path, allow_backup=True), name=name)

    def portable_bytes(self, entry_id: str) -> bytes:
        """Exports and offline inspection never include controller settings."""
        return self.profile.pack(self.get(entry_id))

    def export(self, entry_id: str, path: Path | str) -> None:
        packages.publish_bytes(path, self.portable_bytes(entry_id))


def load_changes(path: Path | str) -> dict[str, Any]:
    """Decode a bounded edit object before device discovery for preview or Apply."""
    changes = packages.decode(packages.read(path), label="GPA6 edit file")
    if not isinstance(changes, dict) or not changes:
        raise ValueError("edit requires a nonempty object")
    return changes
