#!/usr/bin/python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Stage the native Linux layout in a package buildroot from a source archive."""
import argparse
import os
from pathlib import Path
import shutil
import sys

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
from flydigi.host import templates
from flydigi.host import commands as inventory


def stage(dest, *, renderer_source=None):
    if dest == Path("/"):
        raise ValueError("specify a staging directory")
    runtime = templates.PACKAGE_ROOT
    tree = dest / runtime.relative_to("/")
    commands = dest / "usr/bin"
    commands.mkdir(parents=True, exist_ok=True)
    for name in ("tools", "bin", "udev"):
        (tree / name).mkdir(parents=True)
    for name in ("flydigi", "gui"):
        for path in (SOURCE / name).rglob("*"):
            if path.suffix in (".py", ".qml"):
                target = tree / path.relative_to(SOURCE)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)

    def write(path, content, mode=0o644):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(mode)

    for name in (*inventory.SCRIPTS, inventory.SERVICE):
        shutil.copyfile(SOURCE / "tools" / name, tree / "tools" / name)
        (tree / "tools" / name).chmod(0o755)
    shutil.copyfile(SOURCE / "tools" / inventory.PRIVILEGED, tree / "tools" / inventory.PRIVILEGED)
    for command in inventory.COMMANDS:
        flags = "-I -S -B " if command.script in inventory.ISOLATED else ""
        write(commands / command.installed,
              f'#!/bin/sh\nexec /usr/bin/python3 {flags}{runtime}/tools/{command.script} "$@"\n', 0o755)
    write(dest / templates.PACKAGE_LAUNCHER.lstrip("/"),
          f'#!/bin/sh\ncd {runtime} || exit 1\nexec /usr/bin/python3 -m gui "$@"\n', 0o755)
    renderer = Path("bin") / inventory.RENDERER
    shutil.copyfile(renderer_source or SOURCE / renderer, tree / renderer)
    (tree / renderer).chmod(0o755)
    (commands / inventory.RENDERER).symlink_to(os.path.relpath(runtime / renderer, "/usr/bin"))

    rules = Path("/usr/lib/udev/rules.d") / templates.RULES_NAME
    write(dest / rules.relative_to("/"), (SOURCE / "udev" / templates.RULES_NAME).read_text())
    (tree / "udev" / templates.RULES_NAME).symlink_to(os.path.relpath(rules, runtime / "udev"))
    write(dest / templates.PACKAGE_DESKTOP.lstrip("/"), templates.desktop_text(templates.PACKAGE_LAUNCHER))
    python = "/usr/bin/python3"
    helper = runtime / "tools" / inventory.SERVICE
    detector = dest / templates.PACKAGE_UNIT.relative_to("/")
    write(detector, templates.unit_text(python, runtime / "tools" / inventory.DAEMON))
    write(detector.with_name(templates.HELPER_SERVICE), templates.helper_unit_text(python, helper))
    write(dest / "usr/share/dbus-1/services" / templates.ACTIVATION_NAME, templates.activation_text(python, helper))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destdir", type=Path)
    parser.add_argument("--renderer", type=Path, help="use a separately built xhaptics-render")
    args = parser.parse_args()
    stage(args.destdir.resolve(), renderer_source=args.renderer)
