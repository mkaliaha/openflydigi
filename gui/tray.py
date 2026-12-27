# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop-owned tray icon and graceful background shutdown."""
from PySide6.QtCore import QEvent, QObject, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon

from flydigi import host_client
from flydigi.host import environment, services


def relay_labels(sessions):
    labels = {}
    for uid, record in sessions.items():
        pad = record.get("pad", {})
        labels[uid] = pad.get("nickname") or pad.get("model") or uid
    names = list(labels.values())
    return {uid: f"{name} ({uid})" if names.count(name) > 1 else name
            for uid, name in labels.items()}


def game_detection(*, stop):
    try:
        if stop:
            return host_client.set_detection(False)
        return host_client.detection()[0]
    except host_client.MissingHelper:
        if environment.is_flatpak():
            raise
        # A checkout can have standalone relays and no detector installed.
        # An older detector may still be running without a D-Bus helper.
        running = services.detector_state("is-active")
        if stop and running:
            raise
        return running


def stop_background(target, name=None):
    """Stop one feature or stop all and verify. Return failures for the window."""
    errors = []
    if target == "quit":
        try:
            if game_detection(stop=True):
                errors.append("Game auto mode is still running.")
        except (RuntimeError, OSError, ValueError) as exc:
            errors.append(f"Game auto mode: {exc}")

        try:
            targets = relay_labels(host_client.sessions())
        except (RuntimeError, OSError, ValueError) as exc:
            targets = {}
            errors.append(f"Could not list DualSense sessions: {exc}")
    else:
        targets = {target: name or target}

    for uid, label in targets.items():
        try:
            if not host_client.stop_relay(uid):
                errors.append(f"DualSense emulation for {label} did not stop.")
        except (RuntimeError, OSError, ValueError) as exc:
            errors.append(f"DualSense emulation for {label}: {exc}")

    if target == "quit":
        # A different frontend may have started something during shutdown.
        try:
            if game_detection(stop=False):
                errors.append("Game auto mode is still running.")
        except (RuntimeError, OSError, ValueError) as exc:
            errors.append(f"Could not verify game auto mode: {exc}")
        try:
            active = relay_labels(host_client.sessions())
            if active:
                errors.append("DualSense emulation still running: " + ", ".join(active.values()))
        except (RuntimeError, OSError, ValueError) as exc:
            errors.append(f"Could not verify DualSense sessions: {exc}")
    return list(dict.fromkeys(errors))


