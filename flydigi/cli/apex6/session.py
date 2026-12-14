# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""One parsed Apex command. Open the selected controller only when required."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from functools import cached_property
import json
from typing import Any, Callable

from ... import gpa6, registry
from ...application.gpa6_profiles import BatchWrite, plan_active
from ...application.gpa6_edit import apex_feedback, edited_apex
from ...codecs.gpa6.profiles import ProfileConfig
from ...domain.devices import Driver
from ...domain.gpa6_profile import Snapshot
from ...drivers import apex_profiles
from ..common import Effect
from ..gpa6_profiles import Changes, Invocation as ProfileCommands


@dataclass(frozen=True)
class ProfileOptions:
    """One edit predicate for permission checks and execution.

    Empty macro names and zero-valued options are edits. Only missing values
    and inactive store_true flags leave the field untouched. An action
    without optional edit fields (e.g. creating a layer) always edits.
    """
    fields: tuple[str, ...] = ()

    def edited(self, args: argparse.Namespace) -> bool:
        if not self.fields:
            return True
        for name in self.fields:
            value = getattr(args, name, None)
            if value is not None and value is not False:
                return True
        return False

    def __call__(self, args: argparse.Namespace) -> Effect:
        if args.save:
            return Effect.SAVE
        return Effect.WRITE if self.edited(args) else Effect.INSPECT


@dataclass(frozen=True)
class Controller:
    handle: Any
    uid: str
    protocol: gpa6.Protocol


class Invocation(ProfileCommands[ProfileConfig]):
    driver = Driver.APEX6
    require_origin = False
    full_by_default = False

    @staticmethod
    def file_options(backup: argparse.ArgumentParser, restore: argparse.ArgumentParser,
                     slot: argparse.ArgumentParser) -> None:
        backup.add_argument("--name", help="local profile name")
        restore.set_defaults(restore_json=True)
        for command in (restore, slot):
            command.add_argument("--directory", help="library directory for the automatic recovery copy")

    def open_pad(self) -> apex_profiles.Apex6:
        ctrl, target = registry.open_apex6(self.args.device)
        self.cleanup.callback(ctrl.close)
        return apex_profiles.Apex6(ctrl, target.uid)

    def edited_config(self, current: ProfileConfig, changes: Changes) -> ProfileConfig:
        wanted = edited_apex(current, changes)
        request = BatchWrite(current.freeze(), wanted.freeze(), save=self.save, edit_globals="settings" in changes)
        plan = plan_active(self.driver, request)
        return ProfileConfig.thaw(plan.wanted)

    def vibration(self, config: ProfileConfig) -> Callable[[str], dict[str, Any]]:
        return apex_feedback(config).vibration

    def exported(self, snapshot: Snapshot, *, full: bool) -> None:
        config = ProfileConfig.thaw(snapshot)
        print(json.dumps({"exported": self.args.output, **config.describe()}, indent=2, ensure_ascii=False))

    def selected(self, slot: int, *, unchanged: bool) -> None:
        print(f"Selected profile {slot + 1}")

    def saved(self, config: ProfileConfig) -> None:
        print(f"Profile {config.active_slot() + 1} save acknowledged")

    @cached_property
    def device(self) -> Controller:
        return Controller(self.pad.ctrl, self.pad.uid, gpa6.Protocol(self.pad.ctrl))

    @property
    def edited(self) -> bool:
        options = self.args.effect
        if isinstance(options, ProfileOptions):
            return options.edited(self.args)
        return self.effect is Effect.WRITE
