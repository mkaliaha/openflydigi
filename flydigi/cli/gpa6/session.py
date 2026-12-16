# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""One parsed GPA6 command. Offline files never select a controller."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
import sys
from typing import Generic

from ... import registry
from ...application.gpa6_edit import Draft as C
from ...application.gpa6_profiles import BatchWrite, EditorWrite
from ...codecs.gpa6 import edits, rules
from ...codecs.gpa6.wire import ReloadRequired
from ...domain.devices import Driver
from ...drivers import bus
from ...drivers.gpa6_pad import Gpa6Pad
from ...storage.catalog import Catalog, Publisher
from ..common import Context, Effect
from .options import expected_slot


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
class Invocation(Generic[C]):
    """Open the transport only after consent checks and document decoding."""
    pad_type: type[Gpa6Pad[C]]
    parser: argparse.ArgumentParser
    args: argparse.Namespace
    context: Context
    effect: Effect
    cleanup: ExitStack

    @property
    def driver(self) -> Driver:
        return self.pad_type.driver

    def batch(self, current: C, wanted: C, *, edit_globals: bool) -> BatchWrite:
        return BatchWrite(current.freeze(), wanted.freeze(), save=self.save, edit_globals=edit_globals)

    def write_config(self, request: BatchWrite | EditorWrite) -> C:
        return self.pad.write_editor(request, publish_recovery=self.publish_recovery)

    def save_current(self, current: C) -> C:
        return self.write_config(self.batch(current, current, edit_globals=False))

    @cached_property
    def pad(self) -> Gpa6Pad[C]:
        if self.effect in (Effect.OFFLINE, Effect.FILE):
            raise ValueError("An offline command cannot open a controller")
        if self.driver is Driver.VADER5:
            target = registry.resolve_vader5(self.args.device)
            ctrl = self.cleanup.enter_context(bus.open_gpa6_pad(target.observation.path))
        else:
            ctrl, target = registry.open_apex6(self.args.device)
            self.cleanup.callback(ctrl.close)
        pad = self.pad_type(ctrl, target.uid)
        if pad.driver is not self.driver:
            raise ValueError("Selected controller does not match the requested driver")
        return pad

    @cached_property
    def catalog(self) -> Catalog:
        return Catalog(self.driver, getattr(self.args, "directory", None))

    @property
    def expected_slot(self) -> int | None:
        return expected_slot(self.args)

    @property
    def save(self) -> bool:
        return self.effect is Effect.SAVE

    @property
    def full(self) -> bool:
        return self.args.full or (self.driver is Driver.VADER5 and not self.args.profile_only)

    def active(self, *, verify_global: bool = False) -> C:
        current = self.pad.read(verify_global=verify_global)
        slot = current.active_slot()
        if self.expected_slot is not None and slot != self.expected_slot:
            raise ReloadRequired(f"expected slot {self.expected_slot + 1}, found slot {slot + 1}. "
                                 "No slot switch sent.")
        return current

    @cached_property
    def current(self) -> C:
        """All single-field commands derive rules and edits from this same review."""
        return self.active()

    def write_profile(self, wanted: C) -> C:
        return self.write_config(EditorWrite.for_profile(self.current.freeze(), wanted.freeze(), save=self.save))

    @cached_property
    def policy(self) -> edits.EditPolicy:
        return edits.EditPolicy(rules.from_info(self.current.source), edits.Mode.COMMAND)

    @cached_property
    def recovery(self) -> Publisher:
        operation = "restore" if self.args.command in ("library", "restore") else (
            "switch" if self.args.command == "slot" else "edit")
        return self.catalog.publisher(operation, path=self.args.recovery)

    def publish_recovery(self, before: C) -> Path:
        """Only the driver calls this, under its claim and before dispatch."""
        path = self.recovery(before)
        label = "Recovery profile" if getattr(self.args, "restore_json", False) else "Recovery copy"
        print(f"{label}: {path}", file=sys.stderr, flush=True)
        return path

    @property
    def edited(self) -> bool:
        options = self.args.effect
        if isinstance(options, ProfileOptions):
            return options.edited(self.args)
        return self.effect is Effect.WRITE
