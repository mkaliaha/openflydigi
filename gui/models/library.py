# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""The portable Apex 6 library is available even before a controller connects."""
from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement

QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
class ProfileLibraryModel(QObject):
    changed = Signal()
    entriesChanged = Signal()
    requested = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries = []
        self._busy = False
        self._message = ""

    @Property("QVariantList", notify=entriesChanged)
    def entries(self):
        return self._entries

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property(str, notify=changed)
    def message(self):
        return self._message

    def _submit(self, action, **args):
        if self._busy:
            return
        self._busy = True
        if action != "list":
            self._message = ""
        self.changed.emit()
        self.requested.emit(dict(action=action, **args))

    @Slot()
    def refresh(self):
        self._submit("list")

    @Slot(QUrl)
    def importFile(self, url):
        self._submit("import", path=url.toLocalFile())

    @Slot(str, QUrl)
    def exportFile(self, entry, url):
        self._submit("export", entry=entry, path=url.toLocalFile())

    @Slot(str)
    def remove(self, entry):
        self._submit("remove", entry=entry)

    @Slot(str, int, str)
    def backup(self, selector, slot, name):
        self._submit("backup", selector=selector, slot=slot, name=name.strip())

    @Slot(str, int, str, str)
    def restore(self, selector, slot, entry, warnings=""):
        blocks = next((e.get("blocks") for e in self._entries if e["id"] == entry), None)
        self._submit("restore", selector=selector, slot=slot, entry=entry, blocks=blocks, warnings=warnings)

    @Slot(list, str)
    def finished(self, entries, message):
        if self._entries != entries:
            self._entries = entries
            self.entriesChanged.emit()
        if message:
            self._message = message
        self._busy = False
        self.changed.emit()
