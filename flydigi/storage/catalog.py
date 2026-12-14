# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Select the GPA6 catalog, restore interpretation and recovery destination."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Callable, Union

from ..codecs.gpa6.profiles import Gpa6Config
from ..domain.devices import Driver
from ..domain.gpa6_profile import Package, RestoreScope, Snapshot
from . import apex6, vader5_library

Loader = Callable[[Union[Path, str]], Package]
_LIBRARIES: dict[Driver, type[apex6.Library] | type[vader5_library.Library]] = {
    Driver.APEX6: apex6.Library,
    Driver.VADER5: vader5_library.Library,
}


def restore_loader(scope: RestoreScope, *, allow_backup: bool = False) -> Loader:
    """Bind the decoder before review. Only explicit extraction may omit globals."""
    if not isinstance(scope, RestoreScope):
        raise ValueError("Unsupported GPA6 restore scope")
    profile = _LIBRARIES[scope.driver].profile
    if scope is profile.backup.scope:
        return profile.backup.load_package
    if scope is profile.scope:
        return partial(profile.load_package, allow_backup=allow_backup)
    raise ValueError("Unsupported GPA6 restore scope")


def reviewed_loader(package: Package) -> Loader:
    """A portable review can reference a full file. The guard checks its exact digest."""
    return restore_loader(package.scope, allow_backup=True)


class Catalog:
    """A library always represents portable profiles, including recovery entries."""

    def __init__(self, driver: Driver, directory: Path | str | None = None) -> None:
        self.driver = driver
        library = _LIBRARIES.get(driver)
        if library is None:
            raise ValueError("Unsupported profile library format.")
        self.library = library(directory)
        self.profile_scope = self.library.profile.scope
        self.backup_scope = self.library.backup.scope

    def load_profile(self, path: Path | str, *, extract: bool = False) -> Package:
        """An entry has the same portable scope whether addressed by ID or by path.

        Restores used to publish portable emergency copies in the library.
        Their replacements include settings. Never grant a settings restore
        merely because the same path now names a complete recovery copy.
        """
        return self.library.profile.load_package(path, allow_backup=extract or self.library.contains_path(path))

    def load_entry(self, entry: str) -> Package:
        return self.load_profile(self.library.path(entry))

    def require_entry(self, entry: str, package: Package) -> None:
        """A library restore can never authorize a controller-wide restore."""
        if package.scope is not self.profile_scope or package.path != str(self.library.path(entry).absolute()):
            raise ValueError("Library entry changed. Review it again before restoring.")

    def load_backup(self, path: Path | str) -> Package:
        return self.library.backup.load_package(path)

    def add(self, snapshot: Snapshot, *, name: str | None = None, expected_slot: int | None = None) -> str:
        return self.library.add_capture(snapshot, name=name, expected_slot=expected_slot)

    def export(self, path: Path | str, snapshot: Snapshot, *, full: bool,
               expected_slot: int | None = None) -> None:
        self.library.export_capture(path, snapshot, full=full, expected_slot=expected_slot)

    def publisher(self, operation: str = "edit", *, path: Path | str | None = None) -> Publisher:
        if operation not in ("edit", "switch", "restore"):
            raise ValueError("Unknown GPA6 recovery operation")
        return Publisher(self, operation, path)


@dataclass
class Publisher:
    """Publish a verified full backup inside a writer's claim, before dispatch.

    Preserve the existing recovery locations. An explicit path takes precedence
    over an automatic Apex library entry or a file in the recovery directory.
    """
    catalog: Catalog
    operation: str
    destination: Path | str | None
    path: Path | None = field(default=None, init=False)
    entry: str | None = field(default=None, init=False)

    def __call__(self, before: Gpa6Config) -> Path:
        if self.path is not None:
            raise ValueError("Recovery copy already published")
        self.path, self.entry = self.catalog.library.recover(before, self.operation, self.destination)
        return self.path
