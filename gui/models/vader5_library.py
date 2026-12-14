# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local library management and active-slot requests for the Vader editor."""
from PySide6.QtCore import Signal, Slot
from PySide6.QtQml import QmlElement

from .library import LibraryModel

QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
class VaderLibraryModel(LibraryModel):
    deviceRequested = Signal(str, str)

    @Slot(str, int, str)
    def restore(self, selector, slot, entry):
        # Vader presents a separate preview before confirmation.
        self._submit("restore", selector=selector, slot=slot, entry=entry)

    def _submit(self, action, **args):
        if action not in ("backup", "restore"):
            return super()._submit(action, **args)

        # The parent owns all live requests, including cancellation when
        # a receiver changes identity. Local files work without a device.
        pad = self.parent()
        if (self.busy or not pad.editable or pad.slot - 1 != args["slot"]
                or "uid:" + pad.nativeConfig.source["uid"] != args["selector"]):
            return
        if action == "restore" and (pad.dirty or not any(
                entry["id"] == args["entry"] and entry.get("name") for entry in self.entries)):
            return
        self._message = ""
        self.changed.emit()
        if action == "backup":
            self.deviceRequested.emit("library-backup", args["name"])
        else:
            self.deviceRequested.emit("library-preview", args["entry"])
