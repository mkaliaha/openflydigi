# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Profile files and single-use restore approvals for one GPA6 controller."""
from dataclasses import dataclass

from flydigi.application.restore import preview
from flydigi.runtime.gpa6_jobs import Backup, Restore
from flydigi.runtime.library import LibraryRequest

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot


@dataclass(frozen=True)
class RestoreReview:
    operation: Restore
    revision: int


class LibraryModel(QObject):
    changed = Signal()
    entriesChanged = Signal()
    requested = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self._controller = controller
        self._review = None
        self._review_id = 0
        self._pending = None
        self._packages = {}
        self._entries = []
        self._message = ""

    @Property("QVariantList", notify=entriesChanged)
    def entries(self):
        return self._entries

    @Property(bool, notify=changed)
    def busy(self):
        return self._pending is not None

    @Property(str, notify=changed)
    def message(self):
        return self._message

    def _submit(self, action, **args):
        if not self.busy:
            request = LibraryRequest(self._controller.driver, action, **args)
            self._pending = request
            if action != "list":
                self._message = ""
            self.changed.emit()
            self.requested.emit(request)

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
        destination = self._destination(selector, slot)
        if not self.busy and destination is not None:
            self._start(Backup(slot, name=name.strip(), baseline=destination))

    def _start(self, operation):
        self._pending = operation
        self._message = ""
        submit = self._controller.backup if isinstance(operation, Backup) else self._controller.submit_restore
        if submit(operation) is None:
            self._pending = None
            self._message = "The selected controller changed or is busy."
        self.changed.emit()

    @Slot(object, object, str, bool)
    def settled(self, job, snapshot, message, reload_required):
        if job.operation is not self._pending:
            return
        self._pending = None
        owner = self._controller
        if snapshot is not None and owner.session.uid == job.uid and owner.reloadRequired:
            message = owner.message or message
        self._message = message or "Profile library operation cancelled."
        self.refresh()

    @Slot(object, list, str)
    def receive(self, request, entries, message):
        if request is not self._pending or request is None:
            return
        self._pending = None
        entries = self._rows(entries)
        if self._entries != entries:
            self._entries = entries
            self.entriesChanged.emit()
        if message:
            self._message = message
        self.changed.emit()

    def _rows(self, entries):
        self._packages = {}
        rows = []
        for entry in entries:
            row = dict(entry)
            self._packages[row["id"]] = row.pop("package", None)
            rows.append(row)
        return rows

    @property
    def restoring(self):
        return isinstance(self._pending, Restore)

    def _destination(self, selector, slot):
        owner = self._controller
        if not owner.ready:
            return None
        snapshot = owner.session.baseline
        if (selector, slot) != ("uid:" + snapshot.uid, snapshot.slot):
            return None
        return snapshot

    @Slot(str, int, str, result=int)
    def reviewRestore(self, selector, slot, entry):
        self._review = None
        package = self._packages.get(entry)
        if self.busy or package is None:
            return 0
        destination = self._destination(selector, slot)
        if destination is None or self._controller.dirty:
            self._message = "The selected controller changed or is busy. Reload the profile before restoring."
            self.changed.emit()
            return 0
        try:
            reviewed = preview(package, destination)
        except ValueError as exc:
            self._message = f"Incompatible backup or profile changed before restore. {exc}"
            self.changed.emit()
            return 0
        self._review_id += 1
        owner = self._controller
        self._review = RestoreReview(Restore(reviewed, entry), owner.revision)
        notes = ["The mapping will be converted to the destination format."] if reviewed.converted else []
        self._review_text = "\n".join(notes + [issue.message for issue in reviewed.issues])
        return self._review_id

    @Slot(int, result=str)
    def reviewWarnings(self, review_id):
        return self._review_text if self.validReview(review_id) else ""

    def cancelReview(self, review_id):
        if self._review_id == review_id:
            self._review = None

    def validReview(self, review_id):
        review = self._review
        if self.busy or review is None or self._review_id != review_id:
            return False
        owner = self._controller
        op = review.operation
        return (owner.ready and not owner.dirty
                and owner.session.baseline is op.baseline
                and owner.revision == review.revision
                and self._packages.get(op.entry) == op.review.package)

    @Slot(int)
    def restore(self, review_id):
        if not self.validReview(review_id):
            self.cancelReview(review_id)
            return
        review, self._review = self._review, None
        self._start(review.operation)
