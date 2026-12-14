# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Observed identity, operation eligibility and stable queued device targets."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from . import models
from .selectors import is_hex


class Driver(Enum):
    LEGACY = "legacy"
    APEX6 = "apex6"
    VADER5 = "vader5-gpa6"
    DOCK = "cd2"


class OperationCancelled(RuntimeError):
    """The owner retired before the first active mutation was dispatched."""


class Operation(Enum):
    INSPECT = "inspect"
    SETTING = "setting"
    EDIT = "edit"
    SAVE = "save"
    SWITCH = "switch"
    RESTORE = "restore"
    RELAY = "relay"
    LIVE = "live"
    SCREEN = "screen"
    STOP = "stop-existing-session"


class Probe(Enum):
    OBSERVED = "observed"
    MISSING = "missing"
    BUSY = "busy"
    MALFORMED = "malformed"
    UNSUPPORTED = "unsupported"


class Availability(Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    VERIFY = "requires verification"


@dataclass(frozen=True)
class Support:
    state: Availability
    reason: str = ""

    @property
    def available(self) -> bool:
        return self.state is Availability.AVAILABLE


@dataclass(frozen=True)
class Observation:
    kind: str
    path: str
    uid: str | None = None
    code: str | None = None
    device_type: int | None = None
    native: bool = False
    firmware: str | None = None
    connection: str | None = None
    features: int | None = None
    versions: tuple[int, int, int] | None = None
    report_layout: tuple[int, int, tuple[int, ...]] | None = None
    probe: Probe = Probe.OBSERVED
    error: str = ""
    owns_session: bool = False


@dataclass(frozen=True)
class ResolvedTarget:
    observation: Observation
    driver: Driver
    uid: str

    @property
    def selector(self) -> str:
        return "uid:" + self.uid


@dataclass(frozen=True)
class RecoveryPort:
    """Explicit serial recovery never carries controller identity."""
    path: str


@dataclass(frozen=True)
class VaderBuild:
    """Evidence in docs/research/vader5.md and tests/test_vader5.py."""
    device_type: int = 130
    firmware: int = 0x7228
    features: int = 0x27
    versions: tuple[int, int, int] = (22, 110, 10)

    def matches(self, sku: int | None, firmware: str | None, flags: int | None) -> bool:
        return (sku == self.device_type and firmware == firmware_name(self.firmware)
                and flags == self.features)


VADER = VaderBuild()


def firmware_name(value: int) -> str:
    return ".".join(str((value >> shift) & 15) for shift in (12, 8, 4, 0))


def valid_uid(uid: str | None, driver: Driver) -> bool:
    size = 32 if driver in (Driver.APEX6, Driver.VADER5) else 2 * models.UID_LEN
    return (isinstance(uid, str) and len(uid) == size and uid == uid.lower() and is_hex(uid)
            and int(uid, 16) != 0 and (driver != Driver.VADER5 or uid.endswith("000000")))


def driver_for(obs: Observation, build: VaderBuild = VADER) -> Driver | None:
    if obs.kind == "dock":
        return Driver.DOCK if not obs.native and obs.device_type in models.DOCK_TYPES else None
    if obs.kind != "pad" or obs.device_type is None or obs.code != models.code_for(obs.device_type):
        return None
    if obs.native:
        if obs.code == "k6":
            return Driver.APEX6
        if obs.code == "f5" and build.matches(obs.device_type, obs.firmware, obs.features):
            return Driver.VADER5
    elif obs.code in models.SUPPORTED and not models.firmware_error(
            dict(code=obs.code, firmware=obs.firmware, native=False)):
        return Driver.LEGACY
    return None


def support(obs: Observation, operation: Operation, build: VaderBuild = VADER) -> Support:
    """Advisory on discovery. Call again on freshly verified observations."""
    yes = Support(Availability.AVAILABLE)
    no, verify = Availability.UNAVAILABLE, Availability.VERIFY
    if not isinstance(operation, Operation):
        return Support(no, "Unknown operation")
    if operation is Operation.STOP:
        if obs.owns_session and (valid_uid(obs.uid, Driver.LEGACY)
                                 or valid_uid(obs.uid, Driver.APEX6)):
            return yes
        return Support(no, "No owned session for this identity")
    if operation is Operation.INSPECT:
        return yes  # Includes diagnostics for incomplete observations.
    if obs.owns_session:
        return Support(no, "Only the running relay is available for this identity")
    if obs.probe is not Probe.OBSERVED:
        return Support(no, obs.error or obs.probe.value)
    driver = driver_for(obs, build)
    if driver is None:
        return Support(no, obs.error or "Unqualified model, firmware or protocol")
    if operation in (Operation.LIVE, Operation.RELAY):
        if driver is Driver.APEX6:
            if obs.features is None:
                return Support(verify, "Check actuator flags")
            if not obs.features & 0x90:
                return Support(no, "No haptic grip or trigger")
        elif driver is not Driver.LEGACY or obs.code != "k5":
            return Support(no, "No compatible live feedback driver")
    if operation is Operation.SCREEN:
        if driver is Driver.APEX6:
            if obs.features is None:
                return Support(verify, "Check screen flag")
            if not obs.features & 8:
                return Support(no, "No screen reported")
        elif driver is not Driver.LEGACY or not models.can(obs.code or "", "screen"):
            return Support(no, "No supported screen")
        if not obs.connection:
            return Support(verify, "Check USB connection")
        if obs.connection != "wired":
            return Support(no, "Connect the controller by cable")
    if driver is Driver.DOCK and operation not in (Operation.SETTING, Operation.EDIT):
        return Support(no, "A dock has no controller profiles")
    if not obs.uid:
        return Support(verify, "Read the full identity")
    if not valid_uid(obs.uid, driver):
        return Support(no, "Invalid device identity")
    if driver is Driver.VADER5:
        if obs.versions is None:
            return Support(verify, "Verify Vader configuration versions")
        if obs.versions != build.versions:
            return Support(no, "Unsupported Vader configuration versions")
    if driver is Driver.APEX6 and operation in (Operation.SETTING, Operation.EDIT,
                                              Operation.SAVE, Operation.RESTORE):
        if obs.versions is None:
            return Support(verify, "Read Apex configuration versions")
        if obs.versions[0] not in (22, 25):
            return Support(no, "Unsupported global settings format")
        if operation is not Operation.SETTING and obs.versions[1] not in (18, 19, 110):
            return Support(no, "Unsupported mapping format")
    return yes
