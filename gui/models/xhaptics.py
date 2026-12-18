# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""App-owned xHaptics session and asynchronous host profile editor."""
import sys
import time

from PySide6.QtCore import QObject, Property, QProcess, QProcessEnvironment, QThreadPool, QTimer, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.codecs import renderer
from flydigi import xhaptics_diagnostics as diagnostics_store
from flydigi import xhaptics_desktop as desktop, xhaptics_games, xhaptics_profiles as profiles
from .playback_status import PlaybackStatus

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


def edit(game, selector, action, field, value, *, downloaded=""):
    with profiles.editing():
        # A concurrent refresh may replace the catalog between the write and
        # the editor readback. Resolve both against this operation's snapshot.
        packages = xhaptics_games.catalog(include_telemetry=True)
        profile = None
        if action == "add":
            profiles.add(field, value or None)
            game = field
        elif action == "auto":
            if value and field:
                desktop.set_racing_mode(selector, game, field)
            desktop.set_auto(selector, game, value)
        elif action == "racing":
            desktop.set_racing_mode(selector, game, value)
        elif action == "select":
            game = field
        elif action != "load":
            profile = profiles.Profile(game, packages=packages)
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
        titles, saved = desktop.titles(packages=packages)
        titles.insert(0, dict(key="default", label="Global defaults", process=""))
        selected = next((t for t in titles if t["key"] == game), titles[0])
        data = dict(titles=titles, saved=saved, game=selected["key"], process=selected["process"],
                    aliases=selected.get("processGameNames", ()),
                    auto=desktop.automatic(), choices=xhaptics_games.module_choices(),
                    catalogCount=sum(t["key"].isdecimal() for t in titles),
                    audioPackage=selected.get("audioPackage", False),
                    telemetry=selected.get("telemetry", False), racing=selected.get("racing", False),
                    racingInstalled=selected.get("racingInstalled", False),
                    racingSamples=selected.get("racingSamples", ""),
                    racingReady=selected.get("racingReady", False), modes=desktop.racing_modes())
        try:
            if profile is None or game != data["game"]:
                profile = profiles.Profile(data["game"], packages=packages)
            data["values"], data["overrides"] = profile.editor_values()
            data["inherited"] = profile.inherited
        except (ValueError, OSError, KeyError, TypeError) as exc:
            data["mixError"] = str(exc)
        if downloaded == "catalog":
            data["notice"] = f"Game list updated. {data['catalogCount']} games available."
        elif downloaded == "presets":
            data["notice"] = "Shared presets verified and installed."
        elif downloaded == "game" and data["racing"]:
            data["notice"] = "Balanced and Enhanced racing presets installed."
        elif downloaded == "game":
            package = xhaptics_games.select(packages, game)
            data["notice"] = ("Game tuning verified and installed." if package.override.is_file() else
                              "Game tuning verified. It matches the shared defaults.")
        return data


