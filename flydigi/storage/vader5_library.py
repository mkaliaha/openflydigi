# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable GPA6 Vader profile documents and immutable local entries."""
from __future__ import annotations

from ..domain.gpa6_profile import RestoreScope
from ..domain.vader5 import Config
from ..domain.vader5_profile import Profile
from . import gpa6_packages, vader5

SCHEMA = gpa6_packages.PROFILE_SCHEMA


PROFILE = gpa6_packages.Portable(
    RestoreScope.VADER_PROFILE, Profile, "a Vader 5 Pro GPA6 profile package",
    lambda document: Profile(document.blocks, document.source, document.name),
    lambda config: config.name, backup=vader5.BACKUP)

pack_config = PROFILE.pack
export_config = PROFILE.export
unpack_config = PROFILE.unpack
load_config = PROFILE.load
load_package = PROFILE.load_package


class Library(gpa6_packages.Library[Profile, Config]):
    profile = PROFILE
