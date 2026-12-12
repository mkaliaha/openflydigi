# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Load the bindings and QML plugins required by the offscreen suites."""
from PySide6.QtCore import QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtQuickTest import QUICK_TEST_MAIN_WITH_SETUP
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

app = QApplication([])
QQuickStyle.setStyle("org.kde.desktop")
engine = QQmlEngine()
component = QQmlComponent(engine)
component.setData(b"""
import QtQuick
import QtTest
import org.kde.kirigami as Kirigami
import org.kde.kirigamiaddons.formcard as FormCard
import org.kde.desktop as Desktop
QtObject {}
""", QUrl())
if not component.isReady():
    raise SystemExit(component.errorString())
