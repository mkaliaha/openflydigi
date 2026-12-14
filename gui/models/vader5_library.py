# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local library management and active-slot requests for the Vader editor."""
from PySide6.QtCore import Signal, Slot

from flydigi.domain.devices import Driver
from .library import LibraryModel


class VaderLibraryModel(LibraryModel):
    deviceRequested = Signal(str, str)

    def __init__(self, parent):
        super().__init__(Driver.VADER5, parent)

    def reviewRestore(self, selector, slot, entry):
        self.restore(selector, slot, entry)
        return 0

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
                or "uid:" + pad.gpa6Config.source["uid"] != args["selector"]):
            return
        if action == "restore" and (pad.dirty or not any(
                entry["id"] == args["entry"] and entry.get("name") for entry in self.entries)):
            return
        # No notifications between checking the reviewed slot and sending
        # the request. Qt listeners can synchronously select another pad.
        self._message = ""
        if action == "backup":
            self.deviceRequested.emit("library-backup", args["name"])
        else:
            self.deviceRequested.emit("library-preview", args["entry"])
        self.changed.emit()
