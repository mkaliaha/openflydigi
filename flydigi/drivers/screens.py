# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""USB handover for wired Apex panels and explicit serial recovery."""
from __future__ import annotations

from contextlib import contextmanager
import time
from typing import Callable, Iterator, Protocol

from .. import evdev, gpa6, identity, screen_ota
from ..application.screens import OtaError, Picture, Progress
from ..domain.devices import Driver, Operation
from .access import Handle, verify_handle


class PanelHandle(Handle, Protocol):
    @property
    def path(self) -> str: ...
    def close(self) -> None: ...


class ScreenTransport:
    """Consume one handle. The owner still closes it idempotently on all exits."""

    def __init__(self, ctrl: PanelHandle | None = None, *, check_cancelled: Callable[[], None] | None = None,
                 found: Callable[[str], None] | None = None) -> None:
        self.ctrl = ctrl
        self.check_cancelled = check_cancelled
        self.found = found

    @contextmanager
    def switch(self, uid: str, driver: Driver) -> Iterator[str]:
        ctrl = self.ctrl
        if ctrl is None:
            raise ValueError("Select the wired controller before switching the screen")
        with ctrl.claim(timeout=0):
            verify_handle(ctrl, expected_uid=uid, driver=driver, operation=Operation.SCREEN)
            root = evdev.usb_device_of_hidraw(ctrl.path)

            def before_dispatch() -> None:
                if not root:
                    raise OtaError("Cannot bind the screen upload to the selected controller's USB port")
                # Recheck the device on the original descriptor after discovery.
                verify_handle(ctrl, expected_uid=uid, driver=driver, operation=Operation.SCREEN)
                if evdev.usb_device_of_hidraw(ctrl.path) != root:
                    raise identity.WrongDevice("Selected controller's USB port changed")
                if self.check_cancelled is not None:
                    self.check_cancelled()

            if driver is Driver.APEX6:
                if screen_ota.find_ports(usb_root=root):
                    raise OtaError("Screen already in upgrade mode. Recover with an explicit --port")
                before_dispatch()
                gpa6.Protocol(ctrl).write(screen_ota.CMD_SWITCH_USB, bytes([screen_ota.CHIP_SCREEN]))
                yield root
                return
            screen_ota.enter_upgrade_mode(ctrl, before_dispatch=before_dispatch)
        # The wired Apex 5 disappears. Release its descriptor as soon as the
        # command has been dispatched. Only the original USB path survives.
        ctrl.close()
        yield root

    def wait(self, usb_root: str, driver: Driver) -> str:
        time.sleep(screen_ota.SWITCH_SETTLE)
        return screen_ota.wait_for_port(usb_root, legacy=driver is Driver.LEGACY)

    def send(self, picture: Picture, path: str, usb_root: str | None, progress: Progress | None) -> int:
        if (usb_root is None) != (self.ctrl is None):
            raise ValueError("Explicit screen recovery cannot also select a controller")
        with screen_ota.open_bootloader(path, usb_root=usb_root) as link:
            if usb_root is not None and picture.driver is Driver.LEGACY:
                if screen_ota.find_ports() != [path]:
                    raise OtaError("Screen bootloader selection changed. Recover with an explicit --port")
            if self.check_cancelled:
                self.check_cancelled()
            if self.found:
                self.found(path)
            return screen_ota.transfer(link, picture, progress)
