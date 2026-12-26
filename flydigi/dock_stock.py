# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Fetch and identify CD2 stock animations without opening a device."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from . import downloads, games
from .codecs.cd2_stock import Animation, MAPPINGS, MAX_BYTES, decode
from .storage import files, stock

WEB = "https://space_station.flydigi.com/assets/"


def path_for(device_type: int) -> Path:
    return games.DATA_DIR / "dock" / "cd2" / f"default_mapping_{device_type}.dat"


def cached_files() -> dict[int, Path]:
    return stock.cached_files(MAPPINGS, path_for)


def load(path: Path | str, *, downloaded_for: int | None = None) -> Animation:
    data = files.read(path, maximum=MAX_BYTES, label="CD2 mapping")
    matches = stock.matching_editions(MAPPINGS, data, downloaded_for=downloaded_for)
    if len(matches) != 1:
        raise ValueError("Unknown CD2 mapping. Choose a verified Flydigi .dat file.")
    animation = Animation(matches[0], decode(data))
    animation.payload()
    return animation


def fetch(device_type: int, *, before_download: Callable[[], None] | None = None) -> Path:
    asset = MAPPINGS.get(device_type)
    if asset is None:
        raise ValueError("No stock animation for this dock edition.")
    cached = cached_files()
    if device_type in cached:
        return cached[device_type]
    if before_download is not None:
        before_download()
    data = downloads.read(WEB + asset.filename, asset.size, timeout=90)
    stock.publish(MAPPINGS, path_for, cached, {device_type: data})
    return path_for(device_type)
