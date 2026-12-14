# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One profile library filtered by the selected controller's package format."""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

from ..coordinators.gpa6 import Gpa6Controller
from .library import LibraryModel

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


@dataclass(frozen=True)
class Collection:
    label: str
    controller: Gpa6Controller
    store: LibraryModel
    note: str = ""


@QmlElement
@QmlUncreatable("Provided by App")
class ProfileCatalog(QObject):
    """Keep local actions on the original collection across modal dialogs.

    Selection determines compatibility. A profile can be copied to another
    compatible pad, but device actions always use the selected full UUID.
    """

    changed = Signal()
    entriesChanged = Signal()
    epochChanged = Signal()
    previewOpened = Signal()

    def __init__(self, devices, collections, parent):
        super().__init__(parent)
        self._devices = devices
        self._collections = tuple(collections)
        self._index = 0
        self._epoch = self._number = 0
        self._target = self._review = None
        self._reading = False
        for collection in self._collections:
            collection.store.entriesChanged.connect(partial(self._listed, collection))
            collection.store.changed.connect(self.changed)
            collection.controller.changed.connect(self._sync)
        devices.currentChanged.connect(self._sync)
        devices.padChanged.connect(self._sync)
        self._sync()

    def _listed(self, collection):
        # A late result for another format must not reset the visible picker.
        if collection is self._current:
            self.entriesChanged.emit()

    @property
    def _current(self):
        return self._collections[self._index]

    def _selection(self):
        if self._devices.currentCode and not self._devices.currentIsDock:
            for index, collection in enumerate(self._collections):
                owner = collection.controller
                if owner.active:
                    return index, self._devices.pad, owner.session.generation
        return None

    def _sync(self):
        target = self._selection()
        if target != self._target:
            self._target = target
            self._switch(target[0] if target else self._index)
        else:
            self.changed.emit()

    def _switch(self, index):
        self.cancelReview(self._number)
        self._reading = False
        self._index = index
        self._epoch += 1
        self.epochChanged.emit()
        self.entriesChanged.emit()
        self.changed.emit()

    @Property(int, notify=epochChanged)
    def epoch(self):
        return self._epoch

    @Property("QStringList", constant=True)
    def families(self):
        return [collection.label for collection in self._collections]

    @Property(int, notify=epochChanged)
    def familyIndex(self):
        return self._index

    @Property(str, notify=epochChanged)
    def note(self):
        return self._current.note

    @Property(bool, notify=epochChanged)
    def canChoose(self):
        return self._target is None

    @Slot(int)
    def selectFamily(self, index):
        if self.canChoose and index in range(len(self._collections)) and index != self._index:
            self._switch(index)

    @Property("QVariantList", notify=entriesChanged)
    def entries(self):
        return self._current.store.entries

    @Property(bool, notify=changed)
    def busy(self):
        return self._current.store.busy or (not self.canChoose and self._current.controller.busy)

    @Property(str, notify=changed)
    def message(self):
        if self._reading and self._current.controller.message:
            return self._current.controller.message
        return self._current.store.message

    @Property(int, notify=changed)
    def slot(self):
        owner = self._current.controller
        if (not self.canChoose and owner.connected and owner.loaded and not owner.reloadRequired
                and self._devices.pad == "uid:" + owner.session.uid):
            return owner.slot
        return 0

    @Property(bool, notify=changed)
    def dirty(self):
        return not self.canChoose and self._current.controller.dirty

    @Property(bool, notify=changed)
    def canBackup(self):
        return bool(self.slot and self._current.controller.ready and not self.busy
                    and not self._current.controller.restoring)

    @Property(bool, notify=changed)
    def canRestore(self):
        return self.canBackup and not self.dirty

    @property
    def restoring(self):
        return any(collection.store.restoring for collection in self._collections)

    @Slot()
    def refresh(self):
        self._reading = False
        self._current.store.refresh()

    def _matches(self, epoch):
        return epoch == self._epoch and self._selection() == self._target

    @Slot(int, QUrl)
    def importFile(self, epoch, url):
        if self._matches(epoch):
            self._reading = False
            self._current.store.importFile(url)

    @Slot(int, str, QUrl)
    def exportFile(self, epoch, entry, url):
        if self._matches(epoch):
            self._reading = False
            self._current.store.exportFile(entry, url)

    @Slot(int, str)
    def remove(self, epoch, entry):
        if self._matches(epoch):
            self._reading = False
            self._current.store.remove(entry)

    @Slot(int, str)
    def backup(self, epoch, name):
        if self._matches(epoch) and self.canBackup:
            self._reading = True
            self._current.store.backup(self._devices.pad, self.slot - 1, name)

    @Slot(int, str, result=int)
    def reviewRestore(self, epoch, entry):
        if not self._matches(epoch) or not self.canRestore:
            return 0
        self.cancelReview(self._number)
        self._reading = True
        store = self._current.store
        review = store.reviewRestore(self._devices.pad, self.slot - 1, entry)
        if not review:
            # A worker may instead open a reviewed preview on Controller.
            return 0
        if not self._matches(epoch):
            store.cancelReview(review)
            return 0
        self._number += 1
        self._review = store, review
        return self._number

    def validReview(self, number):
        if number != self._number or not self._review or not self.canRestore:
            return False
        store, review = self._review
        return store is self._current.store and store.validReview(review)

    @Slot(int, result=str)
    def reviewWarnings(self, number):
        if not self.validReview(number):
            return ""
        store, review = self._review
        return store.reviewWarnings(review)

    def cancelReview(self, number):
        if number == self._number and self._review:
            store, review = self._review
            self._review = None
            store.cancelReview(review)

    def restore(self, number):
        if self.validReview(number):
            store, review = self._review
            self._review = None
            store.restore(review)
