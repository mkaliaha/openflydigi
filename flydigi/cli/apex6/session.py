# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""One parsed Apex command. Open the selected controller only when required."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
import sys
from typing import Any

from ... import gpa6, registry
from ...codecs.gpa6.profiles import ProfileConfig
from ...domain.devices import Driver
from ...storage.catalog import Catalog
from ..common import Context, Effect
from ..gpa6_options import expected_slot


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


@dataclass(frozen=True)
class Invocation:
    parser: argparse.ArgumentParser
    args: argparse.Namespace
    context: Context
    effect: Effect
    cleanup: ExitStack

    @cached_property
    def device(self) -> Controller:
        if self.effect in (Effect.OFFLINE, Effect.FILE):
            raise ValueError("An offline command cannot open a controller")
        ctrl, target = registry.open_apex6(self.args.device)
        self.cleanup.callback(ctrl.close)
        return Controller(ctrl, target.uid, gpa6.Protocol(ctrl))

    @property
    def expected_slot(self) -> int | None:
        return expected_slot(self.args)

    @cached_property
    def catalog(self) -> Catalog:
        return Catalog(Driver.APEX6, getattr(self.args, "directory", None))

    def publish_recovery(self, before: ProfileConfig) -> Path:
        path = self.catalog.publisher(path=self.args.recovery)(before)
        print(f"Recovery copy: {path}", file=sys.stderr, flush=True)
        return path

    @property
    def edited(self) -> bool:
        options = self.args.effect
        if isinstance(options, ProfileOptions):
            return options.edited(self.args)
        return self.effect is Effect.WRITE

    @property
    def save(self) -> bool:
        return bool(getattr(self.args, "save", False))
