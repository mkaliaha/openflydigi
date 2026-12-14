# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Select the GPA6 catalog, restore interpretation and recovery destination."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Callable, Union

from ..codecs.gpa6.profiles import ProfileConfig
from ..domain.devices import Driver
from ..domain.gpa6_profile import Package, RestoreScope, Snapshot
from ..domain.vader5 import Config
from ..domain.vader5_profile import Profile
from . import apex6, vader5, vader5_library

Loader = Callable[[Union[Path, str]], Package]


def restore_loader(scope: RestoreScope, *, allow_backup: bool = False) -> Loader:
    """Bind the decoder before review. Only explicit extraction may omit globals."""
    if scope is RestoreScope.APEX_PROFILE:
        return partial(apex6.load_package, allow_backup=allow_backup)
    if scope is RestoreScope.VADER_PROFILE:
        return partial(vader5_library.load_package, allow_backup=allow_backup)
    if scope is RestoreScope.APEX_FULL:
        return apex6.load_recovery
    if scope is RestoreScope.VADER_FULL:
        return vader5.load_package
    raise ValueError("Unsupported GPA6 restore scope")


def reviewed_loader(package: Package) -> Loader:
    """A portable review can reference a full file. The guard checks its exact digest."""
    return restore_loader(package.scope, allow_backup=True)


class Catalog:
    """A library always represents portable profiles, including recovery entries."""

    def __init__(self, driver: Driver, directory: Path | str | None = None) -> None:
        self.driver = driver
        self.library: apex6.Library | vader5_library.Library
        if driver is Driver.APEX6:
            self.library = apex6.Library(directory)
            self.profile_scope = RestoreScope.APEX_PROFILE
            self.backup_scope = RestoreScope.APEX_FULL
        elif driver is Driver.VADER5:
            self.library = vader5_library.Library(directory)
            self.profile_scope = RestoreScope.VADER_PROFILE
            self.backup_scope = RestoreScope.VADER_FULL
        else:
            raise ValueError("Unsupported profile library format.")

    def load_profile(self, path: Path | str, *, extract: bool = False) -> Package:
        """An entry has the same portable scope whether addressed by ID or by path.

        Restores used to publish portable emergency copies in the library.
        Their replacements include settings. Never grant a settings restore
        merely because the same path now names a complete recovery copy.
        """
        return restore_loader(self.profile_scope, allow_backup=extract or self.library.contains_path(path))(path)

    def load_entry(self, entry: str) -> Package:
        return self.load_profile(self.library.path(entry))

    def require_entry(self, entry: str, package: Package) -> None:
        """A library restore can never authorize a controller-wide restore."""
        if package.scope is not self.profile_scope or package.path != str(self.library.path(entry).absolute()):
            raise ValueError("Library entry changed. Review it again before restoring.")

    def load_backup(self, path: Path | str) -> Package:
        return restore_loader(self.backup_scope)(path)

    @staticmethod
    def _check_capture(snapshot: Snapshot, expected_slot: int | None) -> None:
        if (type(snapshot.slot) is not int or snapshot.slot not in range(4)
                or snapshot.uid != snapshot.source().get("uid") or snapshot.slot != snapshot.source().get("slot")
                or (expected_slot is not None and (type(expected_slot) is not int or snapshot.slot != expected_slot))):
            raise ValueError("The active profile changed. No backup was created.")

    def add(self, snapshot: Snapshot, *, name: str | None = None, expected_slot: int | None = None) -> str:
        self._check_capture(snapshot, expected_slot)
        if isinstance(self.library, apex6.Library):
            return self.library.add(ProfileConfig.thaw(snapshot), name=name)
        return self.library.add(Config.thaw(snapshot), name=name)

    def export(self, path: Path | str, snapshot: Snapshot, *, full: bool,
               expected_slot: int | None = None) -> None:
        self._check_capture(snapshot, expected_slot)
        if type(full) is not bool:
            raise ValueError("Choose a portable profile or a full backup")
        if self.driver is Driver.APEX6:
            export = apex6.export_backup if full else apex6.export_config
            export(path, ProfileConfig.thaw(snapshot))
        else:
            config = Config.thaw(snapshot)
            if full:
                vader5.export_config(path, config)
            else:
                vader5_library.export_config(path, Profile.from_config(config))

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

    def __call__(self, before: ProfileConfig | Config) -> Path:
        if self.path is not None:
            raise ValueError("Recovery copy already published")
        library = self.catalog.library
        if isinstance(library, apex6.Library) and isinstance(before, ProfileConfig):
            if self.destination is None and self.operation in ("switch", "restore"):
                self.entry = library.publish_recovery(before, operation=self.operation)
                self.path = library.path(self.entry)
            else:
                self.path = apex6.publish_recovery(before, path=self.destination)
        elif isinstance(library, vader5_library.Library) and isinstance(before, Config):
            path = vader5.recovery_path() if self.destination is None else self.destination
            self.path = vader5.publish_recovery(path, before)
        else:
            raise ValueError("Recovery backup and selected controller family differ")
        return self.path
