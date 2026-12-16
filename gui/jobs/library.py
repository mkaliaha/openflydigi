# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Schedule file and controller work and return the result to the original collection."""
from __future__ import annotations

from dataclasses import dataclass

from flydigi.application.restore import preview
from flydigi.storage.catalog import Catalog
from flydigi.runtime.library import LibraryRequest, LibraryTransaction

from . import reports
from .base import Task
from .executor import DeviceExecutor
from .requests import BackupPreview


def _refresh(transaction: LibraryTransaction, message: str) -> reports.LibraryFinished:
    """Return a fresh listing even after a failed action, keeping invalid entries removable."""
    entries = []
    try:
        entries = transaction.entries()
        for row in entries:
            row["label"] = row.get("name") or f"Invalid package · {row['id']}"
        entries.sort(key=lambda row: (row["label"].casefold(), row["id"]))
    except (OSError, ValueError) as exc:
        message += f" Could not read the library: {exc}"
    return reports.LibraryFinished(transaction.request, entries, message.strip())


@dataclass(frozen=True)
class LocalLibrary(Task):
    """Offline actions never depend on the selected controller or its lifetime."""
    request: LibraryRequest
    needs_ready = False

    def reject(self, publish):
        publish(reports.LibraryFinished(self.request, [], "Profile library operation cancelled."))

    def run(self, io: DeviceExecutor) -> None:
        transaction = LibraryTransaction(self.request)
        try:
            transaction.local()
            message = {"import": "Profile imported without controller settings.",
                       "export": "Profile exported.",
                       "remove": "Library entry removed."}.get(self.request.action, "")
        except FileExistsError:
            message = "That file already exists. Choose a new name."
        except (KeyError, OSError, ValueError) as exc:
            message = f"Profile library: {exc}"
        io.publish(_refresh(transaction, message))


@dataclass(frozen=True)
class PreviewBackup(Task):
    """Review a full backup against the immutable destination without opening a device."""
    request: BackupPreview
    needs_ready = False

    def reject(self, publish):
        publish(reports.BackupPreviewed(self.request, None, "Backup preview cancelled."))

    def run(self, io: DeviceExecutor):
        request = self.request
        try:
            package = Catalog(request.driver).load_backup(request.filename)
            reviewed = preview(package, request.baseline)
        except (ValueError, OSError) as exc:
            io.publish(reports.BackupPreviewed(request, None, f"Could not preview backup. {exc}"))
        else:
            io.publish(reports.BackupPreviewed(request, reviewed, ""))
