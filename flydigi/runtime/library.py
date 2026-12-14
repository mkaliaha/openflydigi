# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One catalog operation and the original selection needed by live requests."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..application.restore import Preview
from ..domain.devices import Connection, Driver
from ..domain.gpa6_profile import Snapshot
from ..drivers.apex_profiles import Apex6
from ..storage.catalog import Catalog
from . import gpa6_jobs as jobs
from .gpa6_sessions import ApexSession


@dataclass(frozen=True)
class LibraryRequest:
    driver: Driver
    action: str
    path: str = ""
    entry: str = ""
    name: str = ""
    selector: str = ""
    slot: int = -1
    preview: Preview | None = None

    def __post_init__(self) -> None:
        if self.driver not in (Driver.APEX6, Driver.VADER5):
            raise ValueError("Unsupported profile library format.")
        if self.requires_handle and self.driver.connection is not Connection.SELECTION:
            raise ValueError("A controller library operation requires the original connection")

    @property
    def requires_handle(self) -> bool:
        return self.action in ("backup", "restore")


class LibraryTransaction:
    """Resolve the catalog once. Only backup and restore may borrow a handle."""

    def __init__(self, request: LibraryRequest) -> None:
        self.request = request
        self.catalog = Catalog(request.driver)
        self.recovery = self.catalog.publisher("restore")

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

    def selected(self, pad: Apex6, check_cancelled: Callable[[], None]) -> Snapshot:
        request = self.request
        if not request.requires_handle or request.driver is not pad.driver or request.selector != "uid:" + pad.uid:
            raise ValueError("The selected controller changed.")
        if request.action == "backup":
            read = jobs.Gpa6Request(pad.driver, pad.uid, jobs.Read())
            result = jobs.dispatch(read, ApexSession(pad))
            if not isinstance(result, jobs.Profile):
                raise ValueError("Expected the current profile")
            self.catalog.add(result.snapshot, expected_slot=request.slot, name=request.name or None)
            return result.snapshot

        review = request.preview
        if review is None:
            raise ValueError("Library entry changed. Review it again before restoring.")
        self.catalog.require_entry(request.entry, review.package)
        if review.plan.before.slot != request.slot:
            raise ValueError("Restore destination or scope changed. Review the current profile.")
        job = jobs.Gpa6Request(pad.driver, pad.uid, jobs.Restore(review))
        session = ApexSession(pad, publish_recovery=self.recovery, check_cancelled=check_cancelled)
        result = jobs.dispatch(job, session)
        if not isinstance(result, jobs.Profile):
            raise ValueError("Expected a verified profile")
        return result.snapshot
