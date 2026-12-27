# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""QML entry point.

The models reach QML as the `App` singleton of the OpenFlydigi module, not as context
properties. Importing `gui.app` is what registers the module -- the QmlElement
decorators run at import time -- so the import below is load-bearing even
though `App` is only named once here.

Registered types are also what lets qmllint check the QML: see
`tools/generate-qmltypes`.
"""
import fcntl
import hashlib
import os
from pathlib import Path
import socket
import sys

from PySide6.QtCore import QSocketNotifier, QStandardPaths, QUrl
from PySide6.QtGui import QIcon
from PySide6.QtQml import QQmlApplicationEngine, qmlTypeId
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

from flydigi.host import environment, templates
from gui import i18n, watchdog
from .app import App  # noqa: F401  -- registers the OpenFlydigi QML module
from .tray import DesktopTray

QML_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qml")

QML_MODULE = "OpenFlydigi"
QML_MODULE_MAJOR = 1
QML_MODULE_MINOR = 0

# Where a distribution keeps Kirigami. The system PySide6 finds these on its
# own; listing them makes an unusual layout (a Flatpak, a venv pointed at the
# system Qt) work without an environment variable.
SYSTEM_QML_PATHS = ("/usr/lib64/qt6/qml", "/usr/lib/qt6/qml", "/usr/lib/qml")


def build_engine(*, login_tray=False):
    """An engine with the Kirigami import paths set and i18n available."""
    engine = QQmlApplicationEngine()
    if login_tray:
        # Set before Kirigami constructs the window so it never flashes.
        engine.setInitialProperties({"visible": False})
    if not environment.APPIMAGE:
        for path in SYSTEM_QML_PATHS:
            if os.path.isdir(path) and path not in engine.importPathList():
                engine.addImportPath(path)
    # Kirigami's own components call i18n* and there is no KLocalizedContext to
    # be had from PySide6; without this they throw. See gui/i18n.py.
    i18n.install(engine)
    return engine


def app_singleton(engine):
    """The one `App`, created by the QML engine on first access."""
    return engine.singletonInstance(
        qmlTypeId(QML_MODULE, QML_MODULE_MAJOR, QML_MODULE_MINOR, "App"))


def _claim_desktop(launches: socket.socket, *, activate: bool = True) -> bool:
    """Queue an activation for the existing window or become the first launch."""
    runtime = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    if not runtime:
        raise OSError("No private runtime directory for OpenFlydigi")
    # Keep separate displays and mock sessions independent of the live desktop.
    display = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY", "")
    session = display + "\0" + os.environ.get("FLYDIGI_MOCK_BUS", "")
    key = hashlib.blake2s(os.fsencode(session), digest_size=8).hexdigest()
    path = Path(runtime) / f"openflydigi-{key}.sock"
    launches.setblocking(False)
    # Serialize stale socket recovery and bind. A second click during QML
    # startup can already enqueue a datagram before the event loop starts.
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if activate:
                launches.sendto(os.environb.get(b"XDG_ACTIVATION_TOKEN", b""), str(path))
            else:
                # A late login entry must never raise an existing window.
                launches.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError):
            path.unlink(missing_ok=True)
            launches.bind(str(path))
            return True
        except BlockingIOError:
            pass  # The running instance already has a full queue of activations.
        return False


def main():
    login_tray = templates.TRAY_ARG in sys.argv[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as launches:
        if not _claim_desktop(launches, activate=not login_tray):
            return 0
        try:
            return _run_desktop(launches, login_tray=login_tray)
        finally:
            Path(launches.getsockname()).unlink(missing_ok=True)


def _run_desktop(launches: socket.socket, *, login_tray: bool) -> int:
    # Must precede the first QQuickWindow, or Controls render in the default
    # style and look alien on a KDE desktop.
    QQuickStyle.setStyle("org.kde.desktop")

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("openflydigi")
    qt_app.setApplicationDisplayName("OpenFlydigi")
    qt_app.setOrganizationName("openflydigi")
    qt_app.setDesktopFileName("openflydigi")
    if environment.APPIMAGE:
        QIcon.setFallbackThemeName("breeze")
    qt_app.setWindowIcon(QIcon.fromTheme("input-gaming"))

    # Before the engine, so that loading the window is watched too. Creates
    # nothing and starts nothing unless FLYDIGI_STALL_WATCHDOG is set.
    watchdog.arm()

    engine = build_engine(login_tray=login_tray)
    engine.load(QUrl.fromLocalFile(os.path.join(QML_DIR, "Main.qml")))
    if not engine.rootObjects():
        print("Failed to load the QML interface", file=sys.stderr)
        return 1

    app = app_singleton(engine)
    tray = DesktopTray(app, engine.rootObjects()[0], login_tray=login_tray)

    def activate():
        try:
            token = launches.recv(4096)
        except BlockingIOError:
            return
        # Qt Wayland uses the launcher's token when showing or activating the window.
        if token:
            os.environb[b"XDG_ACTIVATION_TOKEN"] = token
        try:
            tray.show_window()
        finally:
            os.environ.pop("XDG_ACTIVATION_TOKEN", None)

    notifier = QSocketNotifier(launches.fileno(), QSocketNotifier.Type.Read)
    notifier.activated.connect(activate)
    tray.quitRequested.connect(qt_app.quit)
    qt_app.aboutToQuit.connect(tray.shutdown)
    qt_app.aboutToQuit.connect(app.shutdown)
    return qt_app.exec()


if __name__ == "__main__":
    sys.exit(main())
