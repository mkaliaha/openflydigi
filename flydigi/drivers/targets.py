# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bind operation eligibility to evidence collected on the claimed handle."""
from __future__ import annotations

from typing import Any

from .. import device, identity
from ..domain.devices import Driver, Observation, Operation, ResolvedTarget, driver_for, support, valid_uid


def layout(ctrl: Any) -> tuple[int, int, tuple[int, ...]] | None:
    report = getattr(ctrl, "report_layout", None)
    if report is not None:
        return report.output_id, report.output_size, tuple(report.input_ids)
    if getattr(ctrl, "unnumbered_legacy", False):
        return 0, device.PACKET_LEN, (4,)
    return None


def resolve_target(obs: Observation, operation: Operation) -> ResolvedTarget:
    """Bind the whole verified identity. Diagnostics can use the observation directly."""
    decision = support(obs, operation)
    driver = driver_for(obs)
    if not decision.available:
        raise identity.WrongDevice(decision.reason)
    if driver is None or obs.uid is None or not valid_uid(obs.uid, driver):
        raise identity.WrongDevice("No verified device identity")
    return ResolvedTarget(obs, driver, obs.uid)


def verified_target(ctrl: Any, found: dict, uid: str, *, driver: Driver, expected_uid: str,
                    operation: Operation, versions: tuple[int, int, int] | None = None) -> ResolvedTarget:
    """Apply the same checks to a standalone probe or an already qualified profile reader."""
    kind = "dock" if driver is Driver.DOCK else "pad"
    if uid != expected_uid:
        raise identity.WrongDevice("Selected controller UUID changed while opening")
    info = found if driver is Driver.DOCK else found.get("info", {})
    obs = Observation(
        kind, getattr(ctrl, "path", ""), uid=uid, code=found.get("code"),
        device_type=found["device_type"], dialect=found.get("dialect", "legacy"),
        firmware=found.get("firmware"), connection=info.get("connect_type"),
        features=info.get("features_raw"), versions=versions, report_layout=layout(ctrl),
        usb_product=info.get("usb_product"),
    )
    target = resolve_target(obs, operation)
    if target.driver is not driver:
        raise identity.WrongDevice("Selected device protocol changed")
    return target
