# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Run the privileged source tool outside the user's temporary FUSE mount."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))  # The host interpreter runs with -I.
from flydigi.host.commands import HOST_ACTIONS

action, *args = sys.argv[1:]
tool = HOST_ACTIONS.get(action)
if tool is None:
    sys.exit("Unknown host action")

# The relay can drop privileges and outlive the GUI. The host interpreter
# and this private directory remain available until the relay has exited.
with tempfile.TemporaryDirectory(prefix="openflydigi-host-") as directory:
    work = Path(directory)
    shutil.copytree(root / "flydigi", work / "flydigi")
    shutil.copytree(root / "udev", work / "udev")
    (work / "tools").mkdir()
    script = work / "tools" / tool
    shutil.copyfile(root / "tools" / tool, script)
    raise SystemExit(subprocess.call(["pkexec", sys.executable, "-IB", str(script), *args]))