class DesktopTray(QObject):
    quitRequested = Signal()
    _finished = Signal(str, str)
    _sessions = Signal(object, str, object)

    def __init__(self, app, window, *, login_tray=False):
        super().__init__(window)
        self.app = app
        self.window = window
        self._restore_state = window.windowStates() & ~Qt.WindowState.WindowMinimized
        self._busy = False
        self._refreshing = False
        self._quitting = False
        self._quit_revision = -1
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._finished.connect(self._completed)
        self._sessions.connect(self._update_sessions)
        self._watch = QTimer(self)
        self._watch.setInterval(5000)
        self._watch.timeout.connect(self.refresh)

        icon = QApplication.windowIcon()
        if icon.isNull():
            icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        self.icon = QSystemTrayIcon(icon, self)
        self.icon.setToolTip("OpenFlydigi")
        self.menu = QMenu()
        self.menu.addAction("Open OpenFlydigi", self.show_window)
        self.menu.addSeparator()
        self._detection = self.menu.addAction("Checking game detection…", self._change_detection)
        self._detection.setEnabled(False)
        self._end_relays = self.menu.addSeparator()
        self._quit = self.menu.addAction("Stop everything and quit", self._request_quit)
        app.quitConfirmed.connect(self._quit_confirmed)
        self._relays = {}
        self._unavailable = QAction("DualSense sessions unavailable", self.menu)
        self.menu.insertAction(self._end_relays, self._unavailable)
        self._unavailable.setEnabled(False)
        self._unavailable.setVisible(False)
        self.icon.setContextMenu(self.menu)
        self.menu.aboutToShow.connect(self.refresh)
        self.icon.activated.connect(self._activated)
        self.icon.messageClicked.connect(self.show_window)
        app.setup.keepInTrayChanged.connect(self._apply_preference)
        app.setup.busyChanged.connect(self._setup_busy_changed)
        window.installEventFilter(self)
        # Autostart needs an icon even if the user normally quits on close.
        # The panel may still be starting. Qt registers the icon when it appears.
        self._login_wait = QTimer(self)
        self._login_wait.setSingleShot(True)
        self._login_wait.timeout.connect(self.refresh)
        if login_tray:
            self._login_wait.start(30_000)
        self._apply_preference(login_tray)

    def _apply_preference(self, login_tray=False):
        self.icon.setVisible(login_tray or self.app.setup.keepInTray)
        if self.icon.isVisible():
            self._watch.start()
            self.refresh()
        else:
            if self._watch.isActive() and not self.window.isVisible():
                self.show_window()
            self._watch.stop()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.WindowStateChange:
            # Some platforms replace the previous state when minimizing.
            states = self.window.windowStates()
            if states != Qt.WindowState.WindowMinimized:
                self._restore_state = states & ~Qt.WindowState.WindowMinimized
        if event.type() == QEvent.Type.Close and not self._quitting:
            # Keep the window alive until the same shutdown as the menu's
            # "Stop everything and quit" has finished and been verified.
            event.ignore()
            if self.icon.isVisible() and self.icon.isSystemTrayAvailable():
                self.window.finishNumberEdit()
                self.window.hide()
            else:
                self._request_quit()
            return True
        return False

    def refresh(self):
        if not self.icon.isVisible():
            return
        if not self.icon.isSystemTrayAvailable():
            if not self.window.isVisible() and not self._login_wait.isActive():
                self.show_window()
            return
        self._login_wait.stop()
        if self._refreshing or self._busy or self._quitting or self.app.setup.changingService:
            return
        self._refreshing = True

        def read():
            # A relay can be available even when the detector query fails.
            try:
                running = host_client.detection()[0]
            except Exception:
                running = None
            try:
                sessions = host_client.sessions()
            except Exception as exc:
                self._sessions.emit({}, str(exc), running)
            else:
                self._sessions.emit(sessions, "", running)

        self._pool.start(read)

    def _activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def show_window(self):
        self._login_wait.stop()
        if self.window.windowState() == Qt.WindowState.WindowMinimized:
            self.window.setWindowStates(self._restore_state)
        # QWindow.show() can reset a maximized window to its normal size.
        self.window.setVisible(True)
        if not self.app.setup.keepInTray:
            self._apply_preference()
        self.window.raise_()
        self.window.requestActivate()

    def _setup_busy_changed(self):
        if self.app.setup.changingService:
            self._detection.setEnabled(False)
        elif not self.app.setup.busy:
            self.refresh()

    def _show_detection(self, running):
        if running is None:
            self._detection.setText("Game detection unavailable — see Setup")
            self._detection.setEnabled(False)
            return
        self._detection.setData("stop" if running else "start")
        self._detection.setText("Stop game detection" if running else "Start game detection")
        self._detection.setEnabled(not self._busy and not self.app.setup.changingService)

    def _change_detection(self):
        # Send the action the user saw, even if another client changed the service.
        self._run_action(self._detection.data())

    @Slot(object, str, object)
    def _update_sessions(self, sessions, error, running):
        self._refreshing = False
        if not self.icon.isVisible():
            return
        if not self._busy:
            self._show_detection(running)
        labels = relay_labels(sessions)
        for uid in self._relays.keys() - labels.keys():
            action = self._relays.pop(uid)
            self.menu.removeAction(action)
            action.deleteLater()
        for uid, label in labels.items():
            if uid not in self._relays:
                action = QAction(self.menu)
                self.menu.insertAction(self._end_relays, action)
                action.triggered.connect(lambda checked=False, uid=uid: self._run_action(uid))
                self._relays[uid] = action
            action = self._relays[uid]
            action.setData(label)
            action.setText("Stop DualSense emulation — " + label.replace("&", "&&"))
            action.setEnabled(not self._busy and not error)
        self._unavailable.setVisible(bool(error))
        self._unavailable.setText(error or "DualSense sessions unavailable")

    def _request_quit(self):
        if self._busy:
            return
        self.app.navigation.requestQuit(self.show_window)

    @Slot(int)
    def _quit_confirmed(self, revision):
        if not self._busy and self.app.navigation.quitReviewValid(revision):
            self._quit_revision = revision
            self._run_action("quit")

    def _run_action(self, target):
        if self._busy:
            return
        self._busy = True
        name = self._relays[target].data() if target in self._relays else None
        for action in (self._detection, self._quit, *self._relays.values()):
            action.setEnabled(False)

        def run():
            try:
                if target in ("start", "stop"):
                    wanted = target == "start"
                    running = host_client.set_detection(wanted)
                    error = "" if running == wanted else f"Game detection did not {target}."
                else:
                    error = "\n".join(stop_background(target, name))
            except Exception as exc:
                error = f"Could not complete the tray action: {exc}"
            self._finished.emit(target, error)

        self._pool.start(run)

    @Slot(str, str)
    def _completed(self, target, error):
        self._busy = False
        if target in ("start", "stop") and not error:
            self._show_detection(target == "start")
        self._quit.setEnabled(True)
        for action in self._relays.values():
            action.setEnabled(not self._unavailable.isVisible())
        if target == "quit" and self.app.backgroundChangePending():
            error = (error + "\nA background service change is in progress. "
                     "Try again when it finishes.").strip()
        if target == "quit" and not error:
            # Stopping background services can take long enough for a new
            # draft to arrive, including the result of a macro recording.
            if not self.app.navigation.quitReviewValid(self._quit_revision):
                self._request_quit()
                return
            self._quitting = True
            self.quitRequested.emit()
            return
        self.refresh()
        self.app.devices.refresh()
        if target in ("start", "stop", "quit") and self.app.setup.loaded:
            self.app.setup.refresh()
        if error:
            self.show_window()
            self.app.device.error = error
        elif target in ("start", "stop"):
            message = "Game detection started." if target == "start" else "Game detection stopped."
            if self.window.isVisible():
                self.app.device.status = message
            else:
                self.icon.showMessage("OpenFlydigi", message)

    def shutdown(self):
        self._login_wait.stop()
        self._watch.stop()
        self.icon.hide()
        self._pool.waitForDone()
