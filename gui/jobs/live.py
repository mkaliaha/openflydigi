# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Interactive feedback, capture and screen operations."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
import time

from flydigi import gpa6_screen, identity, macros, screen_ota
from flydigi.domain.devices import Driver, Operation
from flydigi.drivers.access import verify_handle
from flydigi.drivers import feedback

from . import reports
from .base import Task
from .executor import DeviceExecutor


def upload_legacy_screen(io, frames, interval, restore):
    frames = screen_ota.validate_frames(frames, interval)
    ctrl = io._controller()
    if not io._uid or io._selector != "uid:" + io._uid:
        raise identity.WrongDevice("The selected controller changed before screen upload.")
    with ctrl.claim(timeout=0):
        verify_handle(ctrl, expected_uid=io._uid, driver=Driver.LEGACY, operation=Operation.SCREEN)
        screen_ota.enter_upgrade_mode(ctrl, check_cancelled=io.check_cancelled)
    io._drop()
    time.sleep(screen_ota.SWITCH_SETTLE)
    port = screen_ota.wait_for_port()
    io.publish(reports.Status(f"Writing {len(frames)} frame(s) over {port}…"))
    with screen_ota.open_bootloader(port) as link:
        screen_ota.upload(link, frames, interval_ms=interval,
                          restore_default=restore,
                          progress=lambda sent, total: io.publish(reports.ScreenProgress(sent, total)))


@dataclass(frozen=True)
class TestFeedback(Task):
    selector: str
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
            ctrl = io._native_target(selector)
            with feedback.VibrationTest(ctrl, expected_uid=selector[4:]) as test:
                deadline = time.monotonic() + 10
                while not stop.is_set() and time.monotonic() < deadline:
                    test.tick()
                    stop.wait(.05)
        except Exception as exc:
            io.publish(reports.ProfileWriteRefused(f"Vibration test: {exc}"))
        finally:
            io.publish(reports.VibrationTestFinished())


@dataclass(frozen=True)
class RecordMacro(Task):
    """One capture on the selected handle. A failed capture cannot be retried."""
    seconds: float
    selector: str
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
            if not selector or selector != io._selector:
                raise identity.WrongDevice("The selected controller changed before recording.")
            if not stop.is_set() and not io.stopping.is_set():
                steps = macros.record_from_pad(io._controller(), seconds,
                                               should_stop=lambda: stop.is_set() or io.stopping.is_set(),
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
        io.publish(reports.Status("Switching the screen into upgrade mode…"))
        try:
            if code == "k6":
                ctrl = io._native_target(selector)
                gpa6_screen.upload_picture(ctrl, frames, interval, restore,
                                           lambda sent, total: io.publish(reports.ScreenProgress(sent, total)), expected_uid=selector[4:],
                                           check_cancelled=io.check_cancelled)
            else:
                upload_legacy_screen(io, frames, interval, restore)
        except Exception as exc:
            io._drop()
            io.publish(reports.PadUnavailable())
            io.publish(reports.Failed(f"Screen upload: {exc}"))
            io.publish(reports.ScreenFinished(False))
            return
        io._drop()
        if code == "k6":
            io.publish(reports.PadUnavailable())
        io.publish(reports.ScreenFinished(True))
        io.publish(reports.Status("Screen written. Leave the pad plugged in while it synchronizes and restarts."))
