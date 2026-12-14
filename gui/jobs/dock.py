# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Per-request dock claims, configuration and upload progress."""
from __future__ import annotations

from dataclasses import dataclass

from flydigi import charger, device, registry
from flydigi.domain.dock import DockLights, DockRequest, SwitchRequest

from . import reports
from .base import Task
from .executor import DeviceExecutor


def _with_dock(io, request, work, what):
    try:
        kind, _, uid = request.selector.partition(":")
        if kind != "uid" or not uid:
            raise device.DeviceNotFound("Select a dock with a verified UID")
        with registry.open_dock(request.selector) as dock, dock.claim():
            registry.verify_legacy(dock, kind=registry.KIND_DOCK, expected_uid=uid)
            io.check_cancelled()
            return work(dock)
    except (OSError, device.DeviceNotFound, device.DeviceBusy,
            charger.ProtocolError, charger.WrongDock) as exc:
        io.publish(reports.DockFailed(request, f"{what}: {exc}"))
        return None
    except Exception as exc:              # a bug here, not a sulking dock
        io.publish(reports.DockFailed(request, f"{what}: {exc!r}"))
        return None


@dataclass(frozen=True)
class ReadDock(Task):
    """Everything one dock will say: heartbeat, uid, name, lighting, status."""
    request: DockRequest
    needs_ready = False

    def reject(self, publish):
        publish(reports.DockFailed(self.request, "The selected dock changed."))

    def run(self, io: DeviceExecutor):
        request = self.request
        def work(dock):
            state = {
                "selector": request.selector,
                "info": charger.read_info(dock),
                "uid": charger.read_uid(dock),
                "nickname": charger.read_nickname(dock),
            }
            config = charger.read_led_config(dock)
            state["lighting"] = {
                "mode": config.mode, "brightness": config.brightness,
                "period": config.period, "direction": config.direction,
                "colours": [list(c) for c in config.colours],
            }
            # Unsolicited and about once a second, so this is a wait rather
            # than a question. None when none arrived, which the page says.
            state["status"] = charger.read_status(dock)
            return state

        state = _with_dock(io, request, work, "reading the charging dock")
        if state is not None:
            io.publish(reports.DockState(request, state))


@dataclass(frozen=True)
class ChangeDockSwitch(Task):
    """Each switch has its own command and acknowledgement."""
    request: SwitchRequest
    needs_ready = False

    def reject(self, publish):
        publish(reports.DockSwitch(self.request, False))

    def run(self, io: DeviceExecutor):
        request = self.request
        name, value = request.name, request.value
        setter = {
            "sleep_when_charging": charger.set_sleep_when_charging,
            "led_sync": charger.set_led_sync,
            "close_with_system": charger.set_close_with_system,
            "show_animation_when_charging": charger.set_show_animation_when_charging,
        }.get(name)
        if setter is None:
            io.publish(reports.DockFailed(request, f"no such dock setting: {name}"))
            io.publish(reports.DockSwitch(request, False))
            return
        if _with_dock(io, request, lambda dock: setter(dock, value),
                           f"changing {name.replace('_', ' ')}") is None:
            # Said rather than left implied: the page moved the switch the
            # moment it was clicked, and a failure it is not told about leaves
            # it showing a state the dock never took.
            io.publish(reports.DockSwitch(request, False))
            return
        io.publish(reports.DockStatus(request, f"Dock: {name.replace('_', ' ')} {'on' if value else 'off'}"))
        io.publish(reports.DockSwitch(request, True))


@dataclass(frozen=True)
class WriteDockLighting(Task):
    """Generate an effect's frames and upload the lot. Seconds, not milliseconds.

    Deliberately not through `_attempt`: this is 487 packets and a few
    seconds, and a silent second attempt would double that and leave the
    dock's frame memory holding half of one animation and half of another.
    A failure says so and stops, which is what `write_led_config`'s own
    message is written for.
    """
    request: DockRequest
    wanted: DockLights
    needs_ready = False

    def reject(self, publish):
        publish(reports.DockFinished(self.request, False))

    def run(self, io: DeviceExecutor):
        request, wanted = self.request, self.wanted
        config = charger.LedConfig(
            mode=wanted.mode, brightness=wanted.brightness, period=wanted.period,
            direction=wanted.direction, colours=list(wanted.colours))
        # A picture arrives already sampled, as one flat `bytes` -- the model
        # holds the decoded source images and `charger.generate` leaves a custom
        # config's frames exactly as it finds them.
        blob = wanted.frames
        io.publish(reports.DockStatus(request, "Computing the dock's frames…"))

        def work(dock):
            # Unpacked in here rather than above, so that a blob of the wrong
            # length is a failure `_with_dock` reports and finishes -- outside,
            # it would raise past `dock_finished` and leave the page busy for
            # the rest of the session.
            if blob:
                config.frames = charger.unpack_frames(bytes(blob))
                config.use_colour_count = 0
            charger.generate(config)
            io.publish(reports.DockStatus(request, f"Uploading {len(config.frames)} frame(s) to the dock…"))
            def check_dispatch():
                registry.verify_legacy(dock, kind=registry.KIND_DOCK, expected_uid=request.selector[4:])
                io.check_cancelled()

            return charger.write_led_config(
                dock, config, before_start=check_dispatch,
                progress=lambda fraction: io.publish(reports.DockProgress(request, fraction)))

        packs = _with_dock(io, request, work, "writing the dock's lighting")
        if packs is not None:
            io.publish(reports.DockStatus(
                request, f"Dock lighting: {len(config.frames)} frame(s) in {packs} packet(s)"))
        io.publish(reports.DockFinished(request, packs is not None))
