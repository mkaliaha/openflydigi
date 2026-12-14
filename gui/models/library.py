# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""The portable Apex 6 library is available even before a controller connects."""
from copy import deepcopy

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement

QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1


class LibraryModel(QObject):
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

    @Slot(list, str)
    def finished(self, entries, message):
        entries = self._rows(entries)
        if self._entries != entries:
            self._entries = entries
            self.entriesChanged.emit()
        if message:
            self._message = message
        self._busy = False
        self.changed.emit()

    def _rows(self, entries):
        return entries


@QmlElement
class ProfileLibraryModel(LibraryModel):
    """The prompt reviews a specific entry, destination and playback issues."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._issues = {}
        self._review = None
        self._review_id = 0

    def _rows(self, entries):
        self._issues = {}
        rows = []
        for entry in entries:
            row = dict(entry)
            self._issues[row["id"]] = tuple(row.pop("playback_issues", ()))
            rows.append(row)
        return rows

    @Slot(str, int, str, bool, result=int)
    def reviewRestore(self, selector, slot, entry, measured):
        self._review = None
        current = next((e for e in self._entries if e["id"] == entry), None)
        if self._busy or not current or "blocks" not in current:
            return 0
        warnings = self._issues[entry] if measured else ()
        self._review_id += 1
        self._review = dict(
            selector=selector, slot=slot, entry=entry,
            description={k: deepcopy(current[k]) for k in ("name", "source", "blocks")},
            issues=tuple(issue.identity for issue in warnings))
        self._review_text = "\n".join(issue.message for issue in warnings)
        return self._review_id

    @Slot(int, result=str)
    def reviewWarnings(self, review_id):
        return self._review_text if self._review is not None and review_id == self._review_id else ""

    @Slot(int)
    def restore(self, review_id):
        # Consume exactly the review that opened the prompt. Never rebuild
        # it from a refreshed combo box, or use its translated text as a key.
        if self._busy or self._review is None or self._review_id != review_id:
            return
        reviewed, self._review = self._review, None
        self._submit("restore", **reviewed)
