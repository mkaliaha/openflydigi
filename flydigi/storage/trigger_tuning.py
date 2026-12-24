# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One per-user file shared by Apex 5 clients, independent of controller profiles."""
from __future__ import annotations

import os
from pathlib import Path

from ..domain.trigger_tuning import DEFAULTS, Tuning, document, parse
from . import files

LIMIT = 32768
LABEL = "Apex 5 trigger tuning"


def path() -> Path:
    return Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "flydigi" / "apex5-triggers.json"


def load() -> Tuning:
    try:
        raw = files.read(path(), maximum=LIMIT, label=LABEL)
    except FileNotFoundError:
        return DEFAULTS
    return parse(files.decode(raw, maximum=LIMIT, label=LABEL))


def save(tuning: Tuning, *, expected: Tuning) -> None:
    """Two editors for different controllers can share the same baseline."""
    data = document(tuning)
    parse(data)
    encoded = files.encode(data, maximum=LIMIT, label=LABEL)
    target = path()
    with files.editing(target, label=LABEL):
        if load() != expected:
            raise ValueError("Tuning changed on disk. Reload before editing again.")
        files.write_atomic(target, encoded)
