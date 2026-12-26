# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""A selected CD2 interface. Every effect verifies the same claimed handle."""
from __future__ import annotations

from typing import Any, Callable

from .. import charger, device
from ..application.dock import Observation
from ..domain.cd2 import SWITCHES, SwitchChange
from ..domain.devices import Driver, valid_uid
from ..domain.dock import DockLights, DockTarget
from .access import verify_legacy


class CD2:
    def __init__(self, dock: Any, *, expected_uid: str,
                 target: DockTarget | None = None,
                 check_cancelled: Callable[[], None] | None = None) -> None:
        if not valid_uid(expected_uid, Driver.DOCK):
            raise device.DeviceNotFound("Select a dock with a verified UID")
        if target is not None and target.uid != expected_uid:
            raise device.DeviceNotFound("Selected charging dock UID changed")
        self.target = target
        self.dock = dock
        self.uid = expected_uid
        self.check_cancelled = check_cancelled

    def _verify(self) -> dict:
        info = verify_legacy(self.dock, kind="dock", expected_uid=self.uid)
        current = DockTarget(self.uid, info["device_type"], info.get("usb_product"))
        if self.target is None:
            self.target = current
        elif self.target != current:
            raise device.DeviceNotFound("Selected charging dock edition or USB product changed")
        return info

    def _before_write(self) -> None:
        self._verify()
        if self.check_cancelled:
            self.check_cancelled()

    def _header(self) -> DockLights:
        cfg = charger.read_led_config(self.dock)
        if cfg.colour_count != len(cfg.colours):
            raise charger.ProtocolError("Invalid dock LED palette count")
        return DockLights(cfg.mode, cfg.brightness, cfg.period, cfg.direction, tuple(cfg.colours))

    def inspect(self) -> Observation:
        with self.dock.claim():
            self._verify()
            nickname = charger.read_nickname(self.dock)
            lights = self._header()
            status = charger.read_status(self.dock)
            # Status is unsolicited and can take over a second. Only publish
            # observations if the same dock is still on the handle.
            info = self._verify()
            return Observation(self.uid, info["device_type"], info["chip_type"], info["firmware"],
                               nickname, tuple((s.name, info[s.name]) for s in SWITCHES), lights,
                               status["docked"] if status else None, status["battery"] if status else None,
                               usb_product=info.get("usb_product"))

    def switch(self, change: SwitchChange) -> bool:
        with self.dock.claim():
            self._before_write()
            charger.set_switch(self.dock, change)
            return self._verify()[change.name]

    def transfer(self, data: bytes, progress: Callable[[float], None] | None) -> tuple[int, DockLights]:
        with self.dock.claim():
            packets = charger.write_led_config(self.dock, data, progress=progress,
                                               before_start=self._before_write)
            header = self._header()
            self._verify()
            return packets, header
