# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Passive reports from a cached, identified Apex 6 handle."""
from __future__ import annotations

from typing import Any

from .. import gpa6, identity
from ..domain.devices import Driver, valid_uid
from ..drivers.apex_profiles import Apex6
from ..drivers.gpa6_capture import verified_uid
from . import gpa6_jobs as jobs
from .gpa6_sessions import ApexSession


class ApexTelemetry:
    """Keep the original UUID across polls, including through receiver sleep."""

    def __init__(self, ctrl: Any, uid: str | None = None) -> None:
        if uid is None:
            with ctrl.claim():
                uid = verified_uid(gpa6.Protocol(ctrl), Driver.APEX6)
        elif not valid_uid(uid, Driver.APEX6):
            raise identity.WrongDevice("Invalid Apex 6 UUID")
        self.pad = Apex6(ctrl, uid)

    def status(self) -> tuple[int, ...]:
        request = jobs.Gpa6Request(self.pad.driver, self.pad.uid, jobs.Poll())
        result = jobs.dispatch(request, ApexSession(self.pad))
        if not isinstance(result, jobs.Status):
            raise gpa6.ProtocolError("Expected controller status")
        return result.state

    def sample(self) -> tuple[dict[str, Any], tuple[int, ...]]:
        # A1 ends with the full UID. Publish neither report on replacement.
        with self.pad.ctrl.claim():
            info = self.pad.reader.info()
            state = self.status()
        return {**info, "battery_steps": 10}, state

    def versions(self) -> dict[str, str | bool]:
        with self.pad.ctrl.claim():
            info = self.pad.reader.info()
            verified_uid(self.pad.reader, self.pad.driver, self.pad.uid)
        # Settings supplies takeover permission. There is no holder string.
        return {"main": identity.firmware_name(info["firmware"][0]), "third_party_available": False}
