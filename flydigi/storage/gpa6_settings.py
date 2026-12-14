# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Private manual recovery records for desktop Apex 6 global settings edits."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import uuid

from ..codecs.gpa6 import blocks
from ..domain.settings import GLOBAL_VALUES, GlobalRecovery
from . import packages


def publish_recovery(before: GlobalRecovery) -> Path:
    """Persist the original field and exact RAM 1 bytes separately from profiles."""
    raw = before.data
    decoded = blocks.global_config(raw, before.formats[0])
    blocks.restorable_global(raw, before.setting)
    # The display decoder treats an unknown switch byte like False. Only list
    # restorable values for manual recovery, retaining every byte below.
    settings = {}
    for name, allowed in GLOBAL_VALUES.items():
        _, region = blocks.global_field(name)
        if int.from_bytes(raw[region], "little") in allowed:
            settings[name] = decoded[name]
    content = packages.encode({
        "schema": "openflydigi.apex6.settings-recovery.v1",
        "source": {"uid": before.uid, "device_type": before.device_type,
                   "firmware": before.firmware, "features_raw": before.features_raw,
                   "format_versions": before.formats, "slot": raw[1],
                   "captured_at": datetime.now(timezone.utc).isoformat()},
        "setting": before.setting,
        "settings": settings,
        "global_hex": raw.hex(),
        "global_sha256": hashlib.sha256(raw).hexdigest(),
    })
    root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    directory = root / "openflydigi/apex6/settings-recovery"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / (uuid.uuid4().hex + ".json")
    packages.publish_bytes(path, content)
    if packages.read(path, label="settings recovery") != content:
        raise ValueError(f"Settings recovery copy did not verify at {path}")
    return path
