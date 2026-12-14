# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Full same-controller, same-slot recovery documents for native Vader 5."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any
import uuid

from ..codecs.gpa6.blocks import RAM_BLOCKS
from ..codecs.gpa6.wire import MAX_RAM_SIZE, ProtocolError
from ..domain.native import Package, RestoreScope
from ..domain.vader5 import Config, validate, validate_source
from . import packages

SCHEMA = "openflydigi.vader5.backup.v1"


def load_changes(path: Path | str) -> dict[str, Any]:
    """Decode a bounded edit object before device discovery for preview or Apply."""
    changes = packages.decode(packages.read(path), label="Vader 5 Pro edit file")
    if not isinstance(changes, dict) or not changes:
        raise ValueError("edit requires a nonempty object")
    return changes


def _document(config: Config) -> dict[str, Any]:
    validate(config)
    blocks = {RAM_BLOCKS[ram]: data.hex() for ram, data in config.blocks().items()}
    doc = {"schema": SCHEMA, "source": config.source, "blocks": blocks}
    doc["sha256"] = packages.digest(doc)
    return doc


def pack_config(config: Config) -> bytes:
    return packages.encode(_document(config), ensure_ascii=True)


def decode_blocks(raw: object, domains: dict[int, str]) -> dict[int, bytes]:
    """Require the exact set of RAM blocks and canonical, bounded hex."""
    if not isinstance(raw, dict) or set(raw) != set(domains.values()):
        raise ValueError("missing or unexpected Vader backup blocks")
    blocks = {}
    for ram, name in domains.items():
        value = raw[name]
        if not isinstance(value, str) or not 0 < len(value) <= 2 * MAX_RAM_SIZE:
            raise ValueError(f"invalid Vader {name} block")
        blocks[ram] = bytes.fromhex(value)
        if value != blocks[ram].hex():
            raise ValueError(f"invalid Vader {name} encoding")
    return blocks


def from_document(doc: object) -> Config:
    """Decode a full backup, including one explicitly imported into the library."""
    if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA
            or set(doc) != {"schema", "source", "blocks", "sha256"}):
        raise ValueError("expected an OpenFlydigi Vader GPA6 backup, not a diagnostic snapshot or other profile")
    try:
        body = dict(doc)
        if body.pop("sha256") != packages.digest(body):
            raise ValueError("Vader backup checksum mismatch")
        validate_source(body["source"])
        config = Config(decode_blocks(body["blocks"], RAM_BLOCKS), body["source"])
        validate(config)
        return config
    except (KeyError, TypeError, RecursionError, UnicodeError) as exc:
        raise ValueError("malformed Vader backup") from exc


def unpack_config(data: bytes | str) -> Config:
    return from_document(packages.decode(data, label="Vader backup"))


def load_config(path: Path | str) -> Config:
    return unpack_config(packages.read(path))


def load_package(path: Path | str) -> Package:
    return packages.capture(path, RestoreScope.VADER_FULL, lambda raw: unpack_config(raw).freeze())


def export_config(path: Path | str, config: Config) -> None:
    packages.publish_bytes(path, pack_config(config))


def recovery_path() -> Path:
    root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return root / "openflydigi/vader5/recovery" / (uuid.uuid4().hex + ".json")


def publish_recovery(path: Path | str, before: Config) -> Path:
    """Verify that the new file can reproduce every original byte before dispatch."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    export_config(path, before)
    recovered = load_config(path)
    if recovered.source != before.source or recovered.blocks() != before.blocks():
        raise ProtocolError("Vader recovery backup did not verify")
    return path
