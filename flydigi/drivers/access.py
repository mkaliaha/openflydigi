# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Verify operation-specific evidence on a claimed handle, without reopening it."""
from __future__ import annotations

from typing import Any, ContextManager, Protocol

from .. import charger, device, gpa6, identity
from . import vader5
from ..domain.devices import (
    Driver, Observation, Operation, Probe, ResolvedTarget, driver_for, support, valid_uid,
)


class Handle(Protocol):
    def claim(self, timeout: float = ...) -> ContextManager[Any]: ...


def layout(ctrl: Any) -> tuple[int, int, tuple[int, ...]] | None:
    report = getattr(ctrl, "report_layout", None)
    if report is not None:
        return report.output_id, report.output_size, tuple(report.input_ids)
    if getattr(ctrl, "unnumbered_legacy", False):
        return 0, device.PACKET_LEN, (4,)
    return None


def observation(entry: dict) -> Observation:
    """Freeze discovery evidence. Never pass the mutable registry row into a job."""
    info = entry.get("info") or {}
    flags = info.get("features_raw")
    if flags is None and "features" in entry:
        flags = sum(1 << bit for bit, name in enumerate(gpa6.FEATURES)
                    if entry["features"].get(name))
    versions = entry.get("format_versions")
    report = entry.get("report_layout")
    return Observation(
        kind=entry["kind"], path=entry["path"], uid=entry.get("uid"),
        code=entry.get("code"), device_type=entry.get("device_type"),
        native=entry.get("dialect") == "gpa6", firmware=entry.get("firmware"),
        connection=entry.get("connect_type"), features=flags,
        versions=None if versions is None else tuple(versions),
        report_layout=None if report is None else (report[0], report[1], tuple(report[2])),
        error=entry.get("error") or "", owns_session=bool(entry.get("relay_only")),
        probe=Probe(entry.get("probe", "unsupported" if entry.get("error") else "observed")),
    )


def resolve_target(obs: Observation, operation: Operation) -> ResolvedTarget:
    """Bind the whole verified identity. Diagnostics can use the observation directly."""
    decision = support(obs, operation)
    driver = driver_for(obs)
    if not decision.available:
        raise identity.WrongDevice(decision.reason)
    if driver is None or obs.uid is None or not valid_uid(obs.uid, driver):
        raise identity.WrongDevice("No verified device identity")
    return ResolvedTarget(obs, driver, obs.uid)


def verify_legacy(ctrl: Any, *, kind: str = "pad", capability: str | None = None,
                  expected_uid: str | None = None) -> dict:
    """Keep the caller's full diagnostic result while validating a legacy identity."""
    if kind == "dock":
        found = charger.require(ctrl)
        uid = charger.read_uid(ctrl)
    elif kind == "pad":
        found = (identity.require(ctrl) if capability is None else
                 identity.require_capability(ctrl, capability))
        if found["native"] or getattr(ctrl, "dialect", None) == "gpa6":
            raise identity.WrongDevice("Expected a legacy controller")
        uid = identity.read_uid(ctrl)
    else:
        raise ValueError(f"Unknown device kind {kind!r}")
    if not valid_uid(uid, Driver.LEGACY):
        raise device.DeviceNotFound("Selected legacy device did not report a full UID")
    if expected_uid is not None and uid != expected_uid:
        noun = "charging dock" if kind == "dock" else "controller"
        raise device.DeviceNotFound(f"Selected {noun} UID changed")
    return dict(found, uid=uid)


def verified_legacy_target(ctrl: Any, found: dict, operation: Operation) -> ResolvedTarget:
    """Bind the result of verify_legacy without another exchange under the claim."""
    return resolve_target(Observation(
        "pad", ctrl.path, uid=found["uid"], code=found["code"],
        device_type=found["device_type"], firmware=found["firmware"],
        connection=found["info"].get("connect_type"), report_layout=layout(ctrl),
    ), operation)


def verify_handle(ctrl: Any, *, expected_uid: str, driver: Driver,
                  operation: Operation) -> ResolvedTarget:
    """Caller holds the claim until all effects, verification and cleanup finish."""
    if not valid_uid(expected_uid, driver):
        raise identity.WrongDevice("Expected a full device identity")
    kind = "dock" if driver is Driver.DOCK else "pad"
    versions = None
    if driver in (Driver.LEGACY, Driver.DOCK):
        found = verify_legacy(ctrl, kind=kind, expected_uid=expected_uid)
        if driver is Driver.LEGACY:
            return verified_legacy_target(ctrl, found, operation)
        uid = found["uid"]
    elif driver is Driver.VADER5:
        # The restricted reader alone can use native framing on a shared 2401.
        found, _, uid, versions = vader5.identify_reader(ctrl)
    elif driver is Driver.APEX6:
        found = identity.require(ctrl, "k6")
        if not found["native"]:
            raise identity.WrongDevice("Apex 6 requires native framing")
        protocol = gpa6.Protocol(ctrl)
        uid = protocol.uid()
        if operation in (Operation.SETTING, Operation.EDIT, Operation.SAVE, Operation.RESTORE):
            versions = protocol.versions()
    else:
        raise identity.WrongDevice("Unknown driver")
    if uid != expected_uid:
        raise identity.WrongDevice("Selected controller UUID changed while opening")
    info = found.get("info", {})
    obs = Observation(
        kind, getattr(ctrl, "path", ""), uid=uid, code=found.get("code"),
        device_type=found["device_type"], native=found.get("native", False),
        firmware=found.get("firmware"), connection=info.get("connect_type"),
        features=info.get("features_raw"), versions=versions, report_layout=layout(ctrl),
    )
    target = resolve_target(obs, operation)
    if target.driver is not driver:
        raise identity.WrongDevice("Selected device protocol changed")
    return target


def identify_pad(ctrl: Any, *codes: str, expected_uid: str | None) -> ResolvedTarget:
    """Identify a normal pad connection. Native Vader uses its restricted driver."""
    found = identity.require(ctrl, *codes)
    native = getattr(ctrl, "dialect", None) == "gpa6"
    if (found["code"] == "k6") != native or found["native"] != native:
        raise identity.WrongDevice("Controller identity and protocol do not match")
    uid = identity.read_uid(ctrl)
    if expected_uid is not None and uid != expected_uid:
        raise identity.WrongDevice("Selected controller UUID changed while opening")
    info = found["info"]
    obs = Observation(
        "pad", ctrl.path, uid=uid, code=found["code"], device_type=found["device_type"],
        native=native, firmware=found["firmware"], connection=info.get("connect_type"),
        features=info.get("features_raw"), report_layout=layout(ctrl),
    )
    return resolve_target(obs, Operation.INSPECT)
