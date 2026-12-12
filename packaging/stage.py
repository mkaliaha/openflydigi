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
from flydigi import setup

COMMANDS = (
    "apex5-setup", "flydigi-apex6", "flydigi-auto", "flydigi-charger",
    "flydigi-devices", "flydigi-ds5", "flydigi-ds5-usbip", "flydigi-dsx",
    "flydigi-forza", "flydigi-haptics", "flydigi-mapping", "flydigi-monitor",
    "flydigi-run", "flydigi-screen", "flydigi-settings", "flydigi-vader5", "flydigid",
    "fetch-configs", "xhaptics-profiles",
)


def stage(dest):
    if dest == Path("/"):
        raise ValueError("specify a staging directory")
    runtime = setup.PACKAGE_ROOT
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

    for name in (*COMMANDS, "openflydigi-host"):
        shutil.copyfile(SOURCE / "tools" / name, tree / "tools" / name)
        (tree / "tools" / name).chmod(0o755)
    for name in COMMANDS:
        public = "openflydigi-fetch-configs" if name == "fetch-configs" else name
        write(commands / public, f'#!/bin/sh\nexec /usr/bin/python3 {runtime}/tools/{name} "$@"\n', 0o755)
    write(commands / "openflydigi",
          f'#!/bin/sh\ncd {runtime} || exit 1\nexec /usr/bin/python3 -m gui "$@"\n', 0o755)
    shutil.copyfile(SOURCE / "bin/xhaptics-render", tree / "bin/xhaptics-render")
    (tree / "bin/xhaptics-render").chmod(0o755)
    (commands / "xhaptics-render").symlink_to(os.path.relpath(runtime / "bin/xhaptics-render", "/usr/bin"))

    rules = Path("/usr/lib/udev/rules.d") / setup.RULES_NAME
    write(dest / rules.relative_to("/"), Path(setup.RULES_SOURCE).read_text())
    (tree / "udev" / setup.RULES_NAME).symlink_to(os.path.relpath(rules, runtime / "udev"))
    write(dest / setup.PACKAGE_DESKTOP.lstrip("/"), setup.desktop_text("/usr/bin/openflydigi"))
    python = "/usr/bin/python3"
    helper = runtime / "tools/openflydigi-host"
    units = dest / "usr/lib/systemd/user"
    write(units / setup.SERVICE, setup.unit_text(python, runtime / "tools/flydigid"))
    write(units / setup.HELPER_SERVICE, setup.helper_unit_text(python, helper))
    write(dest / "usr/share/dbus-1/services" / setup.ACTIVATION.name, setup.activation_text(python, helper))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destdir", type=Path)
    stage(parser.parse_args().destdir.resolve())
