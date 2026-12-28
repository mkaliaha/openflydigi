# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Project the shared verified CD2 operations onto scoped desktop replies."""
from __future__ import annotations

from dataclasses import dataclass

from flydigi import device, registry
from flydigi.application import dock as operations
from flydigi.domain.cd2 import SwitchChange
from flydigi.domain.dock import DockLights, DockRefresh, DockRequest, DockUpload, SwitchRequest
from flydigi.drivers.dock import CD2

from . import reports
from .base import Task
from .executor import DeviceExecutor, missing_hid_node


def _with_dock(io, request, work, what):
    try:
        kind, _, uid = request.selector.partition(":")
        if kind != "uid" or not uid:
            raise device.DeviceNotFound("Select a dock with a verified UID")
        target = None
        if isinstance(request, (DockUpload, SwitchRequest)):
            target = request.target
            if target is None:
                raise device.DeviceNotFound("Read the selected dock before changing its settings.")
        with registry.open_dock(request.selector) as handle:
            port = CD2(handle, expected_uid=uid, target=target, check_cancelled=io.check_cancelled)
            io.check_cancelled()
            return work(port)
    except Exception as exc:
        if isinstance(request, DockRefresh) and (missing_hid_node(exc) or (
                isinstance(exc, device.DeviceNotFound) and not registry.nodes(registry.KIND_DOCK))):
            io.publish(reports.DockUnavailable(request))
            return None
        # Keep even unexpected failures scoped to this dock. A controller
        # can remain connected while a dock is unplugged or malformed.
        io.publish(reports.DockFailed(request, f"{what}: {exc}"))
        return None


@dataclass(frozen=True)
class ReadDock(Task):
    request: DockRequest
    needs_ready = False

    def reject(self, publish):
        publish(reports.DockFailed(self.request, "The selected dock changed."))

    def run(self, io: DeviceExecutor):
        state = _with_dock(io, self.request, CD2.inspect, "reading the charging dock")
        if state is not None:
            io.publish(reports.DockState(self.request, state))


@dataclass(frozen=True)
class ChangeDockSwitch(Task):
    request: SwitchRequest
    needs_ready = False

    def reject(self, publish):
        publish(reports.DockSwitch(self.request, False))

    def run(self, io: DeviceExecutor):
        request = self.request
        name = request.name.replace("_", " ")

        def work(port):
            return operations.set_switch(port, SwitchChange(request.name, request.value))

        result = _with_dock(io, request, work, f"changing {name}")
        if result is not None:
            if result.confirmed:
                io.publish(reports.DockStatus(request, f"Dock: {name} {'on' if result.value else 'off'}"))
            else:
                io.publish(reports.DockFailed(request, f"Dock: {name} unconfirmed by readback"))
        io.publish(reports.DockSwitch(request, result is not None and result.confirmed))


@dataclass(frozen=True)
class WriteDockLighting(Task):
    request: DockUpload
    wanted: DockLights | operations.StockUpload
    needs_ready = False

    def reject(self, publish):
        publish(reports.DockFinished(self.request, False))

    def run(self, io: DeviceExecutor):
        request = self.request
        io.publish(reports.DockStatus(request, "Preparing the dock’s frames…"))

        def prepared(frames):
            io.publish(reports.DockStatus(request, f"Uploading {frames} frame(s) to the dock…"))

        def work(port):
            return operations.upload(
                port, self.wanted, prepared=prepared,
                progress=lambda fraction: io.publish(reports.DockProgress(request, fraction)))

        result = _with_dock(io, request, work, "writing the dock's lighting")
        if result is None:
            self.reject(io.publish)
            return
        if result.header_confirmed:
            io.publish(reports.DockStatus(
                request, f"Dock lighting: {result.frames} frame(s) in {result.packets} packet(s). Header confirmed."))
        else:
            io.publish(reports.DockFailed(request, "Dock lighting unconfirmed by header readback."))
        io.publish(reports.DockFinished(request, result.header_confirmed, result.observed))
