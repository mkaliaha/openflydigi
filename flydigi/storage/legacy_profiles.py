# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bounded desktop profile files, including optional separate macro data."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile

from ..codecs.legacy import PROFILE_BYTES
from ..codecs.legacy.macros import MACRO_STORE_SIZES

MAX_PROFILE_SIZE = PROFILE_BYTES + max(MACRO_STORE_SIZES)


def load(path: Path | str) -> bytes:
    # A FIFO selected in a file dialog must not block worker shutdown.
    def open_regular(name: str, flags: int) -> int:
        return os.open(name, flags | os.O_NONBLOCK)

    with open(path, "rb", opener=open_regular) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Select a regular profile file.")
        data = stream.read(MAX_PROFILE_SIZE + 1)
    if len(data) > MAX_PROFILE_SIZE:
        raise ValueError(f"Profile exceeds the {MAX_PROFILE_SIZE} byte limit.")
    return data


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
