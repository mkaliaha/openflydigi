# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Profile storage adapters and the cached handle’s restore transaction."""
from dataclasses import dataclass

from flydigi.application.restore import preview
from flydigi.domain.devices import Driver
from flydigi.runtime.library import LibraryRequest

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot


class LibraryModel(QObject):
    changed = Signal()
    entriesChanged = Signal()
    requested = Signal(object)

    def __init__(self, driver, parent):
        super().__init__(parent)
        self._driver = driver
        self._pending = None
        self._packages = {}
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
        if not self._busy:
            self._send(LibraryRequest(self._driver, action, **args))

    def _send(self, request):
        self._pending = request
        self._busy = True
        if request.action != "list":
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
        self._submit("backup", selector=selector, slot=slot, name=name.strip())

    @Slot(object, list, str)
    def receive(self, request, entries, message):
        if request is not self._pending or request is None:
            return
        self._pending = None
        self.finished(entries, message)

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
        self._packages = {}
        rows = []
        for entry in entries:
            row = dict(entry)
            self._packages[row["id"]] = row.pop("package", None)
            rows.append(row)
        return rows

    @property
    def restoring(self):
        return False

    def reviewRestore(self, selector, slot, entry):
        raise NotImplementedError


@dataclass(frozen=True)
class RestoreReview:
    request: LibraryRequest
    profile_revision: int
    lighting_revision: int


class ApexLibraryModel(LibraryModel):
    """The prompt reviews a specific entry, destination and playback issues."""

    def __init__(self, parent=None):
        super().__init__(Driver.APEX6, parent)
        self._review = None
        self._review_id = 0
        self._active = None
        self._profile = self._lighting = None

    def bind(self, profile, lighting):
        self._profile = profile
        self._lighting = lighting

    @property
    def restoring(self):
        return self._active is not None

    def _destination(self, selector, slot):
        profile, lights = self._profile, self._lighting
        if (profile is None or not profile.gpa6Controller.ready
                or profile.dirty or lights.dirty or not lights.canWrite):
            return None
        snapshot = profile.reviewedSnapshot
        if snapshot is None or (selector, slot) != ("uid:" + snapshot.uid, snapshot.slot):
            return None
        return snapshot

    @Slot(str, int, str, result=int)
    def reviewRestore(self, selector, slot, entry):
        self._review = None
        package = self._packages.get(entry)
        if self._busy or package is None:
            return 0
        destination = self._destination(selector, slot)
        if destination is None:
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
        request = LibraryRequest(self._driver, "restore", selector=selector, slot=slot, entry=entry, preview=reviewed)
        self._review = RestoreReview(request, self._profile.generation, self._lighting.revision)
        notes = ["The mapping will be converted to the destination format."] if reviewed.converted else []
        self._review_text = "\n".join(notes + [issue.message for issue in reviewed.issues])
        return self._review_id

    @Slot(int, result=str)
    def reviewWarnings(self, review_id):
        return self._review_text if self.validReview(review_id) else ""

    def cancelReview(self, review_id):
        if self._review_id == review_id:
            self._review = None

    def _same_revision(self, review):
        return (review.profile_revision == self._profile.generation
                and review.lighting_revision == self._lighting.revision)

    def validReview(self, review_id):
        if self._busy or self._review is None or self._review_id != review_id:
            return False
        request = self._review.request
        return (self._same_revision(self._review)
                and self._packages.get(request.entry) == request.preview.package
                and self._destination(request.selector, request.slot) is request.preview.plan.before)

    @Slot(int)
    def restore(self, review_id):
        # Consume only the original review. Close the other editor write
        # gates before any request can reach the ordered device queue.
        if not self.validReview(review_id):
            self.cancelReview(review_id)
            return
        self._active, self._review = self._review, None
        self._profile.setRestoreActive(True)
        self._lighting.setRestoreActive(True)
        self._send(self._active.request)

    @Slot(str, object)
    def restored(self, selector, snapshot):
        review = self._active
        if review is None or (selector, snapshot.slot) != (review.request.selector, review.request.slot):
            return
        profile, lights = self._profile, self._lighting
        if profile.reviewedSnapshot is not review.request.preview.plan.before:
            return
        if not self._same_revision(review) or profile.dirty or lights.dirty:
            profile.requireReload(snapshot.slot)
            self._message = "New edits were kept. Reload the restored profile before applying them."
            return
        # Install both verified domains before unlocking. A queued reload
        # would leave a window for Save against the previous controller bytes.
        profile.profileLoaded(snapshot.slot, snapshot, snapshot.name)

    def finished(self, entries, message):
        if self._active is not None:
            if self._message:
                message = (message + " " + self._message).strip()
            self._active = None
            self._profile.setRestoreActive(False)
            self._lighting.setRestoreActive(False)
        super().finished(entries, message)
