# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Interactive feedback, capture and screen operations."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event

from flydigi.application.screens import AfterUpload, Picture, panel_for, upload_screen
from flydigi.drivers.screens import ScreenTransport
from flydigi.runtime import controller

from . import reports
from .base import Task
from .executor import DeviceExecutor


@dataclass(frozen=True)
class TestFeedback(Task):
    selector: str
    slot: int
    stop: Event
    drain_on_retirement = True

    def cancel(self):
        self.stop.set()

    def reject(self, publish):
        publish(reports.VibrationTestFinished())

    def run(self, io: DeviceExecutor):
        selector, stop = self.selector, self.stop
        try:
            if stop.is_set():
                return
            controller.vibrate(io._gpa6_target(selector), self.slot, stop)
        except Exception as exc:
            io.publish(reports.ProfileWriteRefused(f"Vibration test: {exc}"))
        finally:
            io.publish(reports.VibrationTestFinished())


@dataclass(frozen=True)
class RecordMacro(Task):
    """One capture on the selected handle. A failed capture cannot be retried."""
    seconds: float
    selector: str
    slot: int
    stop: Event
    drain_on_retirement = True

    def cancel(self):
        self.stop.set()

    def reject(self, publish):
        publish(reports.MacroRecorded(self.stop, None, ""))

    def run(self, io: DeviceExecutor):
        seconds, selector, stop = self.seconds, self.selector, self.stop
        steps, error = None, ""
        try:
            steps = controller.record(io.connection, io._selector, selector, self.slot, seconds,
                                      stop, io.stopping,
                                      ready=lambda: io.publish(reports.MacroRecordingReady(stop)))
        except Exception as exc:
            error = f"Could not record a macro: {exc}"
        io.publish(reports.MacroRecorded(stop, steps, error))


@dataclass(frozen=True)
class UploadScreen(Task):
    """Put a picture on the screen, over Space Station's own serial route.

    Handing off to the serial port can leave the pad in upgrade mode.
    Report that state and leave recovery to an explicit user action.
    """
    frames: tuple[bytes, ...]
    interval: int
    restore: bool
    selector: str
    code: str
    drain_on_retirement = True

    def reject(self, publish):
        publish(reports.ScreenFinished(False))

    def run(self, io: DeviceExecutor):
        frames, interval, restore, selector, code = self.frames, self.interval, self.restore, self.selector, self.code
        if not selector or selector != io._selector or code != io._code:
            io.publish(reports.ProfileWriteRefused("The controller changed before screen upload."))
            io.publish(reports.ScreenFinished(False))
            return
        try:
            spec = panel_for(code)
            picture = Picture(spec.driver, frames, interval, restore)
            binding = io.connection()
            uid = binding.screen_uid(selector, spec.driver)
            io.publish(reports.Status("Switching the screen into upgrade mode…"))
            transport = ScreenTransport(binding.ctrl, check_cancelled=io.check_cancelled,
                found=lambda path: io.publish(reports.Status(f"Writing {len(frames)} frame(s) over {path}…")))
            upload_screen(picture, uid, transport,
                          lambda sent, total: io.publish(reports.ScreenProgress(sent, total)))
        except Exception as exc:
            io._drop()
            io.publish(reports.PadUnavailable())
            io.publish(reports.Failed(f"Screen upload: {exc}"))
            io.publish(reports.ScreenFinished(False))
            return
        io._drop()
        if spec.after_upload is AfterUpload.RECONNECT:
            io.publish(reports.PadUnavailable())
        io.publish(reports.ScreenFinished(True))
        io.publish(reports.Status("Screen written. Leave the pad plugged in while it synchronizes and restarts."))
