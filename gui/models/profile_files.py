# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One ordered file queue per profile editor, independent of the HID queue."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot, Qt

from flydigi.application.legacy_import import Backup, MacroChoice, Review
from flydigi.storage import legacy_profiles


@dataclass(frozen=True, eq=False)
class FileRequest:
    path: str
    restore: bool
    uid: str
    bank: int
    revision: int
    baseline: bytes
    draft: bytes
    review: Review | None = None
    choice: MacroChoice | None = None


@dataclass(frozen=True)
class FileResult:
    request: FileRequest
    data: bytes = b""
    error: str = ""
    review: Review | None = None


def restore(request: FileRequest) -> FileResult:
    source = legacy_profiles.load(request.path)
    if request.review is None:
        review = Backup(source).review(request.baseline, request.bank)
        if review.needs_choice:
            return FileResult(request, review=review)
    else:
        review = request.review
        if (source, request.baseline, request.bank) != (review.source, review.destination, review.bank):
            raise ValueError("The backup or destination changed. Review the backup again.")
    return FileResult(request, data=review.resolve(request.choice))


class _Transfer(QRunnable):
    def __init__(self, request, completed):
        super().__init__()
        self.request = request
        self.completed = completed

    def run(self):
        try:
            if self.request.restore:
                result = restore(self.request)
            else:
                legacy_profiles.export(self.request.path, self.request.baseline)
                result = FileResult(self.request)
        except Exception as exc:
            result = FileResult(self.request, error=str(exc) or type(exc).__name__)
        self.completed.emit(result)


class _Queue:
    """Own the pool even if Qt releases and recreates a Python wrapper."""

    def __init__(self, parent):
        self.pool = QThreadPool(parent)
        self.pool.setMaxThreadCount(1)
        self.closed = False

    def close(self):
        if not self.closed:
            self.closed = True
            self.pool.clear()
            self.pool.waitForDone()


class ProfileFiles(QObject):
    finished = Signal(object)
    _completed = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self._queue = _Queue(self)
        self._completed.connect(self._deliver, Qt.QueuedConnection)
        # A QML engine may destroy its parent model before App.shutdown.
        # QObject emits destroyed before deleting its children, while this
        # queue, its pool and its result signal are still alive.
        parent.destroyed.connect(self._queue.close, Qt.DirectConnection)

    @Slot(object)
    def _deliver(self, result):
        if not self._queue.closed:
            self.finished.emit(result)

    def submit(self, request):
        if self._queue.closed:
            return False
        self._queue.pool.start(_Transfer(request, self._completed))
        return True

    def close(self):
        self._queue.close()
