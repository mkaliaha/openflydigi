# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vader operations each open one verified native handle."""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial

from flydigi import gpa6, identity, registry, vader5_live
from flydigi.application.restore import preview
from flydigi.application.settings import set_setting
from flydigi.storage import vader5 as vader_packages, vader5_library
from flydigi.domain import vader5 as vader_config
from flydigi.domain.native import RestoreScope
from flydigi.drivers import restore, vader5
from flydigi.drivers.settings import VaderSettings

from .requests import VaderRequest

from . import reports
from .base import Task
from .executor import DeviceExecutor


def _vader_config(io, request):
    if request.cancelled.is_set() or io.stopping.is_set():
        return
    recovery = None
    action = request.action
    result = None
    reload_required = False
    try:
        baseline = vader_config.Config.thaw(request.baseline) if request.baseline else None
        candidate = vader_config.Config.thaw(request.candidate) if request.candidate else None
        if action in ("preview", "library-preview"):
            if action == "preview":
                package = vader_packages.load_package(request.filename)
            else:
                package = vader5_library.load_package(vader5_library.Library().path(request.filename))
            result = preview(package, request.baseline)
            message = ""
        elif action == "poll":
            # A local shortcut can remap the active slot without switching.
            # Use A1 as a hint and confirm changes with a complete read.
            message = ""
            with registry.open_pad(request.path) as ctrl:
                with ctrl.claim(timeout=0):
                    protocol, uid, _ = vader5.reader(ctrl)
                    if uid != request.uid:
                        raise identity.WrongDevice("Selected Vader 5 Pro UUID changed.")
                    changed = not request.baseline.matches_active_state(protocol.config_state())
                if changed and not request.cancelled.is_set():
                    reload_required = True
                    result = vader5.read_config(ctrl, expected_uid=request.uid)
                    reload_required = False
        elif action in ("read", "verify", "backup", "library-backup"):
            with registry.open_pad(request.path) as ctrl:
                current = vader5.read_config(ctrl, expected_uid=request.uid)
            if request.cancelled.is_set():
                return
            result = current
            if (action in ("backup", "library-backup") and baseline is not None
                    and current.cfg_id != baseline.cfg_id):
                message = "The active profile changed. No backup was created."
            elif action == "library-backup":
                vader5_library.Library().add(current, name=request.filename or None)
                message = f"Added profile {current.cfg_id + 1} to the Vader library."
            elif action == "backup":
                vader_packages.export_config(request.filename, current)
                message = f"Backed up profile {current.cfg_id + 1} and controller settings to {request.filename}."
            else:
                message = ""
        elif action in ("record", "vibration"):
            with registry.open_pad(request.path) as ctrl:
                options = dict(expected_uid=request.uid, expected_slot=baseline.cfg_id, stop=request.stop)
                if action == "record":
                    result = vader5_live.record(ctrl, ready=lambda: io.publish(reports.VaderRecordingReady(request)),
                                                **options)
                    message = "Recording cancelled before capture started." if result is None else ""
                else:
                    vader5_live.test_vibration(ctrl, **options)
                    message = "Vibration test finished."
        elif action in ("switch", "profile", "lighting", "setting", "restore"):
            recovery = vader_packages.recovery_path()
            publish = partial(vader_packages.publish_recovery, recovery)
            with registry.open_pad(request.path) as ctrl:
                if request.cancelled.is_set():
                    return
                options = dict(expected_uid=request.uid, expected_config=baseline,
                               publish_recovery=publish, cancelled=request.cancelled, dispatched=request.dispatched)
                if action == "switch":
                    result = vader5.switch_slot(ctrl, request.slot, **options)
                    message = f"Selected profile {result.cfg_id + 1}."
                else:
                    if action == "restore":
                        review = request.preview
                        if (review is None or review.plan.before != request.baseline
                                or review.plan.before.uid != request.uid or review.plan.save):
                            raise ValueError("Restore destination or scope changed. Review the current profile.")
                        load = (vader5_library.load_package if review.package.scope is RestoreScope.VADER_PROFILE
                                else vader_packages.load_package)
                        result = restore.vader(ctrl, review, load=load, publish_recovery=publish,
                                               cancelled=request.cancelled, dispatched=request.dispatched)
                    elif action == "setting":
                        port = VaderSettings(ctrl, baseline, publish_recovery=publish,
                                             save=request.save, cancelled=request.cancelled,
                                             dispatched=request.dispatched)
                        result = set_setting(request.setting, port).profile
                    else:
                        result = vader5.write_config(ctrl, candidate,
                                                     expected_slot=baseline.cfg_id,
                                                     save=request.save, **options)
                    message = ("Save queued. Flash persistence is unconfirmed." if request.save else
                               "Restored to RAM." if action == "restore" else "Applied to RAM.")
                    message += " Read-back matched."
                    if action in ("profile", "restore"):
                        message += " Check playback on the controller."
        else:
            raise ValueError("Unknown Vader 5 Pro operation.")
    except FileExistsError:
        message = "That file already exists. Choose a new name."
    except Exception as exc:
        if action not in ("backup", "library-backup"):
            result = None
        reload_required = (reload_required or action in ("verify", "poll")
                           or isinstance(exc, (gpa6.ReloadRequired, identity.WrongDevice)))
        message = f"Vader 5 Pro {action} failed. {exc}"
    if recovery is not None and recovery.is_file():
        message += f" Recovery copy at {recovery}"
    if isinstance(result, vader_config.Config):
        result = result.freeze()
    return result, message, reload_required


@dataclass(frozen=True)
class ConfigureVader(Task):
    """One verified handle per live request. Never repeat a mutation."""
    request: VaderRequest
    needs_ready = False

    def cancel(self):
        if not (self.request.dispatched.is_set() or self.request.done.is_set()):
            self.request.cancelled.set()
            self.request.stop.set()

    def reject(self, publish):
        self.request.done.set()
        publish(reports.VaderConfigFinished(self.request, None, "", False))

    def run(self, io: DeviceExecutor):
        request = self.request
        try:
            outcome = _vader_config(io, request)
        finally:
            # Shutdown must also wait for a queued write or rollback if the
            # GUI can no longer process the queued result.
            request.done.set()
        # A detached request may have been cancelled before transmission.
        # Notify the model so it can retire the write without using its data.
        io.publish(reports.VaderConfigFinished(request, *(outcome or (None, "", False))))
