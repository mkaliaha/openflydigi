# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop observations of device nodes. Selection still requires a unique target."""
from __future__ import annotations

from dataclasses import dataclass

from .. import ds5_session, factory_config, registry
from ..domain.devices import Driver, Operation, driver_for, support
from ..domain.models import CAPABILITIES
from ..drivers import bus
from ..drivers.access import observation


class NodeWatch:
    """Retire vanished nodes between probes. Only discovery can add a device."""

    def __init__(self, entries: list[dict]) -> None:
        self.entries = entries
        self.stamps: dict[str, tuple[int, ...] | None] = {}
        for entry in entries:
            # An owner row keeps Stop available even without a physical node.
            if entry.get("relay_only"):
                continue
            path = entry["path"]
            try:
                self.stamps[path] = bus.node_stamp(path)
            except OSError:
                self.stamps[path] = None

    def removals(self) -> list[dict] | None:
        def present(entry: dict) -> bool:
            if entry.get("relay_only"):
                return True
            path = entry["path"]
            if bus.is_mock(path):
                return path in registry.nodes(entry["kind"])
            try:
                return bus.node_stamp(path) == self.stamps[path]
            except OSError:
                return False

        remaining = [entry for entry in self.entries if present(entry)]
        if len(remaining) == len(self.entries):
            return None
        self.entries = remaining
        return remaining


@dataclass(frozen=True)
class DeviceFacts:
    driver: Driver | None
    supported: bool
    experimental: bool
    configure: bool
    diagnostics: bool
    dock_ready: bool
    owns_session: bool
    capabilities: dict[str, object]


def project(entry: dict) -> DeviceFacts:
    """Describe the model even when a missing identity prevents driving it.

    GPA6 Vader offers its editor and diagnostics only
    after a complete deep probe. A relay owner may still need a Stop action
    while its hardware is unavailable. Neither case grants a write target.
    """
    seen = observation(entry)
    driver = driver_for(seen)
    if driver is Driver.VADER5 and registry.selection_target(entry) is None:
        driver = None
    restricted = driver is Driver.VADER5
    dock_ready = driver is Driver.DOCK and support(seen, Operation.SETTING).available
    caps: dict[str, object] = {}
    # A partial or unsupported GPA6 probe must never inherit legacy f5
    # capabilities just because it has the same product code.
    if seen.kind == registry.KIND_PAD and (seen.dialect == "legacy" or seen.code == "k6" or seen.owns_session):
        caps.update(CAPABILITIES.get(seen.code or "", {}))
        target = ds5_session.relay_target(entry)
        caps.update(target.feedback_capabilities(entry))
        # An exclusive session can hide the SKU. Its full identity still
        # selects the right pages. Only a live probe can authorize writes.
        if seen.owns_session and seen.device_type is None and target.route:
            driver = target.route.driver
        presets = factory_config.FACTORY_LIGHTING.get(seen.device_type, ()) if seen.device_type is not None else ()
        caps["factory_lighting_slots"] = [i for i, preset in enumerate(presets) if preset is not None]
    experimental = restricted or driver is Driver.APEX6 or (seen.code == "k6" and seen.dialect == "gpa6")
    supported = experimental or bool(entry.get("supported"))
    return DeviceFacts(driver, supported=supported, experimental=experimental, configure=restricted,
                       diagnostics=restricted, dock_ready=dock_ready, owns_session=seen.owns_session,
                       capabilities=caps)
