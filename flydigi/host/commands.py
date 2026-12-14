# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One source inventory for native packages, AppImages and the private host runtime."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    script: str
    adapter: str
    host: bool = False
    public_name: str | None = None

    @property
    def installed(self) -> str:
        return self.public_name or self.script


COMMANDS = (
    Command("apex5-setup", "setup"),
    Command("flydigi-apex6", "apex6", host=True),
    Command("flydigi-auto", "auto"),
    Command("flydigi-charger", "charger"),
    Command("flydigi-devices", "devices"),
    Command("flydigi-ds5", "ds5"),
    Command("flydigi-ds5-usbip", "ds5_usbip"),
    Command("flydigi-dsx", "dsx", host=True),
    Command("flydigi-forza", "forza", host=True),
    Command("flydigi-haptics", "haptics"),
    Command("flydigi-mapping", "mapping"),
    Command("flydigi-monitor", "monitor", host=True),
    Command("flydigi-run", "run"),
    Command("flydigi-screen", "screen"),
    Command("flydigi-settings", "settings"),
    Command("flydigi-vader5", "vader5"),
    Command("flydigid", "daemon", host=True),
    Command("fetch-configs", "fetch_configs", public_name="openflydigi-fetch-configs"),
    Command("xhaptics-profiles", "xhaptics_profiles"),
)

SERVICE = "openflydigi-host"
SCRIPTS = tuple(item.script for item in COMMANDS)
HOST_SCRIPTS = (SERVICE, *(item.script for item in COMMANDS if item.host))
