# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Observed identity, operation eligibility and stable queued device targets."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from . import builds, models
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


# Selecting a slot can flush the outgoing profile, including global settings.
APEX_FORMAT_OPERATIONS = frozenset({
    Operation.SETTING, Operation.EDIT, Operation.SAVE, Operation.SWITCH, Operation.RESTORE,
})


LEGACY_FEEDBACK_CAPABILITY = "adaptive_triggers"


def feedback_driver(code: str | None) -> Driver | None:
    """Choose a candidate feedback path. Only support() can authorize it.

    The legacy implementation needs force triggers (81/82). The GPA6
    implementation streams waveforms. Ordinary trigger vibration qualifies
    for neither implementation. Keep untested models out of both routes.
    """
    if code == "k5" and models.can(code, LEGACY_FEEDBACK_CAPABILITY):
        return Driver.LEGACY
    if code == "k6":
        return Driver.APEX6
    return None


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


def valid_uid(uid: str | None, driver: Driver) -> bool:
    size = 32 if driver in (Driver.APEX6, Driver.VADER5) else 2 * models.UID_LEN
    return (isinstance(uid, str) and len(uid) == size and uid == uid.lower() and is_hex(uid)
            and int(uid, 16) != 0 and (driver != Driver.VADER5 or uid.endswith("000000")))


def driver_for(obs: Observation) -> Driver | None:
    if obs.kind == "dock":
        return Driver.DOCK if not obs.native and obs.device_type in models.DOCK_TYPES else None
    if obs.kind != "pad" or obs.device_type is None or obs.code != models.code_for(obs.device_type):
        return None
    if obs.native:
        if obs.code == "k6":
            return Driver.APEX6
        if obs.code == "f5" and builds.vader_for(obs.device_type, obs.firmware, obs.features):
            return Driver.VADER5
    elif obs.code in models.SUPPORTED and not models.firmware_error(
            dict(code=obs.code, firmware=obs.firmware, native=False)):
        return Driver.LEGACY
    return None


def support(obs: Observation, operation: Operation) -> Support:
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
    driver = driver_for(obs)
    if driver is None:
        return Support(no, obs.error or "Unqualified model, firmware or protocol")
    if operation in (Operation.LIVE, Operation.RELAY):
        if feedback_driver(obs.code) is not driver:
            model = models.PRODUCT_NAMES.get(obs.code or "", "this device")
            return Support(no, f"No compatible live feedback driver for {model}")
        if driver is Driver.APEX6:
            if obs.features is None:
                return Support(verify, "Check actuator flags")
            if not obs.features & 0x90:
                return Support(no, "No haptic grip or trigger")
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
        build = builds.vader_for(obs.device_type, obs.firmware, obs.features)
        if build is None or obs.versions != build.versions:
            return Support(no, "Unsupported Vader configuration versions")
    if driver is Driver.APEX6 and operation in APEX_FORMAT_OPERATIONS:
        if obs.versions is None:
            return Support(verify, "Read Apex configuration versions")
        if obs.versions[0] not in (22, 25):
            return Support(no, "Unsupported global settings format")
        if operation is not Operation.SETTING and obs.versions[1] not in (18, 19, 110):
            return Support(no, "Unsupported mapping format")
    return yes
