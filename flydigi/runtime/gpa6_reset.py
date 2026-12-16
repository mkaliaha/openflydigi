# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Factory Reset spans the original claim and a new connection to the same pad."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
import time
from typing import Any, Callable

from .. import device, gpa6, identity, registry
from ..application.gpa6_profiles import FactoryReset
from ..domain.devices import Operation
from ..domain.gpa6_profile import Snapshot
from ..drivers import bus
from ..drivers.gpa6_capture import active_state, checked_global
from ..drivers.gpa6_pad import Gpa6Pad


@dataclass(frozen=True)
class ResetResult:
    snapshot: Snapshot
    acknowledged: bool

    @property
    def message(self) -> str:
        status = ("Factory Reset acknowledged." if self.acknowledged else
                  "Factory Reset unverified. No valid acknowledgement was received.")
        return (f"{status} Read back profile 1 and global settings on the same controller. "
                "Other profiles, calibration and pairing cannot be verified.")


def _read_back(pad: Gpa6Pad[Any], before: Snapshot) -> Snapshot:
    # A reset can re-enumerate the interface under a different hidraw path.
    # Never infer a restart from the handle alone or reuse a path selector.
    entry = registry.find("uid:" + before.uid, registry.KIND_PAD, skip_busy=True)
    with bus.open_gpa6_pad(entry["path"]) as ctrl:
        fresh = type(pad)(ctrl, before.uid)
        capture = fresh.snapshot(operation=Operation.FACTORY_RESET)
        checked_global(capture)
        observed = fresh.from_snapshot(capture).freeze()
    old, new = before.source(), observed.source()
    if any(old[key] != new[key] for key in ("device_type", "firmware", "features_raw", "format_versions", "mock")):
        raise identity.WrongDevice("Controller build changed after Factory Reset")
    if observed.slot != 0 or not observed.matches_active_state(active_state(capture)):
        raise gpa6.ReloadRequired("Waiting for profile 1 and consistent settings")
    return observed


def reset_and_read(pad: Gpa6Pad[Any], review: FactoryReset, *, publish_recovery: Callable[[Any], object],
                   check_cancelled: Callable[[], None], dispatched: Event) -> ResetResult:
    """Only passive discovery and readback may repeat, including after a lost reply."""
    acknowledged = False
    try:
        pad.factory_reset(review, publish_recovery=publish_recovery,
                          check_cancelled=check_cancelled, dispatched=dispatched)
        acknowledged = True
    except (OSError, device.DeviceNotFound, gpa6.ProtocolError) as exc:
        if not dispatched.is_set() or isinstance(exc, gpa6.CommandRejected):
            raise

    # AF acknowledges before the firmware task runs. Even a coherent read
    # of profile 1 can be the old data. Require a transition and two stable
    # full reads, and limit the result to what those reads actually establish.
    deadline = time.monotonic() + 6
    previous = None
    reason = "The active configuration has not changed."
    while time.monotonic() < deadline:
        time.sleep(0.35)
        try:
            observed = _read_back(pad, review.baseline)
        except (identity.WrongDevice, registry.Ambiguous) as exc:
            reason = str(exc)
            break
        except (OSError, device.DeviceBusy, device.DeviceNotFound, ValueError) as exc:
            reason = str(exc)
            previous = None
            continue
        if observed.same_baseline(review.baseline):
            reason = "The active configuration has not changed."
            previous = None
            continue
        if previous is not None and observed.same_baseline(previous):
            return ResetResult(observed, acknowledged)
        previous = observed
        reason = "Readback has not settled."
    raise gpa6.ReloadRequired(f"Factory Reset unverified. {reason} Reconnect or pair the same controller "
                              "and reload it before making further changes. Do not repeat the reset.")
