#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Check backend imports and packaged help on the minimum interpreter without Qt."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from unprivileged import drop_root

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    drop_root()
    with tempfile.TemporaryDirectory() as home:
        bus = Path(home, "bus.json")
        bus.write_text('{"hide_real":true,"devices":[]}')
        os.environ.update(HOME=home, XDG_CONFIG_HOME=home, XDG_DATA_HOME=home,
                          XDG_RUNTIME_DIR=home, FLYDIGI_MOCK_BUS=str(bus))
        from flydigi import profile_write, registry  # noqa: F401
        from flydigi.drivers import apex_profiles, vader5  # noqa: F401
        from flydigi.storage import apex6, vader5_library  # noqa: F401

        from flydigi.host.commands import SCRIPTS

        for name in SCRIPTS:
            if name == "flydigi-run":  # Steam wrapper consumes the literal game name.
                continue
            print(name, flush=True)
            subprocess.run([sys.executable, "-B", ROOT / "tools" / name, "--help"],
                           cwd=home, stdout=subprocess.DEVNULL, check=True, timeout=15)


if __name__ == "__main__":
    main()
