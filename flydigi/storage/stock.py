# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Content matching and publication for pinned Flydigi animation files."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from . import files


class Asset(Protocol):
    @property
    def size(self) -> int: ...

    @property
    def sha256(self) -> str: ...


def matching_editions(catalog: Mapping[int, Asset], data: bytes, *,
                      downloaded_for: int | None = None) -> tuple[int, ...]:
    digest = sha256(data).hexdigest()
    matches = tuple(sku for sku, asset in catalog.items()
                    if asset.size == len(data) and asset.sha256 == digest)
    if downloaded_for is not None and downloaded_for not in matches:
        raise ValueError("Flydigi stock image failed size or SHA-256 verification.")
    return matches


def cached_files(catalog: Mapping[int, Asset], path_for: Callable[[int], Path]) -> dict[int, Path]:
    """Index verified local files, including those saved under a shared edition."""
    found: dict[int, Path] = {}
    for sku, asset in catalog.items():
        if sku in found:
            continue
        path = path_for(sku)
        try:
            data = files.read(path, maximum=asset.size, label="stock image")
            editions = matching_editions(catalog, data, downloaded_for=sku)
        except (OSError, ValueError):
            continue
        found.update(dict.fromkeys(editions, path))
    return found


def publish(catalog: Mapping[int, Asset], path_for: Callable[[int], Path],
            cached: Mapping[int, Path], images: Mapping[int, bytes]) -> None:
    """Verify the entire download before replacing any cache entry."""
    for sku, data in images.items():
        matching_editions(catalog, data, downloaded_for=sku)
    for sku, data in images.items():
        if sku not in cached:
            files.write_atomic(path_for(sku), data)
