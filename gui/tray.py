# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop-owned tray icon and graceful background shutdown."""
from PySide6.QtCore import QEvent, QObject, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon

from flydigi import host_client, setup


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
        if setup.is_flatpak():
            raise
        # A checkout can have standalone relays and no detector installed.
        # An older detector may still be running without a D-Bus helper.
        running = setup.detector_state("is-active")
        if stop and running:
            raise
        return running


def stop_background(target, name=None):
    """Stop one feature or stop all and verify. Return failures for the window."""
    errors = []
    if target in ("detection", "quit"):
        try:
            if game_detection(stop=True):
                errors.append("Game auto mode is still running.")
        except (RuntimeError, OSError, ValueError) as exc:
            errors.append(f"Game auto mode: {exc}")

    if target == "detection":
        return errors

    if target == "quit":
        try:
            targets = relay_labels(host_client.sessions(include_hid=True))
        except (RuntimeError, OSError, ValueError) as exc:
            targets = {}
            errors.append(f"Could not list DualSense sessions: {exc}")
    else:
        targets = {target: name or target}

    for uid, label in targets.items():
        try:
            if not host_client.stop_relay(uid, include_hid=True):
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
            active = relay_labels(host_client.sessions(include_hid=True))
            if active:
                errors.append("DualSense emulation still running: " + ", ".join(active.values()))
        except (RuntimeError, OSError, ValueError) as exc:
            errors.append(f"Could not verify DualSense sessions: {exc}")
    return list(dict.fromkeys(errors))


class DesktopTray(QObject):
    quitRequested = Signal()
    _finished = Signal(str, str)
    _sessions = Signal(object, str)

    def __init__(self, app, window):
        super().__init__(window)
        self.app = app
        self.window = window
        self._busy = False
        self._refreshing = False
        self._quitting = False
        self._quit_revision = -1
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._finished.connect(self._stopped)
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
        self.menu.addAction("Open OpenFlydigi", self._show_window)
        self.menu.addSeparator()
        self._detection = self.menu.addAction("Stop game auto mode", lambda: self._stop("detection"))
        self._end_relays = self.menu.addSeparator()
        self._quit = self.menu.addAction("Stop everything and quit", self._request_quit)
        app.trayQuitConfirmed.connect(self._quit_confirmed)
        self._relays = {}
        self._unavailable = QAction("DualSense sessions unavailable", self.menu)
        self.menu.insertAction(self._end_relays, self._unavailable)
        self._unavailable.setEnabled(False)
        self._unavailable.setVisible(False)
        self.icon.setContextMenu(self.menu)
        self.menu.aboutToShow.connect(self.refresh)
        self.icon.activated.connect(self._activated)
        self.icon.messageClicked.connect(self._show_window)
        app.setup.keepInTrayChanged.connect(self._apply_preference)
        window.installEventFilter(self)
        self._apply_preference()

    def _apply_preference(self):
        self.icon.setVisible(self.app.setup.keepInTray)
        if self.app.setup.keepInTray:
            self._watch.start()
            self.refresh()
        else:
            if self._watch.isActive() and not self.window.isVisible():
                self._show_window()
            self._watch.stop()

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.Close and not self._quitting and
                self.icon.isVisible() and self.icon.isSystemTrayAvailable()):
            event.ignore()
            self.window.hide()
            return True
        return False

    def refresh(self):
        if not self.app.setup.keepInTray:
            return
        if not self.icon.isSystemTrayAvailable():
            if not self.window.isVisible():
                self._show_window()
            return
        if self._refreshing or self._busy or self._quitting:
            return
        self._refreshing = True

        def read():
            try:
                sessions = host_client.sessions(include_hid=True)
            except Exception as exc:
                self._sessions.emit({}, str(exc))
            else:
                self._sessions.emit(sessions, "")

        self._pool.start(read)

    def _activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self._show_window()

    def _show_window(self):
        if self.window.windowState() == Qt.WindowState.WindowMinimized:
            self.window.showNormal()
        else:
            self.window.show()
        self.window.raise_()
        self.window.requestActivate()

    @Slot(object, str)
    def _update_sessions(self, sessions, error):
        self._refreshing = False
        if not self.app.setup.keepInTray:
            return
        labels = relay_labels(sessions)
        for uid in self._relays.keys() - labels.keys():
            action = self._relays.pop(uid)
            self.menu.removeAction(action)
            action.deleteLater()
        for uid, label in labels.items():
            if uid not in self._relays:
                action = QAction(self.menu)
                self.menu.insertAction(self._end_relays, action)
                action.triggered.connect(lambda checked=False, uid=uid: self._stop(uid))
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
        self.window.finishNumberEdit()
        if self.app.screen.busy:
            self._show_window()
            self.app.device.error = "Wait for the screen upload to finish before quitting."
        elif self.app.vader5.writing:
            self._show_window()
            self.app.device.error = "Wait for the Vader 5 Pro write to finish before quitting."
        elif self.app.needsDiscard:
            # Ask before stopping services. Cancelling leaves the game alone.
            self._show_window()
            self.app.confirmTrayQuitRequested.emit()
        else:
            self._quit_confirmed(self.app.draftRevision)

    @Slot(int)
    def _quit_confirmed(self, revision):
        if (not self._busy and revision == self.app.draftRevision
                and not self.app.screen.busy and not self.app.vader5.writing):
            self._quit_revision = revision
            self._stop("quit")

    def _stop(self, target):
        if self._busy:
            return
        self._busy = True
        name = self._relays[target].data() if target in self._relays else None
        for action in (self._detection, self._quit, *self._relays.values()):
            action.setEnabled(False)

        def run():
            try:
                error = "\n".join(stop_background(target, name))
            except Exception as exc:
                error = f"Could not complete the tray action: {exc}"
            self._finished.emit(target, error)

        self._pool.start(run)

    @Slot(str, str)
    def _stopped(self, target, error):
        self._busy = False
        self._detection.setEnabled(True)
        self._quit.setEnabled(True)
        for action in self._relays.values():
            action.setEnabled(not self._unavailable.isVisible())
        if target == "quit" and self.app.backgroundChangePending():
            error = (error + "\nA background service change is in progress. "
                     "Try again when it finishes.").strip()
        if target == "quit" and not error:
            # Stopping background services can take long enough for a new
            # draft to arrive, including the result of a macro recording.
            if (self.app.screen.busy or self.app.vader5.writing
                    or (self.app.needsDiscard and self._quit_revision != self.app.draftRevision)):
                self._request_quit()
                return
            self._quitting = True
            self.quitRequested.emit()
            return
        self.refresh()
        self.app.devices.refresh()
        if target in ("detection", "quit") and self.app.setup.loaded:
            self.app.setup.refresh()
        if error:
            self._show_window()
            self.app.device.error = error
        elif target == "detection":
            if self.window.isVisible():
                self.app.device.status = "Game auto mode stopped."
            else:
                self.icon.showMessage("OpenFlydigi", "Game auto mode stopped.")

    def shutdown(self):
        self._watch.stop()
        self.icon.hide()
        self._pool.waitForDone()
