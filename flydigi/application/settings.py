# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One verified settings operation for command-line and desktop callers."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Collection, Generic, Mapping, Protocol, TypeVar

from ..codecs.gpa6 import blocks
from ..domain.gpa6_profile import Plan, Snapshot
from ..domain.gpa6_plan import Triggers, plan_blocks
from ..domain.devices import Driver, ResolvedTarget, SettingsRoute, valid_uid
from ..domain.settings import GLOBAL_VALUES, validate_global, validate_legacy

Profile = TypeVar("Profile")


class SettingCancelled(RuntimeError):
    """The selection retired before the first write was dispatched."""


@dataclass(frozen=True)
class SettingChange:
    uid: str
    name: str
    value: bool | int


class PendingSettings:
    """Keep the latest intent per field until the owning write completes.

    Command settings can proceed independently. Every GPA6 edit changes
    the same reviewed global block, so those edits must run one at a time.
    """

    def __init__(self, route: SettingsRoute) -> None:
        if not isinstance(route, SettingsRoute):
            raise ValueError("Unknown settings route")
        self.route = route
        self.wanted: dict[str, SettingChange] = {}

    def offer(self, change: SettingChange, pending: Collection[str]) -> bool:
        self.wanted[change.name] = change
        if self.route is SettingsRoute.COMMAND:
            return change.name not in pending
        return not any(pending)  # The empty key represents a passive refresh.

    def complete(self, change: SettingChange, state: Mapping[str, object], *,
                 confirmed: bool, reviewed: bool, baseline: Snapshot | None,
                 current: Snapshot | None, observed: bytes | None) -> SettingChange | None:
        wanted = self.wanted.pop(change.name)
        if self.route is SettingsRoute.COMMAND:
            if confirmed and wanted != change and wanted.value != state.get(change.name):
                self.wanted[change.name] = wanted
                return wanted
            return None

        # A failed or superseded readback cannot authorize a second field.
        if (not confirmed or not reviewed
                or (baseline is not None and (current is None or current.global_data is None
                    or observed is None or current.global_data[2:] != observed[2:]))):
            self.wanted.clear()
            return None
        if wanted != change:
            self.wanted[change.name] = wanted
        for field, edit in tuple(self.wanted.items()):
            if edit.value != state.get(field):
                return edit
            del self.wanted[field]
        return None


@dataclass(frozen=True)
class SettingResult(Generic[Profile]):
    """Observed state and any additional evidence from a profile transaction.

    A readback can disprove the request even if the command was acknowledged.
    Acknowledged Save does not establish persistence across a power cycle.
    """
    target: ResolvedTarget
    changes: tuple[SettingChange, ...]
    fields: tuple[tuple[str, bool | int | str], ...]
    profile: Profile
    recovery_path: Path | None = None
    save_acknowledged: bool = False
    global_data: bytes | None = None

    @property
    def observed(self) -> dict[str, bool | int | str]:
        return dict(self.fields)

    @property
    def confirmed(self) -> bool:
        state = self.observed
        return all(state.get(item.name + "_usable", True) is True
                   and type(state.get(item.name)) is type(item.value)
                   and state[item.name] == item.value for item in self.changes)


class SettingsPort(Protocol[Profile]):
    driver: Driver

    def execute(self, changes: tuple[SettingChange, ...]) -> SettingResult[Profile]: ...


def set_setting(change: SettingChange, port: SettingsPort[Profile]) -> SettingResult[Profile]:
    """Dispatch once. A failed readback propagates without repeating the setter."""
    return set_settings((change,), port)


def set_settings(changes: tuple[SettingChange, ...],
                 port: SettingsPort[Profile]) -> SettingResult[Profile]:
    """Validate the complete request before doing any I/O.

    Only a full profile transaction can combine multiple settings under
    one baseline, recovery file and optional Save.
    """
    if not changes or (len(changes) != 1 and not getattr(port, "supports_batch", False)):
        raise ValueError("expected one setting or a reviewed GPA6 settings batch")
    uid = changes[0].uid
    if not valid_uid(uid, port.driver):
        raise ValueError("expected the selected controller's complete identity")
    if port.driver is Driver.LEGACY:
        validate = validate_legacy
    elif port.driver in (Driver.APEX6, Driver.VADER5):
        validate = validate_global
    else:
        raise ValueError("expected a controller settings driver")
    names = set()
    for change in changes:
        if change.uid != uid or change.name in names:
            raise ValueError("settings must have one target and distinct fields")
        validate(change.name, change.value)
        names.add(change.name)
    return port.execute(changes)


SETTINGS_BLOCKS = (1,)


def reviewed_settings(snapshot: Snapshot) -> dict[str, int | bool]:
    """Only expose controls for a known format and the active slot's own settings."""
    data = snapshot.global_data
    if data is None or snapshot.slot is None:
        return {}
    try:
        values = blocks.global_config(data, snapshot.source()["format_versions"][0], slot=snapshot.slot)
    except ValueError:
        return {}
    return {key: values[key] for key in GLOBAL_VALUES}


def _with_settings(before: Snapshot, changes: tuple[SettingChange, ...], target: Snapshot) -> Snapshot:
    data = bytearray(before.block(1))
    for edit in changes:
        if edit.uid != before.uid:
            raise ValueError("Settings review belongs to a different controller")
        validate_global(edit.name, edit.value)
        _, region = blocks.global_field(edit.name)
        data[region] = int(edit.value).to_bytes(region.stop - region.start, "little")
    values = tuple((ram, bytes(data) if ram == 1 else blob) for ram, blob in target.values)
    return replace(target, values=values)


def rebase_setting(before: Snapshot, change: SettingChange, observed: bytes) -> Snapshot | None:
    """Keep the editor's slot and replace only its verified shared settings."""
    expected = _with_settings(before, (change,), before)
    data = expected.global_data
    return expected if data is not None and data[2:] == observed[2:] else None


def plan_settings(before: Snapshot, changes: tuple[SettingChange, ...], *,
                  save_plan: Plan | None = None) -> Plan:
    """Apply A0 fields without admitting any other draft or implicit migration."""
    target = before if save_plan is None else save_plan.wanted
    return plan_blocks(before, _with_settings(before, changes, target), triggers=Triggers.UNAVAILABLE,
                       save=save_plan is not None, allow_globals=True)
