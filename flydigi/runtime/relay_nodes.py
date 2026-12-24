# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Keep user-opened gamepad nodes across client exits while their paths are masked."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import os
import select
import time

from .. import device, ds5_session, evdev, gpa6, identity, pad_mask, registry
from ..domain.devices import Operation
from ..drivers.access import verify_handle
from .relay_protocol import MaskedHandles
from .relay_workers import RelayWorker


def _disconnected(fds):
    poll = select.poll()
    for fd in fds:
        poll.register(fd, 0)
    return bool(poll.poll(0))


class MaskedPad:
    """Only this owner talks to the mask helper. Clients cannot nominate a node."""

    def __init__(self, selector, route, mask, publish, log):
        self.selector, self.route = selector, route
        self.mask, self.publish, self.log = mask, publish, log
        self.handles = ExitStack()
        self.fds: list[int] = []
        self._next_try = 0.0
        self._problem = None
        self._notify = None

    @contextmanager
    def watch(self, notify, wake):
        """Device discovery can block. Keep it off the host input and USB threads."""
        def monitor():
            while not worker.cancelled.is_set():
                self.refresh()
                worker.cancelled.wait(.25)

        worker = RelayWorker("physical mask", monitor)
        worker.on_exit = wake.notify
        self._notify = notify
        notify([])
        try:
            worker.start()
            yield worker
        finally:
            worker.close()
            self.close()
            worker.check()

    def close(self):
        if self._notify:
            self._notify([])  # Stop handing out this generation before closing any fd.
        self.fds = []
        self.handles.close()

    def refresh(self):
        """Return True when the set of handles changes, including physical sleep."""
        self.mask.check()
        if self.fds:
            if not _disconnected(self.fds):
                return False
            self.close()
            return True
        if time.monotonic() < self._next_try:
            return False
        self._next_try = time.monotonic() + 1
        try:
            with ExitStack() as stack:
                handles, entry = self._open(stack)
                fds = handles.descriptors()
                self.handles = stack.pop_all()
        except (device.DeviceNotFound, device.DeviceBusy, identity.WrongDevice, gpa6.ProtocolError, OSError) as exc:
            if self._problem != str(exc):
                self._problem = str(exc)
                self.log(f"Waiting for selected controller before masking: {exc}")
            return False
        self._problem = None
        try:
            self.mask.hide(handles.control)
        except pad_mask.MaskRejected:
            # The pad can vanish while the helper walks the USB tree.
            # A rejection on a still-connected pad is a real mask failure.
            disconnected = _disconnected(fds)
            self.handles.close()
            if not disconnected:
                raise
            return False
        self.handles.callback(self.mask.restore)
        self.fds = fds
        self.publish(entry)
        if self._notify:
            self._notify(fds)
        return True

    def _open(self, stack):
        entry = registry.find(self.selector, registry.KIND_PAD, skip_busy=True)
        if ds5_session.require_relay(entry, self.route.driver) != self.selector:
            raise device.DeviceNotFound("Selected controller changed")
        ctrl = stack.enter_context(registry.open_pad(entry["path"]))
        with ctrl.claim(timeout=0):
            verify_handle(ctrl, expected_uid=self.selector[4:], driver=self.route.driver, operation=Operation.RELAY)
        root = evdev.usb_device_of_hidraw(ctrl.path)
        if not root or not evdev.input_belongs_to(ctrl.fd, ctrl.path, root):
            raise device.DeviceNotFound("Selected USB controller changed")
        path, _ = evdev.find_flydigi_gamepad(root)
        if not path:
            raise device.DeviceNotFound("Waiting for gamepad input")

        def opened(node, flags):
            fd = os.open(node, flags | os.O_NONBLOCK | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            if not evdev.input_belongs_to(fd, node, root):
                raise device.DeviceNotFound("Gamepad changed while opening")
            return fd

        # Separate hidraw file descriptions keep motion reads out of request/reply traffic.
        gamepad = opened(path, os.O_RDONLY)
        motion = opened(ctrl.path, os.O_RDWR)
        try:
            rumble = opened(path, os.O_RDWR)
        except PermissionError:
            rumble = None  # FF_RUMBLE is optional.
        return MaskedHandles(control=ctrl.fd, gamepad=gamepad, motion=motion, rumble=rumble), entry
