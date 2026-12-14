# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bounded desktop profile files, including optional separate macro data."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile

from ..codecs.legacy import PROFILE_BYTES
from ..codecs.legacy.macros import MACRO_STORE_SIZES
from . import files

MAX_PROFILE_SIZE = PROFILE_BYTES + max(MACRO_STORE_SIZES)


def load(path: Path | str) -> bytes:
    return files.read(path, maximum=MAX_PROFILE_SIZE, label="profile")


def export(path: Path | str, packed: bytes) -> None:
    """Replace a chosen destination only after all profile bytes are written."""
    target = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".flydigi-profile-", delete=False) as out:
            temporary = out.name
            out.write(packed)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary)
