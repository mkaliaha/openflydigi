#!/usr/bin/python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exercise a staged runtime from a private home, outside the source tree."""
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

stage = Path(sys.argv[1])
tree = stage / "usr/libexec/openflydigi"
commands = stage / "usr/bin"
sys.path.insert(0, str(tree))
assert Path.cwd() == Path.home() and Path.cwd().is_relative_to(stage)
assert json.loads(Path(os.environ["FLYDIGI_MOCK_BUS"]).read_text())["hide_real"] is True

from flydigi import xhaptics_desktop
from flydigi.cli import settings
from flydigi.cli.common import Context
from flydigi.codecs import panel
from flydigi.host import commands as inventory


def run(*args, expected=0):
    proc = subprocess.run(args, text=True, capture_output=True, timeout=15)
    assert proc.returncode == expected, (args, proc.returncode, proc.stderr)
    return proc.stdout


def setting(*args):
    # The mock controller lives in this interpreter across successive requests.
    context = Context(StringIO(), StringIO(), StringIO())
    assert settings.main(["--device", "mock:pad0", *args], context) == 0, context.stderr.getvalue()
    return context.stdout.getvalue()


assert tree in Path(settings.__file__).parents
assert not list((tree / "flydigi").rglob("*uhid*.py"))
assert "uhid" not in (tree / "udev/72-flydigi-apex5.rules").read_text()
assert set(p.name for p in commands.iterdir()) == {*inventory.INSTALLED, "openflydigi"}
assert set(p.name for p in (tree / "tools").iterdir()) == {*inventory.SCRIPTS, inventory.SERVICE, inventory.PRIVILEGED}
for item in inventory.COMMANDS:
    wrapper, tool = commands / item.installed, tree / "tools" / item.script
    assert os.access(wrapper, os.X_OK) and os.access(tool, os.X_OK)
    flags = "-I -S -B " if item.script in inventory.ISOLATED else ""
    expected = f'exec /usr/bin/python3 {flags}/usr/libexec/openflydigi/tools/{item.script} "$@"'
    assert expected in wrapper.read_text().splitlines()
    if item.script == "flydigi-run":
        run(tool, "Stage smoke", "--", sys.executable, "-c", "raise SystemExit(17)", expected=17)
    else:
        assert "usage:" in run(tool, "--help").lower(), item.script

assert "15 min" in setting("show")
assert "30 min" in setting("sleep", "30")
assert "30 min" in setting("show")
frame = Path("black.bin")
frame.write_bytes(panel.encode_frame(bytes(160 * 80 * 3)))
assert "1 frame" in run(tree / "tools/flydigi-screen", "check", frame)
assert xhaptics_desktop.RENDERER.samefile(commands / "xhaptics-render")
run(xhaptics_desktop.RENDERER, "-h")

# Simulate the AppDir entry point with the stage interpreter. No host action
# may run for help, an internal name or an unknown command.
image = stage / "AppRun"
(commands / "python3").symlink_to(sys.executable)
(tree / "commands").write_text(inventory.appimage_commands())
# Only valid operations may reach this stub. Simulate a cancelled prompt
# and verify that the temporary AppImage contains only the requested files.
stub = Path.cwd() / "pkexec"
stub.write_text("""#!/usr/bin/python3 -ISB
import os
from pathlib import Path
import socket
import sys
assert os.geteuid() != 0
assert sys.argv[1:5] == ["/usr/bin/python3", "-I", "-S", "-B"]
path, action = sys.argv[5:]
script = Path(path)
assert script.name == "privileged.py" and script.is_file()
root = script.parents[1]
if os.environ.get("APPDIR"):
    files = {"tools/privileged.py"}
    if action == "install-rules":
        files.add("udev/72-flydigi-apex5.rules")
    assert {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()} == files
if action in ("attach", "attach-mask"):
    assert socket.socket(fileno=0).type == socket.SOCK_SEQPACKET
else:
    assert action == "install-rules"
with (Path.cwd() / "requests").open("a") as out:
    print(action, file=out)
sys.exit(126)
""")
stub.chmod(0o755)
Path("dirname").symlink_to(shutil.which("dirname"))
os.environ["PATH"] = os.pathsep.join((str(Path.cwd()), str(commands)))

assert run(image, "--help").splitlines()[1:] == list(inventory.INSTALLED)
(tree / "desktop.py").write_text("import sys\nprint(sys.argv[1:])\n")
assert run(image).strip() == "[]"
assert run(image, "--login-tray").strip() == "['--login-tray']"
assert "StagePad" in run(image, "flydigi-devices", "list")
assert "usage:" in run(image, "openflydigi-fetch-configs", "--help").lower()
requests = []
for command in inventory.RELAYS:
    for launcher in ((tree / "tools" / command,), (image, command)):
        help_text = run(*launcher, "--help")
        assert "--experimental-apex6" in help_text and "--motors" in help_text
        assert "--stay-root" not in help_text
        proc = subprocess.run([*launcher, "--hide-physical"], text=True, capture_output=True, timeout=15)
        assert proc.returncode == 2 and "--hide-physical requires --device" in proc.stderr, proc
        assert not proc.stdout, proc
        run(*launcher, "--device", "MissingPad", expected=1)
        run(*launcher, "--motors", "--device", "uid:" + "ab" * 13, expected=126)
        run(*launcher, "--hide-physical", "--device", "uid:" + "ab" * 13, expected=126)
        requests.extend(["attach", "attach-mask"])
run(image, "apex5-setup", "install-rules", expected=126)
assert Path("requests").read_text().splitlines() == [*requests, "install-rules"]
run(image, "xhaptics-render", "-h")
for command in ("fetch-configs", inventory.SERVICE, inventory.PRIVILEGED, "../tools/flydigi-devices"):
    run(image, command, "--help", expected=2)
print("Staged launchers, simulated writes, offline image, renderer and AppDir dispatch passed")
