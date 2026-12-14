# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Controller state, global settings and legacy game bindings."""
from __future__ import annotations

from dataclasses import dataclass
from flydigi import blobs, device, effects, gpa6, identity, motion, settings
from flydigi.application import legacy_profiles as profiles
from flydigi.application.settings import set_setting
from flydigi.codecs.gpa6 import blocks
from flydigi.domain.devices import Driver, Operation
from flydigi.drivers.access import verify_handle
from flydigi.drivers.journal import RollbackIncomplete
from flydigi.drivers.apex_profiles import Apex6
from flydigi.drivers.settings import LegacySettings
from flydigi.storage import native_settings
from .requests import SettingsRequest, SettingsReply

from . import gpa6 as jobs, reports
from .gpa6_sessions import ApexSession
from .base import Task
from .executor import DeviceExecutor


@dataclass(frozen=True)
class ReadInfo(Task):
    label = 'refresh info'
    probe = True
    needs_ready = False

    def run(self, io: DeviceExecutor):
        if io.native(self, lambda pad: pad.refresh_info()):
            return
        def work(ctrl):
            info = motion.read_info(ctrl)
            if info is None:
                raise blobs.ProtocolError("no reply -- press a button to wake the pad")
            return info

        info = io._attempt(work, "reading device info", retry=True)
        if info:
            io.publish(reports.InfoChanged(info))


@dataclass(frozen=True)
class ReadTransport(Task):
    """Who holds the pad, and whether it is allowed to be held.

    Read rather than assumed: the holder reconfigures the transport flags
    itself once it acquires, so what the pad reports afterwards is not what
    anyone asked for.
    """
    label = 'refresh transport'
    needs_ready = False

    def run(self, io: DeviceExecutor):
        if io.native(self, lambda pad: pad.refresh_transport()):
            return
        state = io._attempt(motion.read_transport, "reading the transport state", retry=True)
        if state:
            io.publish(reports.TransportChanged(state))
        versions = io._attempt(motion.read_versions, "reading the firmware version", retry=True)
        if versions:
            io.publish(reports.VersionsChanged(dict(versions, code=io._code)))


@dataclass(frozen=True)
class ReadStatus(Task):
    """Which profile the pad is actually on. Cheap and side-effect free."""
    label = 'refresh status'
    needs_ready = False

    def run(self, io: DeviceExecutor):
        if io.native(self, lambda pad: pad.refresh_status()):
            return
        status = io._attempt(lambda ctrl: profiles.read_status(io.legacy_profiles(ctrl)),
                               "reading controller status", retry=True)
        if status:
            io.publish(reports.LegacyStatus(status.raw))


@dataclass(frozen=True)
class SelectPad(Task):
    """Drive a different pad from now on, then say so.

    The handle is dropped rather than reused: it is open on the old pad,
    and every read after this belongs to the new one.

    **The re-read is driven by the reply, not by the picker.** Whoever
    chose the pad cannot ask for the reads itself: its request would be
    queued to this thread *before* this slot ran, so every read in it would
    go to the pad that was just switched away from -- the header would fill
    in with the old pad's battery and the new one would not be read until
    the next poll. Emitting from here means the requests are queued behind a
    switch that has already happened.
    """
    selector: str
    needs_ready = False

    def run(self, io: DeviceExecutor):
        selector = self.selector
        if selector != io._selector:
            io._drop()
            io._selector = selector
        io.publish(reports.PadSelected(selector))


@dataclass(frozen=True)
class ChangeTakeover(Task):
    """Allow or refuse another driver taking the pad over.

    Only this flag is sent; the other four go as 0xFF, "leave alone". They
    still move, because whoever acquires next sets them to suit itself.
    """
    enabled: bool

    def reject(self, publish):
        publish(reports.ThirdPartyWritten(False))

    def run(self, io: DeviceExecutor):
        enabled = self.enabled
        def work(ctrl):
            with ctrl.claim():
                target = verify_handle(ctrl, expected_uid=io._uid, driver=Driver.LEGACY,
                                       operation=Operation.SETTING)
                minimum = motion.THIRD_PARTY_MIN_FIRMWARE.get(target.observation.code)
                if minimum is None or not motion.version_at_least(target.observation.firmware, minimum):
                    raise identity.WrongDevice("This firmware does not support third-party control.")
                io.check_cancelled()
                motion.set_raw_data(ctrl, third_party=1 if enabled else 0)
                return motion.read_transport(ctrl)

        state = io._attempt(work, "changing third-party control")
        # Either way: the switch moved when it was clicked, and a failure it is
        # not told about leaves it claiming a handover that never happened.
        io.publish(reports.ThirdPartyWritten(bool(state)))
        if state:
            io.publish(reports.TransportChanged(state))
            holder = state.get("control_by") or "nothing"
            io.publish(reports.Status(
                f"Third-party control {'on' if state['third_party'] else 'off'}"
                f" — held by {holder}"))


@dataclass(frozen=True)
class GameBinding:
    name: str
    left: str
    right: str
    mode: int
    left_filter: int
    right_filter: int
    left_scale: int
    right_scale: int

    @classmethod
    def capture(cls, game):
        return cls(game.get("enGameName") or game.get("gameName") or "game",
                   game.get("vibParams") or "", game.get("vibParamsRight") or "",
                   game.get("vibType") or 0, game.get("vibFilter") or 0,
                   game.get("vibFilterRight") or 0, game.get("pwmScal") or 0,
                   game.get("pwmScalRight") or 0)

    def fields(self):
        return dict(vibParams=self.left, vibParamsRight=self.right, vibType=self.mode,
                    vibFilter=self.left_filter, vibFilterRight=self.right_filter,
                    pwmScal=self.left_scale, pwmScalRight=self.right_scale)


