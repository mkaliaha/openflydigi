# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Low-level profile-only entry point for callers with an open legacy handle.

Interactive saves use application.legacy_profiles.save_editor with both
reviewed domains. This compatibility adapter shares its verified driver.
"""
from __future__ import annotations

from threading import Event
from typing import Any, Callable

from . import identity
from .application.legacy_profiles import ProfileEdit, ProfileWriteRefused, WriteResult
from .codecs import legacy
from .domain.devices import Operation
from .drivers.legacy_family import validate_mapping
from .drivers.legacy_sessions import LegacyProfiles


def write_profile(ctrl: Any, cfg_id: int, new: legacy.MappingConfig, old: legacy.MappingConfig | None,
                  *, code: str, save: bool, expected_active: int, expected_uid: str | None = None,
                  expected_raw: int | None = None, dispatched: Event | None = None,
                  check_cancelled: Callable[[], None] | None = None) -> WriteResult:
    if old is None:
        raise ProfileWriteRefused("Reload the profile before applying edits.")
    validate_mapping(old, new)
    if legacy.logical_slot(cfg_id) != expected_active:
        raise ProfileWriteRefused("Switch to the edited profile before applying or saving.")
    edit = ProfileEdit(cfg_id, expected_active, legacy.pack_config(old), legacy.pack_config(new),
                       save, expected_raw)
    with ctrl.claim():
        uid = identity.read_uid(ctrl) if expected_uid is None else expected_uid
        if not uid:
            raise ProfileWriteRefused("Missing controller identity. Reload before applying.")
        port = LegacyProfiles(ctrl, uid, dispatched=dispatched, check_cancelled=check_cancelled)
        with port.claim(Operation.SAVE if save else Operation.EDIT) as session:
            if session.target.observation.code != code:
                raise ProfileWriteRefused("Controller changed. Reload before applying.")
            return session.write_profile(edit, old, new)
