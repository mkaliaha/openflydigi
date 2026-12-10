# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""App-owned xHaptics session and asynchronous host profile editor."""
from PySide6.QtCore import QObject, Property, QProcess, QThreadPool, QTimer, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi import xhaptics_desktop as desktop, xhaptics_games, xhaptics_profiles as profiles

QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1


def edit(game, selector, action, field, value):
    with profiles.editing():
        if action == "add":
            profiles.add(field, value or None)
            game = field
        elif action == "auto":
            desktop.set_auto(selector, game, value)
        elif action == "select":
            game = field
        elif action != "load":
            profile = profiles.Profile(game)
            if action == "set":
                profile.set({field: value})
            elif action == "reset":
                profile.reset([field] if field else [])
            elif action == "save":
                profile.save(field)
            elif action == "restore":
                profile.restore(field)
            else:
                raise ValueError("Unknown xHaptics action")
        titles, saved = desktop.titles()
        titles.insert(0, dict(key="default", label="Global defaults", process=""))
        selected = next((t for t in titles if t["key"] == game), titles[0])
        data = dict(titles=titles, saved=saved, game=selected["key"], process=selected["process"],
                    auto=desktop.automatic(), choices=xhaptics_games.module_choices())
        try:
            profile = profiles.Profile(data["game"])
            data["values"], data["overrides"] = profile.editor_values()
            data["inherited"] = profile.inherited
        except (ValueError, OSError, KeyError, TypeError) as exc:
            data["error"] = str(exc)
        return data


@QmlElement
class XHapticsModel(QObject):
    changed = Signal()
    playbackChanged = Signal()
    streamsChanged = Signal()
    _edited = Signal(object, str)
    _listed = Signal(object, str, str)
    refreshDevices = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._closed = False
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._edited.connect(self._apply)
        self._listed.connect(self._apply_streams)
        self._data = {}
        self._busy = self._listing = self._stopping = False
        self._capturing = False
        self._streams = []
        self._voice = ""
        self._error = self._stream_error = self._status = self._log = ""
        self._selector = ""
        self._output = {}
        self._grips = self._triggers = self._ready = False
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.MergedChannels)
        self._process.readyReadStandardOutput.connect(self._read)
        self._process.finished.connect(self._finished)
        self._process.errorOccurred.connect(self._failed)
        self._process.started.connect(self._started)
        self._deadline = QTimer(self, singleShot=True, interval=6000)
        self._deadline.timeout.connect(self._process.kill)

    @Property("QVariantMap", notify=changed)
    def editor(self):
        return dict(self._data, busy=self._busy, error=self._error or self._data.get("error", ""))

    @Property("QVariantMap", notify=streamsChanged)
    def sources(self):
        return dict(rows=self._streams, busy=self._listing, error=self._stream_error, voice=self._voice)

    @Property(bool, notify=playbackChanged)
    def running(self):
        return self._process.state() != QProcess.NotRunning

    @Property("QVariantMap", notify=playbackChanged)
    def output(self):
        return self._output

    @Property(str, notify=playbackChanged)
    def status(self):
        return self._status

    def target(self, selector, caps, ready):
        if self._selector != selector:
            self._selector = selector
            self.stop()
            self._output = {}
            self._status = ""
            self.playbackChanged.emit()
        self._ready = ready
        self._grips = caps.get("haptic_grip", False)
        self._triggers = caps.get("trigger_haptic", False)

    @Slot(str, str, "QVariant")
    def change(self, action, field, value):
        if self._busy or (self.running and action in ("select", "add")):
            return
        self._busy = True
        self.changed.emit()
        selector = self._selector
        game = self._data.get("game", "default")

        def run():
            try:
                result = edit(game, selector, action, field, value)
            except Exception as exc:
                self._edited.emit(None, str(exc))
            else:
                self._edited.emit(result, "")

        self._pool.start(run)

    @Slot(object, str)
    def _apply(self, data, error):
        self._busy = False
        if data is not None:
            self._data = data
        self._error = error
        self.changed.emit()

    @Slot()
    def refresh(self):
        self.change("load", "", None)
        if self._listing or self.running:
            return
        self._listing = True
        self.streamsChanged.emit()

        def run():
            try:
                voice = desktop.voice_status()
            except Exception as exc:
                voice = str(exc)
            try:
                rows = desktop.streams()
            except Exception as exc:
                self._listed.emit([], str(exc), voice)
            else:
                self._listed.emit(rows, "", voice)

        self._pool.start(run)

    @Slot(object, str, str)
    def _apply_streams(self, rows, error, voice):
        self._voice = voice
        self._streams, self._stream_error = rows, error
        self._listing = False
        self.streamsChanged.emit()

    @Slot(str, bool, bool)
    def start(self, serial, grips, triggers):
        if (self.running or not self._ready or self._busy or not self._data.get("values")
                or not any(row["serial"] == serial for row in self._streams)):
            return
        grips, triggers = grips and self._grips, triggers and self._triggers
        if not (grips or triggers):
            return
        argv = desktop.command(self._selector, self._data["game"], serial, grips, triggers)
        self._output = dict(serial=serial, grips=grips, triggers=triggers)
        self._log = ""
        self._capturing = False
        self._status = "Starting playback…"
        self._process.start(argv[0], argv[1:])
        self.playbackChanged.emit()

    def _started(self):
        if self._stopping:
            self._process.terminate()
        self.playbackChanged.emit()

    def _read(self):
        chunk = bytes(self._process.readAllStandardOutput()).decode(errors="replace")
        self._log = (self._log + chunk)[-3000:]
        if not self._stopping and chunk:
            if not self._capturing and "Capturing " in self._log:
                self._capturing = True
                self.refreshDevices.emit()
            self._status = self._log.strip()
            self.playbackChanged.emit()

    def _failed(self, error):
        if error == QProcess.FailedToStart:
            self._stopping = False
            self._deadline.stop()
            self._status = self._process.errorString()
            self.playbackChanged.emit()

    def _finished(self, code, _status):
        self._deadline.stop()
        self._read()
        if not self._output:
            self._status = ""
        elif self._stopping or not code:
            self._status = "Playback stopped"
        else:
            self._status = self._log.strip() or f"Playback exited with status {code}"
        self._stopping = False
        self.playbackChanged.emit()
        self.refreshDevices.emit()

    @Slot()
    def stop(self):
        if self.running and not self._stopping:
            self._stopping = True
            self._status = "Stopping playback…"
            self._deadline.start()
            if self._process.state() == QProcess.Running:
                self._process.terminate()
            self.playbackChanged.emit()

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self.stop()
        if self.running and not self._process.waitForFinished(6000):
            self._process.kill()
            self._process.waitForFinished(1000)
        self._pool.waitForDone()