@QmlElement
class XHapticsModel(QObject):
    changed = Signal()
    playbackChanged = Signal()
    streamsChanged = Signal()
    diagnosticsChanged = Signal()
    _snapshot = Signal(str, object)
    _edited = Signal(object, str)
    _listed = Signal(object, str, str, object)
    refreshDevices = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._closed = False
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._edited.connect(self._apply)
        self._listed.connect(self._apply_streams)
        self._snapshot.connect(self._apply_snapshot)
        self._reading = False
        self._diagnostics = {}
        self._diagnostics_since = 0
        self._data = {}
        self._busy = self._listing = self._stopping = False
        self._playback = PlaybackStatus()
        self._streams = []
        self._serial = ""
        self._scanning = False
        self._voice = ""
        self._error = self._stream_error = self._status = ""
        self._selector = ""
        self._output = {}
        self._grips = self._triggers = self._ready = False
        self._download = QProcess(self)
        self._download.finished.connect(self._download_finished)
        self._download.errorOccurred.connect(self._download_failed)
        self._fetching = self._notice = ""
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
        mode = self._mode()
        return dict(self._data, busy=self._busy or bool(self._fetching), fetching=self._fetching,
                    notice=self._notice, mode=mode,
                    error=self._error or (self._data.get("mixError", "") if mode == "audio" else ""))

    def _mode(self):
        if not (self._data.get("racing") and self._triggers):
            return "audio"
        game = self._data["game"]
        default = "audio" if game in self._data["auto"].get(self._selector, []) else "balanced"
        return self._data["modes"].get(self._selector, {}).get(game, default)

    @Slot(str)
    def download(self, kind):
        """Use the verified CLI downloads without holding the profile lock during network I/O."""
        if self._closed or self._busy or self._fetching or self.running:
            return
        game = self._data.get("game", "")
        options = {"catalog": ["--xhaptics-list"], "presets": ["--xhaptics"]}
        if self._data.get("audioPackage") or self._data.get("racing"):
            options["game"] = ["--xhaptics-game", game]
        if kind not in options:
            return
        self._fetching = kind
        self._notice = self._error = ""
        self.changed.emit()
        self._download.start(sys.executable, [str(desktop.ROOT / "tools/fetch-configs"), *options[kind]])

    def _download_failed(self, error):
        if error == QProcess.FailedToStart:
            self._fetching = ""
            self._error = self._download.errorString()
            self.changed.emit()

    def _download_finished(self, code, status):
        kind, self._fetching = self._fetching, ""
        self._download.readAllStandardOutput()
        error = bytes(self._download.readAllStandardError()).decode(errors="replace").strip()
        if self._closed:
            return
        if code or status != QProcess.NormalExit:
            self._error = error.splitlines()[-1] if error else "Download failed. Try again."
            self.changed.emit()
            return
        self.change("load", "", None, downloaded=kind)

    @Property("QVariantMap", notify=streamsChanged)
    def sources(self):
        return dict(rows=self._streams, busy=self._listing, error=self._stream_error, voice=self._voice,
                    serial=self._serial)

    @Slot(str)
    def selectStream(self, serial):
        if not self.running and any(row["serial"] == serial for row in self._streams):
            self._serial = serial
            self.streamsChanged.emit()

    @Property(bool, notify=playbackChanged)
    def running(self):
        return self._process.state() != QProcess.NotRunning

    @Property("QVariantMap", notify=playbackChanged)
    def output(self):
        return self._output

    @Property(str, notify=playbackChanged)
    def status(self):
        return self._status

    @Property("QVariantMap", notify=diagnosticsChanged)
    def diagnostics(self):
        data = self._diagnostics
        if not data.get("status"):
            return data
        if self._diagnostics_since and data.get("startedAt", data.get("updatedAt", 0)) < self._diagnostics_since:
            return {}
        game = self._data.get("game")
        if game == "default":
            return data  # Global defaults also provides the controller-wide diagnostics view.
        preset = data.get("preset") or (None if str(data.get("stream", "")).startswith("UDP ") else "audio")
        if not game or preset != self._mode():
            return {}
        if "gameKey" in data:
            return data if data["gameKey"] == game else {}
        # Older helpers recorded only the display name or the raw key.
        labels = [t["label"] for t in self._data["titles"] if t["key"] == game]
        return data if data.get("game") == game or data.get("game") in labels else {}

    @Property(QUrl, constant=True)
    def logFolder(self):
        return QUrl.fromLocalFile(str(diagnostics_store.directory()))

    @Slot()
    def pollDiagnostics(self):
        if self._closed or self._reading or not self._selector:
            return
        self._reading = True
        selector = self._selector
        self._pool.start(lambda: self._snapshot.emit(selector, diagnostics_store.latest(selector)))

    @Slot(str, object)
    def _apply_snapshot(self, selector, data):
        self._reading = False
        if selector == self._selector and data != self._diagnostics:
            self._diagnostics = data
            self.diagnosticsChanged.emit()

    def target(self, selector, caps, ready):
        old = self._scope()
        changed = self._selector != selector
        if self._selector != selector:
            self._selector = selector
            self._diagnostics_since = 0
            self._diagnostics = {}
            self.diagnosticsChanged.emit()
            self.stop()
            self._output = {}
            self._status = ""
            self.playbackChanged.emit()
        self._ready = ready
        self._grips = caps.get("haptic_grip", False)
        self._triggers = caps.get("trigger_haptic", False)
        if self._scope() != old:
            self._selection_changed()
        if changed or self._scope() != old:
            self.changed.emit()

    @Slot(str, str, "QVariant")
    def change(self, action, field, value, *, downloaded=""):
        if self._closed or self._busy or self._fetching or (self.running and action in ("select", "add", "racing")):
            return
        if action == "auto" and self._data.get("racing") and self._triggers:
            field = self._mode()
        if action == "racing" and not (self._data.get("racing") and self._triggers):
            return
        self._notice = ""
        self._busy = True
        self.changed.emit()
        selector = self._selector
        game = self._data.get("game", "default")

        def run():
            try:
                result = edit(game, selector, action, field, value, downloaded=downloaded)
            except Exception as exc:
                self._edited.emit(None, str(exc))
            else:
                self._edited.emit(result, "")

        self._pool.start(run)

    def _scope(self):
        return (self._data.get("game", "default"), self._data.get("process", ""),
                self._data.get("aliases", ()), self._mode())

    def _selection_changed(self):
        self._diagnostics_since = 0
        self.diagnosticsChanged.emit()
        if not self.running and self._status:
            self._status = ""
            self.playbackChanged.emit()
        self._streams, self._serial, self._stream_error = [], "", ""
        self.streamsChanged.emit()
        self.pollStreams()

    @Slot(object, str)
    def _apply(self, data, error):
        old = self._scope()
        self._busy = False
        if data is not None:
            self._data = data
        self._error = error
        self._notice = data.get("notice", "") if data else ""
        if self._scope() != old:
            self._selection_changed()
        self.changed.emit()

    @Slot()
    def refresh(self):
        self.change("load", "", None)
        self._scan(check_voice=True)

    @Slot()
    def pollStreams(self):
        self._scan(check_voice=False)

    def _scan(self, *, check_voice):
        if self._closed or self._scanning or self.running or self._mode() != "audio":
            return
        scope = self._scope()
        self._scanning = True
        if check_voice:
            self._listing = True
            self.streamsChanged.emit()
        previous_voice = self._voice

        def run():
            voice = previous_voice
            if check_voice:
                try:
                    voice = desktop.voice_status()
                except Exception as exc:
                    voice = str(exc)
            game, process, aliases, _ = scope
            try:
                rows = desktop.streams(None if game == "default" else process or game, aliases)
            except Exception as exc:
                self._listed.emit([], str(exc), voice, scope)
            else:
                self._listed.emit(rows, "", voice, scope)

        self._pool.start(run)

    @Slot(object, str, str, object)
    def _apply_streams(self, rows, error, voice, scope):
        self._scanning = False
        changed = self._listing or voice != self._voice
        self._listing = False
        self._voice = voice
        if scope != self._scope():
            self.streamsChanged.emit()
            self.pollStreams()
            return
        if self.running or (not changed and rows == self._streams and error == self._stream_error):
            return
        self._streams, self._stream_error = rows, error
        # Never silently replace a chosen global stream with an unrelated app.
        if rows and (not self._serial or (scope[0] != "default"
                                         and not any(r["serial"] == self._serial for r in rows))):
            self._serial = rows[0]["serial"]
        self.streamsChanged.emit()

    @Slot(str, bool, bool)
    def start(self, serial, grips, triggers):
        if self._closed or self.running or not self._ready or self._busy or self._fetching:
            return
        if self._mode() != "audio":
            if not self._data.get("racingReady"):
                return
            source, grips, triggers = self._mode(), self._grips, self._triggers
        else:
            if not self._data.get("values") or not any(row["serial"] == serial for row in self._streams):
                return
            grips, triggers = grips and self._grips, triggers and self._triggers
            if not (grips or triggers):
                return
            source = self._serial = serial
        argv = desktop.command(self._selector, self._data["game"], source, grips, triggers)
        self._output = dict(serial=serial, grips=grips, triggers=triggers)
        self._diagnostics_since = time.time()
        self._playback = PlaybackStatus(serial if self._mode() == "audio" else "")
        self._status = self._playback.message
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert(renderer.EVENTS, "1")
        self._process.setProcessEnvironment(environment)
        self._process.start(argv[0], argv[1:])
        self.streamsChanged.emit()
        self.diagnosticsChanged.emit()
        self.playbackChanged.emit()

    def _started(self):
        if self._stopping:
            self._process.terminate()
        self.playbackChanged.emit()

    def _read(self, *, final=False):
        chunk = bytes(self._process.readAllStandardOutput())
        if self._stopping or self._closed or not self._output:
            return
        ready = self._playback.ready
        self._playback.receive(chunk, final=final)
        if not ready and self._playback.ready and not final:
            self.refreshDevices.emit()
        if not final and not self._stopping and self._output and self._status != self._playback.message:
            self._status = self._playback.message
            self.playbackChanged.emit()

    def _failed(self, error):
        if error == QProcess.FailedToStart:
            self._stopping = False
            self._deadline.stop()
            if self._closed or not self._output:
                return
            self._status = self._process.errorString()
            self.playbackChanged.emit()

    def _finished(self, code, _status):
        self._deadline.stop()
        self._read(final=True)
        if not self._output:
            self._status = ""
        elif self._stopping or not code:
            self._status = "Playback stopped"
        else:
            self._status = self._playback.finished(code)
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
        if self._download.state() != QProcess.NotRunning:
            self._download.kill()
            self._download.waitForFinished(1000)
        self.stop()
        if self.running and not self._process.waitForFinished(6000):
            self._process.kill()
            self._process.waitForFinished(1000)
        self._pool.waitForDone()
