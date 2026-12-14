# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bind desktop settings to a connection generation and its permitted endpoint."""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event
from typing import Callable

from .. import blobs, device, gpa6, identity, settings
from ..application.settings import SettingChange, set_setting
from ..domain.devices import Driver, SettingsRoute
from ..domain.gpa6_profile import Snapshot
from ..drivers.access import Handle
from ..drivers.settings import LegacySettings, read_settings
from .gpa6_jobs import Gpa6Request, Setting


@dataclass(frozen=True, eq=False)
class SettingsTarget:
    """A connection generation. Even A → B → A retires the first target."""
    uid: str
    driver: Driver
    retired: Event = field(default_factory=Event)

    @property
    def uses_profile(self) -> bool:
        return self.driver.settings is not SettingsRoute.COMMAND

    @property
    def standalone(self) -> bool:
        """Whether the worker may read settings without the profile editor."""
        return self.driver.settings is not SettingsRoute.EDITOR

    def check_selection(self, selector: str) -> None:
        if selector and selector != "uid:" + self.uid:
            raise identity.WrongDevice("The selected controller changed.")


@dataclass(frozen=True, eq=False)
class SettingsRequest:
    target: SettingsTarget
    sequence: int
    name: str = ""  # Backend setting name, empty for an explicit refresh.
    change: SettingChange | None = None
    baseline: Snapshot | None = None

    @property
    def requires_editor(self) -> bool:
        """A loaded review belongs to its editor, even on an independent endpoint."""
        return self.baseline is not None or not self.target.standalone

    def editor_edit(self, driver: Driver, uid: str, review: Snapshot | None) -> Setting | None:
        """Only the current generation and the exact reviewed object can authorize the edit."""
        target = self.target
        if (target.retired.is_set() or target.driver is not driver or target.uid != uid
                or self.change is None or review is None or self.baseline is not review):
            return None
        return Setting(self.change, review)

    def standalone_edit(self) -> Gpa6Request | None:
        """Only an independent endpoint can acquire its own initial review."""
        if not self.target.standalone:
            raise ValueError("Settings changed. Reload the controller.")
        if self.change is not None and self.target.uses_profile:
            return Gpa6Request.setting(self.target.driver, self.target.uid, self.change, self.baseline)
        return None

    def command(self, selector: str, connect: Callable[[], Handle]) -> tuple[dict, bool] | None:
        """Run a passive read or legacy setter. Never borrow a handle for a profile edit."""
        target = self.target
        if self.requires_editor or self.change is not None and target.uses_profile:
            raise ValueError("Expected a standalone settings command.")
        target.check_selection(selector)
        ctrl = connect()
        if target.retired.is_set():
            return None
        if self.change is None:
            return read_settings(ctrl, driver=target.driver, expected_uid=target.uid), False
        if self.change.uid != target.uid:
            raise identity.WrongDevice("The settings edit belongs to another controller.")
        result = set_setting(self.change, LegacySettings(ctrl, cancelled=target.retired))
        return dict(result.fields), result.confirmed


def settings_failure(exc: Exception) -> tuple[bool, bool]:
    """Return whether a read could retry and whether the cached handle must close."""
    cause = exc.__cause__ if isinstance(exc, gpa6.ReloadRequired) and exc.__cause__ else exc
    transient = isinstance(cause, (OSError, device.DeviceNotFound, device.DeviceBusy,
                                  blobs.ProtocolError, settings.SettingsError))
    return transient, transient or isinstance(cause, identity.WrongDevice)
