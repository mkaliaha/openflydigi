# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One controller-wide editor for both native GPA6 transaction owners."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

from flydigi.application.settings import SettingChange
from flydigi.codecs.gpa6.blocks import global_config
from flydigi.domain.native import Snapshot
from flydigi.domain.settings import GLOBAL_VALUES, validate_global

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

RESOLUTIONS = GLOBAL_VALUES["stick_resolution"]
REPORT_RATES = GLOBAL_VALUES["usb_report_rate_hz"]


@dataclass(frozen=True)
class SettingsView:
    """A projection of the owner's verified RAM 1 and outstanding requests."""
    uid: str = ""
    editable: bool = False
    values: dict[str, int | bool] = field(default_factory=dict)
    wanted: dict[str, int | bool] = field(default_factory=dict)

    @classmethod
    def from_snapshot(cls, snapshot: Snapshot | None, *, editable: bool,
                      change: SettingChange | None = None) -> SettingsView:
        if snapshot is None or snapshot.slot is None or 1 not in snapshot.blocks():
            return cls()
        raw = snapshot.block(1)
        if raw[:2] != bytes((1, snapshot.slot)):
            return cls()
        try:
            values = global_config(raw, snapshot.source()["format_versions"][0])
        except ValueError:
            # Unknown formats are still inspectable as raw captures.
            return cls()
        return cls(snapshot.uid, editable, {name: values[name] for name in GLOBAL_VALUES},
                   {change.name: change.value} if change else {})


@QmlElement
@QmlUncreatable("Provided by the selected controller")
class Gpa6SettingsModel(QObject):
    """Show confirmed values throughout an edit, even after a rejected write.

    A controller's existing session owns selection, cancellation and recovery.
    Take a fresh view at submission so an old projection never authorizes I/O.
    """

    changed = Signal()

    def __init__(self, parent: QObject, read: Callable[[], SettingsView],
                 submit: Callable[[SettingChange], None], reject: Callable[[str], None]) -> None:
        super().__init__(parent)
        self._read = read
        self._submit = submit
        self._reject = reject
        self._view = SettingsView()

    @Slot()
    def sync(self) -> None:
        view = self._read()
        if view != self._view:
            self._view = view
            self.changed.emit()

    @Property(bool, notify=changed)
    def editable(self) -> bool:
        return self._view.editable

    @Property("QVariantMap", notify=changed)
    def values(self) -> dict[str, int | bool]:
        return self._view.values.copy()

    @Property("QStringList", notify=changed)
    def pending(self) -> list[str]:
        return list(self._view.wanted)

    @Property(int, notify=changed)
    def sleepMinutes(self) -> int:
        return self._view.values.get("sleep_time", 0)

    @Property(int, constant=True)
    def sleepMax(self) -> int:
        return GLOBAL_VALUES["sleep_time"][-1]

    @Property("QStringList", constant=True)
    def resolutionNames(self) -> list[str]:
        return [f"{n}-bit" for n in RESOLUTIONS]

    @Property("QStringList", constant=True)
    def rateNames(self) -> list[str]:
        return [f"{n} Hz" for n in REPORT_RATES]

    @Property(int, notify=changed)
    def resolutionIndex(self) -> int:
        value = self._view.values.get("stick_resolution")
        return RESOLUTIONS.index(value) if value in RESOLUTIONS else -1

    @Property(int, notify=changed)
    def rateIndex(self) -> int:
        value = self._view.values.get("usb_report_rate_hz")
        return REPORT_RATES.index(value) if value in REPORT_RATES else -1

    @Slot(str, int)
    def choose(self, name: str, index: int) -> None:
        if name in ("stick_resolution", "usb_report_rate_hz"):
            options = GLOBAL_VALUES[name]
            if 0 <= index < len(options):
                self.write(name, options[index])

    @Slot(str, "QVariant")
    def write(self, name: str, value: int | bool) -> None:
        view = self._read()
        if not view.editable:
            return
        try:
            validate_global(name, value)
        except ValueError as exc:
            self._reject(str(exc))
            return
        # A second edit can supersede an in-flight request on a queue which
        # permits coalescing. A profile transaction instead locks its editor.
        if value != view.wanted.get(name, view.values[name]):
            self._submit(SettingChange(view.uid, name, value))
