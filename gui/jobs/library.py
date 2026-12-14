# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop library operations and a single reviewed restore."""
from __future__ import annotations

from dataclasses import dataclass
from flydigi import gpa6
from flydigi.codecs.gpa6 import rules
from flydigi.codecs.gpa6.profiles import ProfileConfig
from flydigi.storage import apex6 as apex_library
from flydigi.drivers import apex_profiles
from .. import vader5 as vader_desktop
from .requests import LibraryRequest, description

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
            # Use the verified destination, even when the library entry was
            # captured before the firmware update.
            if rules.from_info(current.source).measured:
                issues = config.playback_issues()
                if tuple(issue.identity for issue in issues) != request.issues:
                    text = "\n".join(issue.message for issue in issues)
                    raise ValueError("Review the current playback warnings before restoring. " + text)
            entry = library.add(current, name=f"Before restore — profile {current.cfg_id + 1}")
            recovery = str(library.directory / (entry + ".json"))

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
                    config = library.get(request.entry)
                    if request.description != description(config.describe()):
                        raise ValueError("Library entry changed. Review it again before restoring.")
                    destination = request.destination
                    if destination is None or (destination.uid, destination.slot) != (selector[4:], slot):
                        raise ValueError("Restore destination changed. Review the current profile.")
                    verified = apex_profiles.write_config(
                        ctrl, config, expected_uid=selector[4:], expected_slot=slot,
                        expected_config=ProfileConfig.thaw(destination), publish_recovery=publish_recovery,
                        restore=True, check_cancelled=io.check_cancelled)
                    message = f"Restored {config.name} to Profile {slot + 1}."
                    io.publish(reports.LibraryRestored(selector, verified.freeze()))
        except Exception as exc:
            if action == "restore" and isinstance(exc, gpa6.ReloadRequired):
                io._native_uncertain(selector[4:], slot)
            message = f"Profile library: {exc}"
        if recovery:
            message += f" Recovery copy: {recovery}"
        try:
            entries = library.list(include_issues=True)
            for entry in entries:
                entry["label"] = entry.get("name") or f"Invalid package · {entry['id']}"
        except (ValueError, OSError) as exc:
            message += f" Could not read the library: {exc}"
        io.publish(reports.LibraryFinished(entries, message.strip()))
