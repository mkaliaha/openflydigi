# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Public types and packing functions for legacy profiles."""
from .framing import PKG_SIZE, ProtocolError
from .layout import PROFILE_BYTES, PROTO_V32, SLOTS, SWITCH_BANK, logical_slot, switch_cfg_id
from .macros import MacroStore
from .profile import MappingConfig, pack_config, profile_contents, unpack_config


__all__ = [
    "PKG_SIZE", "PROFILE_BYTES", "PROTO_V32", "SLOTS", "SWITCH_BANK",
    "MacroStore", "MappingConfig", "ProtocolError", "logical_slot",
    "pack_config", "profile_contents", "switch_cfg_id", "unpack_config",
]
