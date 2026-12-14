# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Schedule file and controller work and return the result to the original collection."""
from __future__ import annotations

from dataclasses import dataclass

from flydigi import gpa6
from flydigi.runtime.library import LibraryRequest, LibraryTransaction

from . import reports
from .base import Task
from .executor import DeviceExecutor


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
class SelectedLibrary(Task):
    """A backup or reviewed restore must stay bound to the selected pad."""
    drain_on_retirement = True
    request: LibraryRequest

    def reject(self, publish):
        publish(reports.LibraryFinished(self.request, [], "The selected controller changed."))

    def run(self, io: DeviceExecutor):
        request = self.request
        transaction = LibraryTransaction(request)
        pad = None
        try:
            pad = io._gpa6_target(request.selector)
            if request.action == "restore":
                io._require_verified_gpa6(pad.uid)
            verified = transaction.selected(pad, io.check_cancelled)
            if request.action == "backup":
                message = f"Profile {request.slot + 1} backed up."
            else:
                message = f"Restored {request.preview.package.contents.name} to Profile {request.slot + 1}."
                io.publish(reports.LibraryRestored(request.selector, verified))
        except Exception as exc:
            if pad is not None and request.action == "restore" and isinstance(exc, gpa6.ReloadRequired):
                io._gpa6_uncertain(pad.uid, request.slot)
            message = f"Profile library: {exc}"
        if transaction.recovery.path is not None:
            message += f" Recovery copy: {transaction.recovery.path}"
        io.publish(_refresh(transaction, message))
