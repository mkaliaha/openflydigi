# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Qualified XMUL loader and playback behavior, independent of write permission."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from ...domain.models import APEX6_PRO_SKUS, APEX6_SKUS
from .wire import FEATURES


class Triggers(Enum):
    UNAVAILABLE = "unavailable"
    HAPTIC = "haptic"
    VIBRATION = "vibration"


class Loader(Enum):
    APEX = "Apex 6"
    VADER = "Vader 5 Pro"


class TriggerSamples(Enum):
    PHYSICAL_ZERO = "10-bit input with physical zero"
    SCALED = "8-bit input with curve-defined rest"


@dataclass(frozen=True)
class BuildRules:
    """Only firmware with measured playback behavior gets playback restrictions.

    The stored XMUL version and the protocol advertised by a live controller
    are checked separately. No codec rule confers hardware access.
    """
    loader: Loader
    evidence: str
    long_press_ms: int | None = None
    samples: TriggerSamples = TriggerSamples.PHYSICAL_ZERO
    verify_mapping_crc: bool = False
    retained_mapping: tuple[int, str] | None = None  # advertised protocol, stored XMUL
    verify_global_crc: bool = False
    # Full A3 reads and fingerprint queries preserve an in-progress A4
    # upload on these builds. See tools/firmware_acceptance/gpa6_profiles.py.
    verify_staged: bool = False
    # This loader keeps older factory bytes for exact recovery but requires
    # new local edits in the current layout, even on a vibration curve edit.
    edit_layout: str | None = None
    factory_mapping: tuple[int, str] | None = None

    def triggers(self, flags: int) -> Triggers:
        """Only the qualified binding or scene editor may change a trigger."""
        if self.loader is Loader.VADER:
            return Triggers.VIBRATION if flags & (1 << FEATURES.index("trigger_vibrate")) else Triggers.UNAVAILABLE
        return Triggers.HAPTIC if flags & (1 << FEATURES.index("trigger_haptic")) else Triggers.UNAVAILABLE

    @property
    def measured(self) -> bool:
        return self.long_press_ms is not None

    @property
    def accepts_disabled_button(self) -> bool:
        return self.loader is Loader.APEX

    @property
    def requires_original_grip_layout(self) -> bool:
        return self.loader is Loader.VADER


APEX = BuildRules(Loader.APEX, "docs/protocol/gpa6.md")
APEX_PRO_9068 = BuildRules(Loader.APEX, "docs/research/apex6.md", verify_mapping_crc=True, verify_global_crc=True)
APEX_PRO_9086 = BuildRules(Loader.APEX, "tests/test_apex6_playback.py", 300,
                           verify_mapping_crc=True, verify_global_crc=True, retained_mapping=(110, "1.9"),
                           verify_staged=True)
VADER_7228 = BuildRules(Loader.VADER, "docs/research/vader5.md", 300, TriggerSamples.SCALED,
                        verify_mapping_crc=True, verify_global_crc=True, verify_staged=True,
                        edit_layout="1.10", factory_mapping=(110, "1.8"))
QUALIFIED_BUILDS = MappingProxyType({
    **{(sku, 0x9068): APEX_PRO_9068 for sku in APEX6_PRO_SKUS},
    **{(sku, 0x9086): APEX_PRO_9086 for sku in APEX6_PRO_SKUS},
    (130, 0x7228): VADER_7228,
})


def from_info(info: Mapping[str, Any], *,
              builds: Mapping[tuple[int, int], BuildRules] | None = None) -> BuildRules:
    """Match the exact SKU and main firmware. Other Apex builds stay inspectable."""
    if builds is None:
        builds = QUALIFIED_BUILDS
    sku, firmware = info["device_type"], info["firmware"][0]
    if (sku, firmware) in builds:
        return builds[sku, firmware]
    if sku in APEX6_SKUS:
        return APEX
    raise ValueError("No qualified GPA6 mapping rules for this controller firmware.")