@dataclass(frozen=True)
class ApplyBinding(Task):
    """Write a game's rumble-to-trigger binding into the pad, where it stays."""
    game: GameBinding

    def run(self, io: DeviceExecutor):
        game = self.game
        def work(ctrl):
            def guard():
                verify_handle(ctrl, expected_uid=io._uid, driver=Driver.LEGACY,
                              operation=Operation.LIVE)
                io.check_cancelled()

            with ctrl.claim():
                return effects.apply_game(ctrl, game.fields(), guard=guard)

        results = io._attempt(work, "applying the game's binding")
        if results is None:
            return
        sides = ", ".join(side for side, ok in results if ok)
        name = game.name
        io.publish(reports.VibrationApplied(name, sides))


@dataclass(frozen=True)
class ActivateProfile(Task):
    cfg_id: int

    def run(self, io: DeviceExecutor):
        cfg_id = self.cfg_id
        result = io._attempt(lambda ctrl: profiles.activate(io.legacy_profiles(ctrl), cfg_id),
                               f"switching to profile {cfg_id + 1}")
        if result is None:
            return
        if result.acknowledged:
            io.publish(reports.ActiveChanged(cfg_id))
            io.publish(reports.Status(f"Pad switched to profile {cfg_id + 1}"))
        else:
            io.publish(reports.Failed("No reply to the switch -- the pad may be asleep"))


@dataclass(frozen=True)
class ControllerSettings(Task):
    """Keep all consequences of this job, even disconnection, on its reply."""
    request: SettingsRequest

    def cancel(self):
        self.request.target.retired.set()

    @property
    def needs_ready(self):
        return self.request.change is not None

    def reject(self, publish):
        publish(reports.SettingsFinished(SettingsReply(self.request, error="Controller not ready.")))

    def run(self, io: DeviceExecutor):
        request = self.request
        target = request.target
        read = request.change is None
        recovery = ""

        def publish(before):
            nonlocal recovery
            try:
                path = native_settings.publish_recovery(before)
            except (OSError, ValueError) as exc:
                # A local publication failure is unrelated to USB connectivity.
                raise ValueError(f"Could not create settings recovery copy. No change was sent. {exc}") from exc
            recovery = str(path)
            return path

        for attempt in (1, 2):
            if target.retired.is_set() or io.stopping.is_set():
                return
            try:
                if io._selector and io._selector != "uid:" + target.uid:
                    raise identity.WrongDevice("The selected controller changed.")
                if target.driver not in (Driver.LEGACY, Driver.APEX6):
                    raise identity.WrongDevice("Unsupported controller settings target.")
                ctrl = io._controller()
                native = target.driver is Driver.APEX6
                if native != (getattr(ctrl, "dialect", None) == "gpa6"):
                    raise identity.WrongDevice("The selected controller protocol changed.")
                if target.retired.is_set():
                    return
                if read:
                    with ctrl.claim(timeout=0):
                        verify_handle(ctrl, expected_uid=target.uid, driver=target.driver,
                                      operation=Operation.INSPECT)
                        if native:
                            protocol = gpa6.Protocol(ctrl)
                            block = blocks.global_config(protocol.read_ram(1), protocol.versions()[0])
                        else:
                            block = settings.read_status(ctrl)
                    reply = SettingsReply(request, block)
                else:
                    if request.change.uid != target.uid:
                        raise identity.WrongDevice("The settings edit belongs to another controller.")
                    if native:
                        io._require_verified_native(target.uid)
                        native_request = jobs.NativeRequest(target.driver, target.uid, jobs.Setting(request.change))
                        session = ApexSession(Apex6(ctrl, target.uid), cancelled=target.retired,
                                              publish_recovery=publish)
                        result = jobs.dispatch(native_request, session)
                    else:
                        result = set_setting(request.change, LegacySettings(ctrl, cancelled=target.retired))
                    reply = SettingsReply(request, dict(result.fields), result.confirmed, recovery_path=recovery)
            except Exception as exc:
                uncertain = isinstance(exc, RollbackIncomplete)
                if uncertain:
                    # A0 edits global RAM. Every slot can persist the change.
                    io._native_uncertain(target.uid, -1)
                cause = exc.__cause__ if isinstance(exc, gpa6.ReloadRequired) and exc.__cause__ else exc
                transient = isinstance(cause, (OSError, device.DeviceNotFound, device.DeviceBusy,
                                               blobs.ProtocolError, settings.SettingsError))
                disconnected = transient or isinstance(cause, identity.WrongDevice)
                if disconnected:
                    io._drop()
                if read and transient and attempt == 1:
                    continue
                action = "Reading controller settings" if read else "Changing controller settings"
                message = f"{action}: {exc}"
                if uncertain:
                    message += " Reload the controller before writing."
                if recovery:
                    message += f" Recovery copy at {recovery}"
                reply = SettingsReply(request, error=message, disconnected=disconnected, recovery_path=recovery)
            io.publish(reports.SettingsFinished(reply))
            return
