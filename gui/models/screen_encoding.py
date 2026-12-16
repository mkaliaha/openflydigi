# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One active screen encode and at most one newer framing waiting to replace it."""
from __future__ import annotations

from dataclasses import dataclass
import os
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, QStandardPaths, QThread, Signal, Slot
from PySide6.QtGui import QImage

from flydigi.codecs import panel
from .imaging import rgb_bytes


@dataclass(frozen=True)
class Encoded:
    revision: int
    frames: tuple[bytes, ...] = ()
    previews: tuple[str, ...] = ()
    error: str = ""
    sources: tuple[QImage, ...] = ()


def unlink_all(paths):
    """Drop preview files, ignoring the ones that are already gone."""
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass


class EncodeWorker(QThread):
    """Render a private crop and publish one complete result or a scoped failure."""
    done = Signal(object)

    def __init__(self, serial, images, frame, folder, parent=None, *, encoded=()):
        super().__init__(parent)
        self._serial = serial
        self._images = tuple(images)
        self._frame = frame
        self._folder = folder
        self._cancelled = Event()
        self._frames = list(encoded)
        self._sources = []
        self._written = []
        # Distinct URLs across simultaneous windows and preview cache entries.
        self._prefix = "screen-preview-" + uuid4().hex

    def cancel(self):
        self._cancelled.set()

    def transfer_previews(self):
        """The GUI accepted done(), so its draft now owns those files."""
        self._written = []

    def remove_unclaimed_previews(self):
        """After a synchronous join, done() may still be in the event queue."""
        unlink_all(self._written)
        self._written = []

    def run(self):
        try:
            self._work()
        except Exception as exc:
            unlink_all(self._written)
            if not self._cancelled.is_set():
                self.done.emit(Encoded(self._serial, error=str(exc) or type(exc).__name__))
            return
        if self._cancelled.is_set():
            unlink_all(self._written)
            return
        self.done.emit(Encoded(self._serial, tuple(self._frames), tuple(self._written),
                               sources=tuple(self._sources)))

    def _work(self):
        for image in self._images:
            if self._cancelled.is_set():
                return
            self._frames.append(
                panel.encode_frame(rgb_bytes(self._frame.render(image))))
        self._previews()
        if not self._images and len(self._written) != len(self._frames):
            # For a binary animation these files are also the editable source.
            raise OSError("Could not save all screen frames. Check the cache directory.")

    def _previews(self):
        """Round-trip the actual RGB565 output for the on-screen preview."""
        try:
            os.makedirs(self._folder, exist_ok=True)
        except OSError:
            # No preview, but the frames are still good and still uploadable.
            return
        for index, frame in enumerate(self._frames):
            if self._cancelled.is_set():
                return
            width, height, rgb = panel.decode_frame(frame)
            image = QImage(rgb, width, height, width * 3, QImage.Format_RGB888).copy()
            # A .bin has no Qt-readable source. Keep its original decoded
            # frames for subsequent crops, independently of later previews.
            if not self._images:
                self._sources.append(image)
            path = os.path.join(
                self._folder, f"{self._prefix}-{index}.png")
            if not image.save(path, "PNG"):
                unlink_all((*self._written, path))
                self._written = []
                return
            self._written.append(path)


class ScreenEncoder(QObject):
    """Authorize a result only for the last submitted revision."""
    completed = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.current = None
        self._queued = None
        self._revision = 0
        self.busy = False
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)
        parent.destroyed.connect(self.close)

    def submit(self, images, frame, encoded):
        self.discard()
        self.busy = True
        job = EncodeWorker(self._revision, images, frame.snapshot(),
                           QStandardPaths.writableLocation(QStandardPaths.CacheLocation),
                           self, encoded=encoded)
        job.done.connect(self._receive)
        job.finished.connect(self._finished)
        if self.current is None:
            self.current = job
            job.start()
        else:
            self._queued = job

    def discard(self):
        self._revision += 1
        self.busy = False
        if self._queued is not None:
            self._queued.deleteLater()
            self._queued = None
        if self.current is not None:
            self.current.cancel()

    @Slot(object)
    def _receive(self, result: Encoded):
        if result.revision != self._revision:
            unlink_all(result.previews)
            return
        # No worker touches its paths after emitting done. Mark the transfer
        # before invoking listeners, which can synchronously close the editor.
        self.current.transfer_previews()
        self.busy = False
        self.completed.emit(result)

    @Slot()
    def _finished(self):
        worker = self.sender()
        # A synchronous wait can overtake queued delivery of finished().
        if worker is None or worker is not self.current:
            return
        worker.deleteLater()
        self.current, self._queued = self._queued, None
        if self.current is not None:
            self.current.start()

    def wait(self, msecs=None):
        self.discard()
        worker = self.current
        if worker is None:
            return
        finished = worker.wait() if msecs is None else worker.wait(msecs)
        if finished:
            worker.remove_unclaimed_previews()
            worker.deleteLater()
            self.current = None

    @Slot()
    def close(self):
        self.wait()
