# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT
"""Observe an actual packaged window and exercise its Setup model in the test VM."""
import builtins
import os
from pathlib import Path
import sys
import traceback


def watch_window():
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtGui import QFontDatabase, QIcon
    from PySide6.QtQml import QQmlComponent, qmlEngine
    from PySide6.QtWidgets import QApplication

    original = QApplication.exec

    def check():
        try:
            from gui.main import DesktopTray, QML_DIR, app_singleton

            appdir = Path(os.environ["APPDIR"])
            assert appdir.is_mount()
            window = next(w for w in QApplication.topLevelWindows() if w.objectName() == "mainWindow")
            engine = qmlEngine(window)
            result = Path(os.environ["APPIMAGE_TEST_RESULT"])
            setup = app_singleton(engine).setup
            if setup.busy:
                QTimer.singleShot(100, check)
                return
            if "APPIMAGE_TEST_LOGIN" in os.environ:
                assert not window.isVisible() and window.findChild(DesktopTray).icon.isVisible()
                from flydigi import host_client
                expected = os.environ["APPIMAGE_TEST_LOGIN"] == "on"
                assert setup.startOnLaunch == expected
                assert host_client.detection() == [expected, False]
                # Exercise the other preference on the next fresh launch.
                setup.startOnLaunch = not expected
                result.write_text("mounted tray login passed\n")
                QApplication.quit()
                return
            assert window.isVisible()
            pages = sorted((Path(QML_DIR) / "pages").glob("*.qml"))
            assert pages and QFontDatabase.families() and QIcon.hasThemeIcon("list-add")
            for icon in ("security-high", "input-gaming", "dialog-warning"):
                assert not QIcon.fromTheme(icon).pixmap(32, 32).isNull(), icon
            for page in pages:
                component = QQmlComponent(engine, QUrl.fromLocalFile(str(page)))
                if not component.isReady():
                    raise RuntimeError(component.errorString())

            if "APPIMAGE_TEST_SETUP" not in os.environ:
                from flydigi import dsmode
                # Exercise the desktop's actual subprocess path while its mount is live.
                relay = dsmode.start(log=None, extra=("--help",))
                assert Path(relay.args[0]) == appdir / "usr/libexec/openflydigi/tools/flydigi-ds5"
                assert relay.wait(timeout=30) == 0
                result.write_text("mounted desktop passed\n")
                QApplication.quit()
                return
            actions = iter([setup.installDesktop, setup.installRules, setup.installUnit])

            def advance():
                if setup.busy:
                    QTimer.singleShot(100, advance)
                    return
                action = next(actions, None)
                if action:
                    print(f'Testing Setup action: {action.__name__}', flush=True)
                    action()
                    QTimer.singleShot(100, advance)
                elif setup.desktopInstalled and setup.rulesInstalled and setup.unitInstalled:
                    result.write_text("mounted desktop and Setup passed\n")
                    QApplication.quit()
                else:
                    print("Setup failed its installation checks", file=sys.stderr)
                    QApplication.exit(1)

            def failed(message):
                print(message, file=sys.stderr)
                QApplication.exit(1)

            setup.failed.connect(failed)
            advance()
        except Exception:
            traceback.print_exc()
            QApplication.exit(1)

    def start():
        QTimer.singleShot(100, check)
        return original()

    QApplication.exec = staticmethod(start)


if sys.argv[0].endswith("/desktop.py"):
    original_import = builtins.__import__

    def observe_entry(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "gui.main":
            # The real entry point has now selected its Fontconfig library.
            builtins.__import__ = original_import
            watch_window()
        return original_import(name, globals, locals, fromlist, level)

    builtins.__import__ = observe_entry
