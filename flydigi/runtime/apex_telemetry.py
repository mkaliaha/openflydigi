# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Passive reports from a cached, identified Apex 6 handle."""
from __future__ import annotations

from typing import Any

from .. import gpa6, identity
from ..domain.devices import Driver, valid_uid
from ..drivers.apex_profiles import Apex6
from ..drivers.gpa6_capture import verified_uid


class ApexTelemetry:
    """Sample the original open descriptor until it disconnects."""

    def __init__(self, ctrl: Any, uid: str | None = None) -> None:
        if uid is None:
            with ctrl.claim():
                uid = verified_uid(gpa6.Protocol(ctrl), Driver.APEX6)
        elif not valid_uid(uid, Driver.APEX6):
            raise identity.WrongDevice("Invalid Apex 6 UUID")
        self.pad = Apex6(ctrl, uid)

    def status(self) -> tuple[int, ...]:
        with self.pad.ctrl.claim(timeout=0):
            state = self.pad.reader.config_state()
            self.pad.ctrl.check_connected()
            return state

    def sample(self) -> tuple[dict[str, Any], tuple[int, ...]]:
        # Publish neither report if the descriptor disconnected during A1.
        with self.pad.ctrl.claim():
            info = self.pad.reader.info()
            state = self.status()
        return {**info, "battery_steps": 10}, state

    def versions(self) -> dict[str, str | bool]:
        with self.pad.ctrl.claim():
            info = self.pad.reader.info()
            self.pad.ctrl.check_connected()
        # Settings supplies takeover permission. There is no holder string.
        return {"main": identity.firmware_name(info["firmware"][0]), "third_party_available": False}
