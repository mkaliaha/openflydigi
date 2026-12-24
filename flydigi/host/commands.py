# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One source inventory for native packages, AppImages and the private host runtime."""
from __future__ import annotations

from dataclasses import dataclass


SETUP = "apex5-setup"
RELAY = "flydigi-ds5"
RELAY_ALIAS = "flydigi-ds5-usbip"
RELAYS = (RELAY, RELAY_ALIAS)
SERVICE = "openflydigi-host"
DAEMON = "flydigid"
APEX6 = "flydigi-apex6"
MONITOR = "flydigi-monitor"
FORZA = "flydigi-forza"
DSX = "flydigi-dsx"
RENDERER = "xhaptics-render"
VOICE_LIB = "libonnxruntime.so.1"


@dataclass(frozen=True)
class Command:
    script: str
    adapter: str
    # Other tools launched by this command, including its managed engines.
    requires: tuple[str, ...] = ()
    public_name: str | None = None

    @property
    def installed(self) -> str:
        return self.public_name or self.script


COMMANDS = (
    Command(SETUP, "setup"),
    Command(APEX6, "apex6"),
    Command("flydigi-auto", "auto"),
    Command("flydigi-charger", "charger"),
    Command("flydigi-devices", "devices"),
    Command(RELAY, "ds5_usbip"),
    Command(RELAY_ALIAS, "ds5_usbip", requires=(RELAY,)),
    Command(DSX, "dsx"),
    Command(FORZA, "forza"),
    Command("flydigi-haptics", "haptics"),
    Command("flydigi-mapping", "mapping"),
    Command(MONITOR, "monitor"),
    Command("flydigi-run", "run"),
    Command("flydigi-screen", "screen"),
    Command("flydigi-settings", "settings"),
    Command("flydigi-vader5", "vader5"),
    Command(DAEMON, "daemon", requires=(APEX6, MONITOR, FORZA, DSX)),
    Command("fetch-configs", "fetch_configs", public_name="openflydigi-fetch-configs"),
    Command("xhaptics-profiles", "xhaptics_profiles"),
)

SCRIPTS = tuple(item.script for item in COMMANDS)
INSTALLED = tuple(item.installed for item in COMMANDS) + (RENDERER,)
PRIVILEGED = "privileged.py"
ISOLATED = (SETUP, *RELAYS)
RULE_ACTIONS = ("install-rules", "remove-rules", "use-packaged-rules")


def dependencies(*roots: str) -> tuple[str, ...]:
    """Collect private scripts in manifest order. Reject missing launch targets."""
    by_name = {item.script: item for item in COMMANDS}
    needed = set()
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name not in needed:
            needed.add(name)
            pending.extend(by_name[name].requires)
    return tuple(name for name in SCRIPTS if name in needed)


# Only game detection and the bus service belong in the per-user runtime.
# Its renderer and speech library are optional when building from source.
HOST_SCRIPTS = (SERVICE, *dependencies(DAEMON))


def appimage_commands() -> str:
    """Installed name, execution mode and file, one row per public command."""
    rows = [f"{item.installed} {'relay' if item.script in RELAYS else 'python'} {item.script}"
            for item in COMMANDS]
    return "\n".join([*rows, f"{RENDERER} binary {RENDERER}"]) + "\n"
