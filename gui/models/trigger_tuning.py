# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Edit shared Apex 5 trigger settings, outside the device queue."""
from PySide6.QtCore import QObject, Property, QThreadPool, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.domain import trigger_tuning as tuning
from flydigi.storage import trigger_tuning as store

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
class TriggerTuningModel(QObject):
    changed = Signal()
    selectionChanged = Signal()
    saved = Signal(bool)
    _completed = Signal(object, str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        pool = self._pool
        self.destroyed.connect(lambda: pool.waitForDone())
        self._completed.connect(self._finish)
        self._index = list(tuning.EFFECTS).index(0x25)
        self._busy = False
        self._error = ""
        self._saved = None
        self._draft = tuning.DEFAULTS

    @property
    def _kind(self):
        return list(tuning.EFFECTS)[self._index]

    @Property("QStringList", constant=True)
    def names(self):
        return [f"{name} (0x{kind:02X})" for kind, (name, _) in tuning.EFFECTS.items()]

    @Property(int, notify=selectionChanged)
    def index(self):
        return self._index

    @index.setter
    def index(self, value):
        if 0 <= value < len(tuning.EFFECTS) and self._index != value:
            self._index = value
            self.selectionChanged.emit()
            self.changed.emit()

    @Property("QVariantList", notify=selectionChanged)
    def fields(self):
        return [dict(field._asdict(), requiresRelease=field in (tuning.MARGIN, tuning.GAP))
                for field in tuning.EFFECTS[self._kind][1] if field != tuning.RELEASE]

    @Property("QVariantList", constant=True)
    def delayFields(self):
        return [dict(field._asdict(), requiresRelease=False) for field in tuning.DELAYS]

    def _values(self, profile):
        effect = tuning.document(profile)["effects"][f"{self._kind:02x}"]
        return {**effect, **{key: getattr(profile, key) for key in tuning.DELAY_KEYS}}

    @Property("QVariantMap", notify=changed)
    def values(self):
        return self._values(self._draft)

    @Property("QVariantMap", notify=selectionChanged)
    def defaults(self):
        return self._values(tuning.DEFAULTS)

    @Property(bool, notify=changed)
    def dirty(self):
        return self._saved is not None and self._draft != self._saved

    @Property(bool, notify=changed)
    def ready(self):
        return self._saved is not None and not self._busy

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property(str, notify=changed)
    def error(self):
        return self._error

    @Slot(str, int)
    def edit(self, key, value):
        if not self.ready:
            return
        data = tuning.document(self._draft)
        if key in tuning.DELAY_KEYS:
            data[key] = value
        else:
            data["effects"][f"{self._kind:02x}"][key] = bool(value) if key == tuning.RELEASE.key else value
        try:
            self._draft = tuning.parse(data)
            self._error = ""
        except ValueError as exc:
            self._error = str(exc)
        self.changed.emit()

    @Slot(bool)
    def reset(self, all_effects):
        if self.ready:
            if all_effects:
                self._draft = tuning.DEFAULTS
            else:
                data = tuning.document(self._draft)
                del data["effects"][f"{self._kind:02x}"]
                self._draft = tuning.parse(data)
            self.changed.emit()

    @Slot()
    def reload(self):
        if not self._busy:
            self._submit(None)

    @Slot()
    def save(self):
        if self.ready and self.dirty:
            self._submit(self._draft)

    def _submit(self, draft):
        self._busy = True
        self.changed.emit()
        base = self._saved

        def run():
            try:
                if draft is None:
                    current = store.load()
                else:
                    store.save(draft, expected=base)
                    current = draft
                self._completed.emit(current, "", draft is not None)
            except (ValueError, OSError) as exc:
                self._completed.emit(None, str(exc), draft is not None)

        self._pool.start(run)

    @Slot(object, str, bool)
    def _finish(self, result, error, saving):
        self._busy = False
        self._error = error
        if result is not None:
            self._saved = self._draft = result
        self.changed.emit()
        if saving:
            self.saved.emit(not error)
