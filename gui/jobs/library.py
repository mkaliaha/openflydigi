# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared offline profile files and the selected Apex controller transaction."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from flydigi import gpa6
from flydigi.codecs.gpa6.profiles import ProfileConfig
from flydigi.domain.devices import Driver
from flydigi.drivers import apex_profiles
from flydigi.storage import apex6 as apex_library, vader5_library

from . import gpa6 as jobs, reports
from .base import Task
from .executor import DeviceExecutor
from .gpa6_sessions import ApexSession
from .requests import LibraryRequest

Store = Union[apex_library.Library, vader5_library.Library]


def _refresh(store: Store, message: str) -> reports.LibraryFinished:
    """Return a fresh listing even after a failed action, keeping invalid entries removable."""
    entries = []
    try:
        # Apex previews use the original immutable package. Vader captures
        # its preview separately when the user chooses the restore action.
        if isinstance(store, apex_library.Library):
            driver = Driver.APEX6
            entries = store.list(include_packages=True)
        else:
            driver = Driver.VADER5
            entries = store.list()
        for row in entries:
            row["label"] = row.get("name") or f"Invalid package · {row['id']}"
        entries.sort(key=lambda row: (row["label"].casefold(), row["id"]))
    except (OSError, ValueError) as exc:
        message += f" Could not read the library: {exc}"
    return reports.LibraryFinished(driver, entries, message.strip())


def _local_action(store: Store, request: LibraryRequest) -> str:
    if request.action == "list":
        return ""
    if request.action == "import":
        # Strictly use the chosen format's decoder. The Vader importer can
        # also extract a portable profile from its full controller backup.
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
        store = apex_library.Library() if self.driver is Driver.APEX6 else vader5_library.Library()
        try:
            message = _local_action(store, self.request)
        except FileExistsError:
            message = "That file already exists. Choose a new name."
        except (KeyError, OSError, ValueError) as exc:
            message = f"Profile library: {exc}"
        io.publish(_refresh(store, message))


@dataclass(frozen=True)
class ApexLibrary(Task):
    """A backup or reviewed restore must stay bound to the selected pad."""
    drain_on_retirement = True
    request: LibraryRequest

    def reject(self, publish):
        publish(reports.LibraryFinished(Driver.APEX6, [], "The selected controller changed."))

    def run(self, io: DeviceExecutor):
        request = self.request
        library = apex_library.Library()
        action = request.action
        recovery = ""

        def publish_recovery(current):
            nonlocal recovery
            recovery = str(library.path(library.publish_recovery(current)))

        selector, slot = request.selector, request.slot
        try:
            if action not in ("backup", "restore"):
                raise ValueError("Unknown controller library operation.")
            pad = apex_profiles.Apex6(io._native_target(selector), selector[4:])
            if action == "backup":
                read = jobs.NativeRequest(Driver.APEX6, pad.uid, jobs.Read())
                snapshot = jobs.dispatch(read, ApexSession(pad)).snapshot
                if snapshot.slot != slot:
                    raise ValueError("Active slot changed before backup.")
                library.add(ProfileConfig.thaw(snapshot), name=request.name or None)
                message = f"Profile {slot + 1} backed up."
            else:
                io._require_verified_native(selector[4:])
                review = request.preview
                if review is None or review.package.path != str(library.path(request.entry).absolute()):
                    raise ValueError("Library entry changed. Review it again before restoring.")
                if review.plan.before.slot != slot:
                    raise ValueError("Restore destination or scope changed. Review the current profile.")
                job = jobs.NativeRequest(Driver.APEX6, pad.uid, jobs.Restore(review))
                session = ApexSession(pad, publish_recovery=publish_recovery, check_cancelled=io.check_cancelled)
                verified = jobs.dispatch(job, session).snapshot
                message = f"Restored {review.package.contents.name} to Profile {slot + 1}."
                io.publish(reports.LibraryRestored(selector, verified))
        except Exception as exc:
            if action == "restore" and isinstance(exc, gpa6.ReloadRequired):
                io._native_uncertain(selector[4:], slot)
            message = f"Profile library: {exc}"
        if recovery:
            message += f" Recovery copy: {recovery}"
        io.publish(_refresh(library, message))
