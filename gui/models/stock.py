# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Common stock picker rows and cancellable fetch-stock processes."""

import os
import signal
import sys

from PySide6.QtCore import QObject, QProcess, Signal

from flydigi.host.environment import ROOT

NEW_SESSION = getattr(getattr(QProcess, "UnixProcessFlag", None), "CreateNewSession", None)


def edition_rows(current, cached, names, sizes, unit):
    divisor = {"KiB": 1024, "MiB": 1 << 20}[unit]
    return [
        dict(sku=sku, name=names[sku], current=sku == current,
             downloaded=sku in cached, size=f"{sizes[sku] / divisor:.1f} {unit}")
        for sku in sorted(sizes, key=lambda sku: sku != current)
    ]


class StockDownload(QObject):
    """Fetch through the installed CLI. Each editor verifies its own cached file."""

    finished = Signal(int, str)

    def __init__(self, tool, parent):
        super().__init__(parent)
        self.tool = tool
        self.sku = None
        self._process = None

    def start(self, sku):
        self.cancel()
        self.sku = sku
        process = self._process = QProcess(self)
        # Keep the CLI and its curl child together for selection changes and shutdown.
        if NEW_SESSION is not None:
            process.setUnixProcessParameters(NEW_SESSION)
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._error)
        process.start(sys.executable, [os.path.join(ROOT, "tools", self.tool),
                                       "fetch-stock", str(sku)])

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self._finished(1, QProcess.CrashExit)

    def _finished(self, code, status):
        process = self.sender()
        process.deleteLater()
        if process is not self._process:
            return
        sku, self.sku = self.sku, None
        self._process = None
        message = ""
        if code or status != QProcess.NormalExit:
            error = bytes(process.readAllStandardError()).decode(errors="replace").strip()
            message = "Stock download failed. " + (error.splitlines()[-1] if error else process.errorString())
        self.finished.emit(sku, message)

    def cancel(self, *, wait=False):
        process, self._process = self._process, None
        self.sku = None
        if process is None:
            return
        pid = process.processId()
        if pid > 0 and NEW_SESSION is not None:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                process.kill()  # The child may still be starting.
        else:
            process.kill()
        if wait:
            process.waitForFinished(1000)
