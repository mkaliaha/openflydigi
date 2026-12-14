# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run only on the HID thread. No feature handler holds GUI object references."""
from __future__ import annotations

from threading import Event
from PySide6.QtCore import QObject, QThread, Signal, Slot

from flydigi.domain.devices import OperationCancelled
from . import reports
from .base import Job, Progress, Completion
from .executor import DeviceExecutor


class OrderedQueue(QObject):
    progress = Signal(object)
    completed = Signal(object)

    def __init__(self, stopping: Event):
        super().__init__()
        self._active: Job | None = None
        self._reports: list[reports.Report] = []
        self.io = DeviceExecutor(self._publish, stopping, self._check_cancelled)

    def _check_cancelled(self):
        if self.io.stopping.is_set() or (self._active is not None and not self._active.eligible()):
            raise OperationCancelled("Selection retired before dispatch.")

    def _publish(self, report: reports.Report) -> None:
        job = self._active
        if job is None:
            raise RuntimeError("HID report outside an active job")
        if job.target is not None and (isinstance(report, reports.PadUnavailable) or
                isinstance(report, reports.SettingsFinished) and report.reply.disconnected):
            # The next queued write can reach the head before Qt delivers
            # this failure. Revoke its dispatch authority immediately.
            job.target.offline.set()
        if isinstance(report, (reports.ScreenProgress, reports.DockProgress, reports.DockStatus,
                               reports.Status, reports.MacroRecordingReady, reports.VaderRecordingReady)):
            self.progress.emit(Progress(job, report))
        else:
            self._reports.append(report)

    @Slot(object)
    def execute(self, job: Job) -> None:
        self._active = job
        self._reports = []
        try:
            if self.io.stopping.is_set() or not job.eligible():
                job.task.reject(self._publish)
            else:
                job.task.run(self.io)
        except OperationCancelled:
            job.task.reject(self._publish)
        except Exception as exc:
            self._publish(reports.Failed(f"{type(job.task).__name__}: {exc}"))
            job.task.reject(self._publish)
        finally:
            result = Completion(job, tuple(self._reports))
            self._active = None
            self._reports = []
            self.completed.emit(result)

    @Slot()
    def close(self):
        # This marker was queued after every submitted request. Even jobs
        # cancelled before dispatch have now settled their completion latch.
        self.io._drop()
        QThread.currentThread().quit()
