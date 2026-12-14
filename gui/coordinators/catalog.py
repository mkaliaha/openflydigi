# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Own the game catalog download until its QThread has exited."""
from PySide6.QtCore import QObject, QThread, Signal, Slot

from flydigi import games


class FetchThread(QThread):
    """Downloading the game list blocks; keep it off the UI thread.

    Its own thread rather than the device worker's: that one is busy with
    blocking HID traffic, and a slow download would sit behind a config read.
    """

    done = Signal(object, str)

    def run(self):
        try:
            self.done.emit(games.fetch_gamelist(), "")
        except Exception as exc:              # network, JSON, permissions
            self.done.emit(None, str(exc))


class Catalog(QObject):
    changed = Signal()

    def __init__(self, games_model, device):
        super().__init__()
        self._games = games_model
        self._device = device
        self._fetch = None

    @property
    def busy(self):
        return self._fetch is not None

    def shutdown(self):
        if self._fetch is not None:
            # Queued finished delivery is not guaranteed during shutdown.
            self._fetch.wait()
            self._fetch = None

    @Slot()
    def fetch(self):
        """Download the game list from Flydigi's public API.

        The only time this application contacts them, and only when asked.
        """
        if self._fetch is not None:
            return
        self._fetch = FetchThread()
        self._fetch.done.connect(self.fetched)
        self._fetch.finished.connect(self._fetch_finished)
        self._fetch.start()
        self.changed.emit()

    @Slot()
    def _fetch_finished(self):
        if self.sender() is self._fetch:
            self._fetch = None
            self.changed.emit()

    @Slot(object, str)
    def fetched(self, entries, error):
        if self.sender() is not None and self.sender() is not self._fetch:
            return
        if error:
            self._device.error = f"Could not update the game list: {error}"
            return
        self._games.setGames(entries or [])
        self._device.status = f"Game list updated: {self._games.count} games"
