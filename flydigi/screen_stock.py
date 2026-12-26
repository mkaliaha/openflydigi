# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Verify and reuse Flydigi stock animations without opening a device."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import io
from pathlib import Path

from . import downloads, games
from .codecs.panel import FRAME_LEN
from .storage import files

WEB = "https://space_station.flydigi.com/assets/"
INSTALLER = ("https://tencent-android.cdn.flydigi.com/PC/SpaceStation4.0/"
             "Flydigi%20Space%20Station_setup_4.2.3.1.exe")
# All k5 assets fit in the first 28 MiB of this release. Verify that prefix
# before decoding any of it. No installer is written to disk or executed.
PREFIX_SIZE = 28 << 20
PREFIX_SHA256 = "ba0a5e308739d1c83aacfef715384b07029463665c2ed4e01c84da40b5612a80"
STREAM_START = 905_737  # after zlb, LZMA1 properties and the 8 MiB dictionary size


@dataclass(frozen=True)
class StockImage:
    frames: int
    sha256: str
    # A web asset filename or a byte offset in the decompressed solid stream.
    source: str | int

    @property
    def size(self) -> int:
        return self.frames * FRAME_LEN

    @property
    def download_size(self) -> int:
        return self.size if isinstance(self.source, str) else PREFIX_SIZE


# The standard Apex 5 Windows resource matches the standard Apex 6 web asset.
_STANDARD = StockImage(137, "f755eb27942f028ac1d4b52d300005282f253768278718cc1be3e563d7178b3e",
                       "default_screen_image_149-CKZaevgU.bin")
IMAGES = {
    128: _STANDARD,
    129: StockImage(132, "916fb4282e73335ee4f328caa5f1689031e7aa2fe9860c554b11d1f20ae298d5", 90_893_799),
    133: StockImage(85, "0625b41eefe85a96de6e647d2da7d2b719563e39ea892f3f128b01cab2f487ac", 94_273_527),
    134: StockImage(10, "8a77b7b7872731e9dfa680e21f74b778f051f0b08167e2accfbda62e975792c7", 96_449_867),
    135: StockImage(144, "658c1d0eb05210be22480d1b69380f8d626b45284c6ca0297f496c13d3f228d3", 96_705_907),
    136: StockImage(42, "1dc5121a72aa1ff23956d746f3e1dd24a917bca20c1b5c6962ff909015856089", 100_392_883),
    149: _STANDARD,
    150: _STANDARD,
    152: StockImage(11, "39a2b31768ae3af88c339e8283aa27ffb9cd1d27f6d5ce785c8acdff106a49f6",
                    "default_screen_image_152-DseUPZv5.bin"),
    153: StockImage(109, "ef514d3cea9a220e9baae5a1eb3296870964aa057172d87890102baecdb59034",
                    "default_screen_image_153-jnkQHoFE.bin"),
    154: StockImage(10, "5e114a79962ffc3e4f74d7b8cc44a64e396e6fdf229c1d9735849e335fe96672",
                    "default_screen_image_154-BVsaLdGx.bin"),
    155: StockImage(125, "49092029774166e0be69fb25b4cc06952a51f144f764350ee7f146466bb0d577",
                    "default_screen_image_155-zRic__4l.bin"),
    156: StockImage(117, "8527db03cf4759e6da09d14045fdc186e943c61ce79ebbed1f111714a66d9f74",
                    "default_screen_image_156-BKVX7q--.bin"),
    157: StockImage(46, "3e811f6da0fa6518496f762029de09dd1bb73322e9decbf767f9e203415b9a46",
                    "default_screen_image_157-CBcUEOIh.bin"),
}


def matching_editions(data: bytes, *, downloaded_for: int | None = None) -> tuple[int, ...]:
    """A .bin has no edition metadata. Several editions share the same bytes."""
    digest = hashlib.sha256(data).hexdigest()
    matches = tuple(sku for sku, image in IMAGES.items()
                    if image.size == len(data) and image.sha256 == digest)
    if downloaded_for is not None and downloaded_for not in matches:
        raise ValueError("Flydigi stock image failed size or SHA-256 verification.")
    return matches


def path_for(device_type: int) -> Path:
    return games.DATA_DIR / "screen" / f"default_screen_image_{device_type}.bin"


def cached_files() -> dict[int, Path]:
    """Index verified local files, including those saved under a shared edition."""
    found: dict[int, Path] = {}
    for sku, image in IMAGES.items():
        if sku in found:
            continue
        path = path_for(sku)
        try:
            data = files.read(path, maximum=image.size, label="stock image")
            editions = matching_editions(data, downloaded_for=sku)
        except (OSError, ValueError):
            continue
        found.update(dict.fromkeys(editions, path))
    return found


def _installer_images() -> dict[int, bytes]:
    import lzma

    prefix = downloads.read(INSTALLER, PREFIX_SIZE, timeout=90, partial=True)
    if len(prefix) != PREFIX_SIZE or hashlib.sha256(prefix).hexdigest() != PREFIX_SHA256:
        raise ValueError("Space Station 4.2.3.1 download failed SHA-256 verification.")
    compressed = io.BytesIO(prefix)
    compressed.seek(STREAM_START)
    with lzma.LZMAFile(compressed, format=lzma.FORMAT_RAW,
                       filters=[{"id": lzma.FILTER_LZMA1, "dict_size": 8 << 20}]) as stream:
        # Forward seeks decode the solid stream once for all five editions.
        offsets = sorted((image.source, sku) for sku, image in IMAGES.items()
                         if isinstance(image.source, int))
        images = {}
        for offset, sku in offsets:
            stream.seek(offset)
            images[sku] = stream.read(IMAGES[sku].size)
        return images


def fetch(device_type: int, *, before_download: Callable[[], None] | None = None) -> Path:
    image = IMAGES.get(device_type)
    if image is None:
        raise ValueError("No stock animation for this controller edition.")
    cached = cached_files()
    if device_type in cached:
        return cached[device_type]
    if before_download is not None:
        before_download()
    if isinstance(image.source, str):
        images = {device_type: downloads.read(WEB + image.source, image.size, timeout=90)}
    else:
        images = _installer_images()
    # Check the whole batch before publishing any of it.
    for sku, data in images.items():
        matching_editions(data, downloaded_for=sku)
    for sku, data in images.items():
        if sku not in cached:
            files.write_atomic(path_for(sku), data)
    return path_for(device_type)
