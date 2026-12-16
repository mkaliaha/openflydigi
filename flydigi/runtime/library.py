# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local profile catalog operations. Controller access belongs to the GPA6 session."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..domain.devices import Driver
from ..storage.catalog import Catalog


@dataclass(frozen=True)
class LibraryRequest:
    driver: Driver
    action: str
    path: str = ""
    entry: str = ""

    def __post_init__(self) -> None:
        if self.driver not in (Driver.APEX6, Driver.VADER5):
            raise ValueError("Unsupported profile library format.")
        if self.action in ("backup", "restore"):
            raise ValueError("A controller library operation requires the original connection")


class LibraryTransaction:
    """Resolve a single catalog for file operations and the updated listing."""

    def __init__(self, request: LibraryRequest) -> None:
        self.request = request
        self.catalog = Catalog(request.driver)

    def entries(self) -> list[dict[str, Any]]:
        return self.catalog.library.list(include_packages=True)

    def local(self) -> None:
        request, store = self.request, self.catalog.library
        if request.action == "list":
            return
        if request.action == "import":
            store.import_file(request.path)
        elif request.action == "export":
            store.export(request.entry, request.path)
        elif request.action == "remove":
            store.remove(request.entry)
        else:
            raise ValueError("Unknown library operation.")
