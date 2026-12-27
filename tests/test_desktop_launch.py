#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Launch the desktop again while its real window and worker are running."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_shell import QApplication, QSystemTrayIcon, Qt, gui_main, host_client, pump
from PySide6.QtCore import QTimer


class DesktopLaunch(unittest.TestCase):
    def setUp(self):
        runtime = tempfile.TemporaryDirectory()
        self.addCleanup(runtime.cleanup)
        self.runtime = Path(runtime.name)
        environment = patch.dict(os.environ, XDG_RUNTIME_DIR=runtime.name)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("XDG_ACTIVATION_TOKEN", None)

    def launch(self, token="", *, login=False):
        args = ["--login-tray"] if login else []
        subprocess.run([sys.executable, "-m", "gui", *args], cwd=Path(__file__).resolve().parents[1],
                       env=dict(os.environ, XDG_ACTIVATION_TOKEN=token), check=True, timeout=10)

    def test_relaunch_activates_the_same_window(self):
        run = QApplication.exec

        def exercise():
            qt = QApplication.instance()
            root = next(w for w in qt.topLevelWindows() if w.objectName() == "mainWindow")
            tray = root.findChild(gui_main.DesktopTray)
            try:
                worker = tray.app.thread
                self.assertFalse(tray.icon.isVisible())
                self.assertTrue(root.isVisible())
                self.assertEqual(root.windowState(), Qt.WindowState.WindowNoState)
                root.resize(920, 740)
                size = root.size()

                def reopen(state=Qt.WindowState.WindowNoState, token=""):
                    self.launch(token)
                    pump(qt, 2)
                    self.assertTrue(root.isVisible())
                    self.assertEqual(root.windowState(), state)
                    if state == Qt.WindowState.WindowNoState:
                        self.assertEqual(root.size(), size)
                    self.assertIs(tray.app.thread, worker)

                with patch.object(root, "requestActivate", wraps=root.requestActivate) as focus:
                    # The first request arrives before Qt starts dispatching events.
                    reopen()
                    root.showMinimized()
                    reopen()
                    root.showMaximized()
                    reopen(Qt.WindowState.WindowMaximized)
                    root.showMinimized()
                    reopen(Qt.WindowState.WindowMaximized)
                    root.showNormal()
                    tray.app.setup.keepInTray = True
                    root.close()
                    self.launch(login=True)
                    pump(qt, 2)
                    self.assertFalse(root.isVisible())
                    tokens = []
                    root.visibleChanged.connect(
                        lambda: tokens.append(os.environ.get("XDG_ACTIVATION_TOKEN")))
                    reopen(token="menu-activation")
                    self.assertTrue(tray.icon.isVisible())
                    self.assertIn("menu-activation", tokens)
                    self.assertNotIn("XDG_ACTIVATION_TOKEN", os.environ)
                    self.assertEqual(focus.call_count, 5)
                tray.app.setup.keepInTray = False
                QTimer.singleShot(0, root.close)
                timeout = QTimer()
                timeout.setSingleShot(True)
                timeout.timeout.connect(lambda: qt.exit(1))
                timeout.start(5000)
                result = run()
                self.assertIsNone(tray.app.thread)
                return result
            finally:
                if tray.app.thread is not None:
                    tray.shutdown()
                    tray.app.shutdown()

        with (patch.object(QApplication, "exec", staticmethod(exercise)),
              patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True),
              patch.object(host_client, "detection", return_value=(False, False)),
              patch.object(host_client, "set_detection", return_value=False) as stop,
              patch.object(host_client, "sessions", return_value={})):
            self.assertEqual(gui_main.main(), 0)
            stop.assert_called_once_with(False)
        self.assertFalse(list(self.runtime.glob("*.sock")))

    def test_launch_recovers_after_a_crash(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as previous:
            self.assertTrue(gui_main._claim_desktop(previous))
            self.launch("while-loading")
            self.assertEqual(previous.recv(4096), b"while-loading")
        # Abrupt exits close the descriptor but leave its pathname behind.
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as replacement:
            self.assertTrue(gui_main._claim_desktop(replacement))
            self.assertEqual(len(list(self.runtime.glob("*.sock"))), 1)


if __name__ == "__main__":
    unittest.main()
