# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Shared protocol limits, failures and persistent motor records."""

from ...domain.models import APEX6_PRODUCT, APEX6_SKUS as SKUS, VADER5_PRODUCT

PRODUCT_IDS = (APEX6_PRODUCT, VADER5_PRODUCT)
FEATURES = ("imu", "led", "switch", "screen", "trigger_haptic",
            "trigger_vibrate", "audio", "haptic_grip")
RAM_CHUNK_SIZE = 16
MAX_RAM_SIZE = 256 * RAM_CHUNK_SIZE  # A3's chunk index occupies one byte


class ProtocolError(ValueError):
    pass


class ReplyTimeout(ProtocolError):
    """No reply arrived; a wireless pad may be absent behind an open receiver."""


class CommandRejected(ProtocolError):
    """A checksummed error packet explicitly rejected this command."""

    def __init__(self, command, status):
        super().__init__(f"GPA6 command 0x{command:02x}: error {status}")
        self.command = command


class ReloadRequired(ProtocolError):
    """The reviewed configuration can no longer be assumed to match active RAM."""


def motor_restore(mapping):
    """GPA6 RAM 6 layout-2 decoder (RVA 22cd00), in replay order."""
    if len(mapping) < 32 or mapping[0] != 2:
        raise ProtocolError("unsupported motor mapping layout")
    result = []
    for target, offset, widths in ((0, 1, (0, 10, 3)), (1, 12, (0, 10, 3)),
                                   (0x10, 23, (0, 1)), (0x11, 25, (0, 1))):
        mode = mapping[offset]
        if mode >= len(widths):
            raise ProtocolError("unsupported persistent motor mode")
        result.append((target, mode, bytes(mapping[offset + 1:offset + 1 + widths[mode]])))
    return result


def grip_restore(mapping):
    """Describe the grip entries for configuration snapshots."""
    if len(mapping) != 64 or mapping[0] != 2:
        raise ProtocolError("unsupported motor mapping layout")
    result = []
    for target, offset in ((0x10, 23), (0x11, 25)):
        mode = mapping[offset]
        if mode not in (0, 1):
            raise ProtocolError("unsupported persistent grip mode")
        result.append((target, mode, bytes(mapping[offset + 1:offset + 2]) if mode else b""))
    return result
