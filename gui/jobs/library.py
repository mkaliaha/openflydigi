# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared offline profile files and the selected Apex controller transaction."""
from __future__ import annotations

from dataclasses import dataclass

from flydigi import gpa6
from flydigi.domain.devices import Driver
from flydigi.drivers import apex_profiles
from flydigi.storage.catalog import Catalog
from flydigi.storage.native import Library

from flydigi.runtime import gpa6_jobs as jobs
from . import reports
from .base import Task
from .executor import DeviceExecutor
from flydigi.runtime.gpa6_sessions import ApexSession
from .requests import LibraryRequest

def _refresh(catalog: Catalog, message: str) -> reports.LibraryFinished:
    """Return a fresh listing even after a failed action, keeping invalid entries removable."""
    entries = []
    try:
        # Apex previews use the original immutable package. Vader captures
        # its preview separately when the user chooses the restore action.
        entries = catalog.library.list(include_packages=catalog.driver is Driver.APEX6)
        for row in entries:
            row["label"] = row.get("name") or f"Invalid package · {row['id']}"
        entries.sort(key=lambda row: (row["label"].casefold(), row["id"]))
    except (OSError, ValueError) as exc:
        message += f" Could not read the library: {exc}"
    return reports.LibraryFinished(catalog.driver, entries, message.strip())


def _local_action(store: Library, request: LibraryRequest) -> str:
    if request.action == "list":
        return ""
    if request.action == "import":
        store.import_file(request.path)
        return "Profile imported without controller settings."
    if request.action == "export":
        store.export(request.entry, request.path)
        return "Profile exported."
    if request.action == "remove":
        store.remove(request.entry)
        return "Library entry removed."
    raise ValueError("Unknown library operation.")


@dataclass(frozen=True)
class LocalLibrary(Task):
    """Offline actions never depend on the selected controller or its lifetime."""
    driver: Driver
    request: LibraryRequest
    needs_ready = False

    def __post_init__(self):
        if self.driver is not Driver.APEX6 and self.driver is not Driver.VADER5:
            raise ValueError("Unsupported profile library format.")

    def reject(self, publish):
        publish(reports.LibraryFinished(self.driver, [], "Profile library operation cancelled."))

    def run(self, io: DeviceExecutor) -> None:
        catalog = Catalog(self.driver)
        try:
            message = _local_action(catalog.library, self.request)
        except FileExistsError:
            message = "That file already exists. Choose a new name."
        except (KeyError, OSError, ValueError) as exc:
            message = f"Profile library: {exc}"
        io.publish(_refresh(catalog, message))


@dataclass(frozen=True)
class ApexLibrary(Task):
    """A backup or reviewed restore must stay bound to the selected pad."""
    drain_on_retirement = True
    request: LibraryRequest

    def reject(self, publish):
        publish(reports.LibraryFinished(Driver.APEX6, [], "The selected controller changed."))

    def run(self, io: DeviceExecutor):
        request = self.request
        catalog = Catalog(Driver.APEX6)
        action = request.action
        publish = catalog.publisher("restore")

        selector, slot = request.selector, request.slot
        try:
            if action not in ("backup", "restore"):
                raise ValueError("Unknown controller library operation.")
            pad = apex_profiles.Apex6(io._native_target(selector), selector[4:])
            if action == "backup":
                read = jobs.NativeRequest(Driver.APEX6, pad.uid, jobs.Read())
                snapshot = jobs.dispatch(read, ApexSession(pad)).snapshot
                catalog.add(snapshot, expected_slot=slot, name=request.name or None)
                message = f"Profile {slot + 1} backed up."
            else:
                io._require_verified_native(selector[4:])
                review = request.preview
                if review is None:
                    raise ValueError("Library entry changed. Review it again before restoring.")
                catalog.require_entry(request.entry, review.package)
                if review.plan.before.slot != slot:
                    raise ValueError("Restore destination or scope changed. Review the current profile.")
                job = jobs.NativeRequest(Driver.APEX6, pad.uid, jobs.Restore(review))
                session = ApexSession(pad, publish_recovery=publish, check_cancelled=io.check_cancelled)
                verified = jobs.dispatch(job, session).snapshot
                message = f"Restored {review.package.contents.name} to Profile {slot + 1}."
                io.publish(reports.LibraryRestored(selector, verified))
        except Exception as exc:
            if action == "restore" and isinstance(exc, gpa6.ReloadRequired):
                io._native_uncertain(selector[4:], slot)
            message = f"Profile library: {exc}"
        if publish.path is not None:
            message += f" Recovery copy: {publish.path}"
        io.publish(_refresh(catalog, message))
