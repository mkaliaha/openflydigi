# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exercise actual user launchers even in root-owned CI containers."""
import os
import subprocess
import sys
import tempfile


def drop_root() -> None:
    if os.geteuid() == 0:
        os.setgroups([])
        os.setgid(65534)
        os.setuid(65534)


if __name__ == "__main__":
    drop_root()
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(HOME=home, GOFLAGS="-buildvcs=false")
        sys.exit(subprocess.call(sys.argv[1:]))
