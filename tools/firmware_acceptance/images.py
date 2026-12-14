# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exact main-chip images for the routines and memory layouts used here."""

from dataclasses import dataclass
import hashlib
from pathlib import Path


@dataclass(frozen=True)
class Image:
    name: str
    size: int
    sha256: str

    def read(self, path: Path) -> bytes:
        if not path.is_file():
            raise ValueError(f"Missing firmware file: {path}")
        with path.open("rb") as stream:
            data = stream.read(self.size + 1)
        if len(data) != self.size or hashlib.sha256(data).hexdigest() != self.sha256:
            raise ValueError(f"Unexpected image at {path}, expected SHA-256 {self.sha256}")
        return data


LEGACY = Image("f5-7154.bin", 114188, "3b81a4ad188da14afd97384dae24f5bbd1e1434468a850ec5555eaf1fa3c637d")
VADER = Image("f5-7228.bin", 218504, "16f5c6e953fa14758bc337e9f61c5ecad75dd7a01918b7a72a66763d82a542db")
APEX5 = Image("k5-7045.bin", 127284, "30043f6ccf2cc2c5796dde2a958bbcb9b5ffb3774b8d8e45720b5654b29f2446")
APEX = Image("k6-9086.bin", 211200, "df4bd2c0f9968f6368ee043b67dd974449d1b76a2be04ec108bb9b73e07d050c")

# The launcher checks the candidate's completion record against this inventory.
IMAGES = (LEGACY, VADER, APEX5, APEX)
DIGESTS = {image.name: image.sha256 for image in IMAGES}
