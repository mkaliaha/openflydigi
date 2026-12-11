# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Read the standalone renderer presets from one verified Flydigi release."""
import hashlib
import json
from pathlib import Path
import urllib.request

from . import games

VERSION = "5.0.2.12"
URL = f"https://tencent-api.cdn.flydigi.com/app/Flydigi-Engine-{VERSION}-x64-setup.exe"
SIZE = 61_250_144
SHA256 = "097a867c9192c7b3104cd07ef6c2e0fdde31a2c7884a76dcdf885f200a89b0b8"

# Offsets in this release's decompressed Inno Setup solid stream. The DSP
# files are contiguous in release-manifest order, followed by default.json.
# Recheck the layout and hashes together when changing the pinned release.
MANIFEST = slice(27_331_699, 27_363_523)
DSP_START = 32_668_600
DEFAULT_END = 32_706_042

# The solid stream also contains the racing trigger samples and the grip impact waveform.
# Skip the eight padding bytes between the short and long shift samples.
IMPACT_START = 30_827_083
RACING_START = 30_830_043
RACING_SAMPLE_SIZE = 800
RACING_SHA256 = "df730648900f531a0773b82962be1e89b7e0f63093a20d15841a841cd56988fa"


def _racing_samples(data):
    start = RACING_START
    samples = data[start:start+88] + data[start+96:start+712] + data[IMPACT_START:IMPACT_START+96]
    if len(samples) != RACING_SAMPLE_SIZE or hashlib.sha256(samples).hexdigest() != RACING_SHA256:
        raise ValueError("racing sample SHA-256 mismatch")
    return samples


def directory():
    return games.DATA_DIR / "xhaptics" / VERSION


def game_profile(name):
    """Resolve a downloaded profile by ID or accept an explicit JSON path."""
    path = Path(name)
    if not name or name in (".", ".."):
        raise ValueError("specify a game profile name or JSON file")
    if path.name == name and path.suffix != ".json":
        path = directory() / "game_profiles" / (name + ".json")
        if not path.is_file() and name != "default":
            from . import xhaptics_games
            packages = xhaptics_games.catalog()
            if packages:
                return xhaptics_games.select(packages, name).path
            raise ValueError("no game catalog. Run tools/fetch-configs --xhaptics-list")
    if not path.is_file():
        raise ValueError(f"missing game profile {path}. Run tools/fetch-configs --xhaptics for the default")
    return path


def _extract(installer):
    import lzma

    if len(installer) != SIZE or hashlib.sha256(installer).hexdigest() != SHA256:
        raise ValueError(f"expected Flydigi Engine {VERSION} installer (size or SHA-256 mismatch)")

    # zlb marker, LZMA2 dictionary property 28 (64 MiB), then raw data.
    start = installer.index(b"zlb\x1a\x1c") + 5
    decoder = lzma.LZMADecompressor(
        format=lzma.FORMAT_RAW, filters=[dict(id=lzma.FILTER_LZMA2, dict_size=1 << 26)]
    )
    data = decoder.decompress(memoryview(installer)[start:], max_length=DEFAULT_END)
    manifest = json.loads(data[MANIFEST])
    profiles = {}
    offset = DSP_START
    for entry in manifest["files"]:
        name = entry["path"]
        if not (name.startswith("config/x-haptics/dsp_profiles/")
                or name == "config/x-haptics/game_profiles/default.json"):
            continue
        path = Path(name.removeprefix("config/x-haptics/"))
        if path.is_absolute() or ".." in path.parts or path.suffix != ".json" or path in profiles:
            raise ValueError(f"invalid preset path: {name}")
        content = data[offset:offset + entry["bytes"]]
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise ValueError(f"preset SHA-256 mismatch: {path}")
        json.loads(content)
        profiles[path] = content
        offset += len(content)
    if offset != DEFAULT_END or len(profiles) != 23:
        raise ValueError("incomplete xHaptics preset collection")
    profiles[Path("racing/samples.bin")] = _racing_samples(data)
    return profiles


def fetch(installer=None):
    """Validate the entire set before replacing any installed file."""
    with (open(installer, "rb") if installer else urllib.request.urlopen(URL, timeout=90)) as src:
        profiles = _extract(src.read(SIZE + 1))
    dest = directory()
    for path, content in profiles.items():
        games.write_download(dest / path, content)
    return dest
