# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exact build evidence for GPA6 configuration, independent of stored bytes."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from ..codecs.gpa6 import rules


@dataclass(frozen=True)
class VaderBuild:
    features: int
    versions: tuple[int, int, int]
    evidence: str


# An XMUL loader or playback prediction alone never grants device access.
# The driver still checks command 1, the full UUID and command 7 under claim.
VADER_CONFIG = MappingProxyType({
    (130, 0x7228): VaderBuild(0x27, (22, 110, 10), "docs/research/vader5.md"),
})


def firmware_name(value: int) -> str:
    return ".".join(str((value >> shift) & 15) for shift in (12, 8, 4, 0))


def vader_for(sku: int | None, firmware: str | int | None, flags: int | None) -> VaderBuild | None:
    """Match dotted discovery evidence or the original 16-bit firmware word."""
    if type(sku) is not int or type(flags) is not int:
        return None
    for (device, version), build in VADER_CONFIG.items():
        if device != sku or flags != build.features or not build.evidence:
            continue
        if firmware != (version if type(firmware) is int else firmware_name(version)):
            continue
        mapping = rules.QUALIFIED_BUILDS.get((device, version))
        # Retaining an old factory layout is only reversible if the exact
        # writable layout is also known and supported by this editor.
        if (mapping is not None and mapping.loader is rules.Loader.VADER and mapping.evidence
                and mapping.edit_layout == "1.10" and build.versions[1] == 110):
            return build
    return None
