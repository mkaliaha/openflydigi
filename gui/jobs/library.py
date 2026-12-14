# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop library operations and a single reviewed restore."""
from __future__ import annotations

from dataclasses import dataclass
from flydigi import gpa6
from flydigi.storage import apex6 as apex_library
from flydigi.drivers import apex_profiles, restore
from .. import vader5 as vader_desktop
from .requests import LibraryRequest

from . import reports
from .base import Task
from .executor import DeviceExecutor


@dataclass(frozen=True)
class VaderLibrary(Task):
    request: LibraryRequest
    needs_ready = False

    def run(self, io: DeviceExecutor):
        request = self.request
        io.publish(reports.VaderLibraryFinished(*vader_desktop.local_action(request)))


@dataclass(frozen=True)
class ApexLibrary(Task):
    drain_on_retirement = True
    request: LibraryRequest

    @property
    def needs_ready(self):
        return self.request.action in ("backup", "restore")

    def reject(self, publish):
        publish(reports.LibraryFinished([], "The selected controller changed."))

    def run(self, io: DeviceExecutor):
        request = self.request
        library = apex_library.Library()
        action = request.action
        recovery = ""
        message = ""
        entries = []

        def publish_recovery(current):
            nonlocal recovery
            recovery = str(library.path(library.publish_recovery(current)))

        try:
            if action == "import":
                library.import_file(request.path)
                message = "Profile imported."
            elif action == "export":
                library.export(request.entry, request.path)
                message = "Profile exported."
            elif action == "remove":
                library.remove(request.entry)
                message = "Library entry removed."
            elif action in ("backup", "restore"):
                selector, slot = request.selector, request.slot
                ctrl = io._native_target(selector)
                if action == "backup":
                    config = apex_profiles.read_config(ctrl, expected_uid=selector[4:])
                    if config.cfg_id != slot:
                        raise ValueError("Active slot changed before backup.")
                    library.add(config, name=request.name or None)
                    message = f"Profile {slot + 1} backed up."
                else:
                    io._require_verified_native(selector[4:])
                    review = request.preview
                    if review is None or review.package.path != str(library.path(request.entry).absolute()):
                        raise ValueError("Library entry changed. Review it again before restoring.")
                    if (review.plan.before.uid, review.plan.before.slot) != (selector[4:], slot) or review.plan.save:
                        raise ValueError("Restore destination or scope changed. Review the current profile.")
                    verified = restore.apex(ctrl, review, load=apex_library.load_package,
                                            publish_recovery=publish_recovery, check_cancelled=io.check_cancelled)
                    message = f"Restored {review.package.contents.name} to Profile {slot + 1}."
                    io.publish(reports.LibraryRestored(selector, verified))
        except Exception as exc:
            if action == "restore" and isinstance(exc, gpa6.ReloadRequired):
                io._native_uncertain(selector[4:], slot)
            message = f"Profile library: {exc}"
        if recovery:
            message += f" Recovery copy: {recovery}"
        try:
            entries = library.list(include_packages=True)
            for entry in entries:
                entry["label"] = entry.get("name") or f"Invalid package · {entry['id']}"
        except (ValueError, OSError) as exc:
            message += f" Could not read the library: {exc}"
        io.publish(reports.LibraryFinished(entries, message.strip()))
