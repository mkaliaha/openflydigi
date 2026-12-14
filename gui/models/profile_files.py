# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One ordered file queue per profile editor, independent of the HID queue."""
from dataclasses import dataclass

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot, Qt

from flydigi.codecs import legacy
from flydigi.codecs.legacy import macros
from flydigi.storage import legacy_profiles


@dataclass(frozen=True, eq=False)
class FileRequest:
    path: str
    restore: bool
    uid: str
    bank: int
    revision: int
    packed: bytes


@dataclass(frozen=True)
class FileResult:
    request: FileRequest
    data: bytes = b""
    error: str = ""


def restored_draft(request):
    """Adapt packed desktop backups to the reviewed controller's macro store."""
    blob = legacy_profiles.load(request.path)
    target = legacy.unpack_config(request.packed, request.bank)
    size = len(target.blob)
    accepted = [size]
    if size == legacy.PROFILE_BYTES and target.macro_store is not None:
        accepted.extend(size + length for length in macros.MACRO_STORE_SIZES)
    if len(blob) not in accepted:
        raise ValueError(f"That file is {len(blob)} bytes. This pad's profiles are "
                         f"{' or '.join(str(n) for n in accepted)}. Refusing to write it.")
    restored = legacy.unpack_config(blob, request.bank)
    if restored.proto_version != target.proto_version:
        raise ValueError("This backup uses a different profile format from the controller.")
    restored.validate_macros()
    if restored.macros_in_blob:
        restored.macro_store = None
    elif target.macro_store is not None:
        store = target.macro_store.empty_copy()
        if restored.macro_store is not None:
            source = restored.macro_store.blob
            if len(source) > len(store.blob):
                raise ValueError("This backup has a larger macro store than the controller.")
            end = min(len(source), macros.MACRO_STORE_DATA_BYTES)
            # Keep the target header and omit any extra transfer padding.
            store.blob[2:end] = source[2:end]
        restored.macro_store = store
        restored.validate_macros()
    restored.data_version = target.data_version
    return legacy.pack_config(restored)


class _Transfer(QRunnable):
    def __init__(self, request, completed):
        super().__init__()
        self.request = request
        self.completed = completed

    def run(self):
        try:
            if self.request.restore:
                result = FileResult(self.request, data=restored_draft(self.request))
            else:
                legacy_profiles.export(self.request.path, self.request.packed)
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
