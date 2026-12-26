# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""DualSense input/output report codec.

Layouts follow inputtino's ps5.hpp (MIT) -- see NOTICE.

Input report (USB, report id 0x01, 64 bytes total):
    [0]  report id 0x01
    [1]  x     left stick X       [5]  z   L2 analog
    [2]  y     left stick Y       [6]  rz  R2 analog
    [3]  rx    right stick X      [7]  seq
    [4]  ry    right stick Y
    [8]  buttons0: bits0-2 hat, 0x10 square, 0x20 cross, 0x40 circle, 0x80 triangle
    [9]  buttons1: 0x01 L1, 0x02 R1, 0x04 L2, 0x08 R2, 0x10 create,
                   0x20 options, 0x40 L3, 0x80 R3
    [10] buttons2: 0x01 PS, 0x02 touchpad, 0x04 mic mute
    [53] battery: low nibble charge (0-10), high nibble status

Output report (USB 0x02 / BT 0x31) carries rumble and the adaptive trigger
effects; see parse_output().
"""
import hashlib
import struct
from typing import Optional

AXIS_NEUTRAL = 0x80
REPORT_ID_INPUT = 0x01
INPUT_REPORT_LEN = 64

# buttons0
SQUARE, CROSS, CIRCLE, TRIANGLE = 0x10, 0x20, 0x40, 0x80
# buttons1
L1, R1, L2, R2 = 0x01, 0x02, 0x04, 0x08
CREATE, OPTIONS, L3, R3 = 0x10, 0x20, 0x40, 0x80
# buttons2
PS_HOME, TOUCHPAD, MIC_MUTE = 0x01, 0x02, 0x04

HAT_N, HAT_NE, HAT_E, HAT_SE = 0, 1, 2, 3
HAT_S, HAT_SW, HAT_W, HAT_NW = 4, 5, 6, 7
HAT_NEUTRAL = 8

BATTERY_DISCHARGING = 0x00
BATTERY_CHARGING = 0x01
BATTERY_FULL = 0x02

# Output report
DS_OUTPUT_REPORT_USB = 0x02
DS_OUTPUT_REPORT_BT = 0x31
FLAG0_MOTOR = 0x01
FLAG0_USE_RUMBLE_NOT_HAPTICS = 0x02
FLAG0_RIGHT_TRIGGER = 0x04
FLAG0_LEFT_TRIGGER = 0x08
FLAG2_COMPATIBLE_VIBRATION = 0x04


def hat_from_dpad(x, y):
    """Encode dpad axes (-1/0/+1) into the DualSense hat value."""
    if x == 0 and y < 0:
        return HAT_N
    if x > 0 and y < 0:
        return HAT_NE
    if x > 0 and y == 0:
        return HAT_E
    if x > 0 and y > 0:
        return HAT_SE
    if x == 0 and y > 0:
        return HAT_S
    if x < 0 and y > 0:
        return HAT_SW
    if x < 0 and y == 0:
        return HAT_W
    if x < 0 and y < 0:
        return HAT_NW
    return HAT_NEUTRAL


def pairing_address(selector: str) -> bytes:
    """Stable local unicast address in DualSense feature report byte order."""
    address = bytearray(hashlib.sha256(selector.lower().encode()).digest()[:6])
    # Pairing reports carry the Bluetooth address least significant byte first.
    address[-1] = (address[-1] & 0xfc) | 2
    return bytes(address)


class InputState:
    """Mutable DualSense input state, packed into a report on demand."""

    def __init__(self):
        self.lx = self.ly = AXIS_NEUTRAL
        self.rx = self.ry = AXIS_NEUTRAL
        self.l2 = self.r2 = 0
        self.hat = HAT_NEUTRAL
        self.buttons0 = 0
        self.buttons1 = 0
        self.buttons2 = 0
        self.seq = 0
        self.battery_charge = 10        # 0-10, i.e. 100%
        self.battery_status = BATTERY_FULL
        self.gyro = [0, 0, 0]           # signed 16-bit, pitch/yaw/roll
        self.accel = [0, 0, 0]          # signed 16-bit
        # hid-playstation derives sensor timing from this; leaving it at zero
        # makes the motion device look dead even when values change.
        self.sensor_timestamp = 0

    def set(self, mask, group, pressed):
        attr = f"buttons{group}"
        value = getattr(self, attr)
        setattr(self, attr, value | mask if pressed else value & ~mask)

    def pack(self):
        report = bytearray(INPUT_REPORT_LEN)
        report[0] = REPORT_ID_INPUT
        report[1] = self.lx & 0xFF
        report[2] = self.ly & 0xFF
        report[3] = self.rx & 0xFF
        report[4] = self.ry & 0xFF
        report[5] = self.l2 & 0xFF
        report[6] = self.r2 & 0xFF
        report[7] = self.seq & 0xFF
        report[8] = (self.hat & 0x0F) | (self.buttons0 & 0xF0)
        report[9] = self.buttons1 & 0xFF
        report[10] = self.buttons2 & 0xFF
        # Motion: gyro[3] then accel[3], little-endian signed 16-bit, followed
        # by a 32-bit timestamp.
        for i, value in enumerate(self.gyro):
            struct.pack_into("<h", report, 16 + i * 2, max(-32768, min(32767, int(value))))
        for i, value in enumerate(self.accel):
            struct.pack_into("<h", report, 22 + i * 2, max(-32768, min(32767, int(value))))
        struct.pack_into("<I", report, 28, self.sensor_timestamp & 0xFFFFFFFF)
        # Touch points inactive: the 'contact' bit (0x80) set means no contact.
        report[33] = 0x80
        report[37] = 0x80
        report[53] = (self.battery_charge & 0x0F) | ((self.battery_status & 0x0F) << 4)
        report[54] = 0x0C
        self.seq = (self.seq + 1) & 0xFF
        return bytes(report)


QUIET_TRIGGER_TYPES = frozenset((0x00, 0x05, 0xFC, 0xFD, 0xFE))


def trigger_zone_start(zone: int) -> int:
    """First axis count in a zone of travel * 10 // 256."""
    return (zone * 256 + 9) // 10


def trigger_zone_pair(params: bytes, lowest: int, highest: int) -> Optional[tuple[int, int]]:
    """Only two enabled zones, both inside this effect's allowed range."""
    mask = int.from_bytes(params[:2], "little")
    low = (mask & -mask).bit_length() - 1
    high = mask.bit_length() - 1
    if lowest <= low < high <= highest and mask == (1 << low) | (1 << high):
        return low, high
    return None


def trigger_levels(params: bytes) -> tuple[int, ...]:
    """Ten packed Feedback or Vibration strengths, 0 for each disabled zone."""
    mask = int.from_bytes(params[:2], "little")
    packed = int.from_bytes(params[2:6], "little")
    return tuple(1 + ((packed >> (3 * i)) & 7) if mask & (1 << i) else 0
                 for i in range(10))


class TriggerEffect:
    __slots__ = ("side", "type", "params")

    def __init__(self, side, type_, params):
        self.side = side          # "left" | "right"
        self.type = type_
        self.params = params

    def key(self):
        return (self.side, self.type, bytes(self.params))

    def __repr__(self):
        return (f"TriggerEffect({self.side}, type=0x{self.type:02X}, "
                f"params={bytes(self.params).hex(' ')})")


def parse_output(data):
    """Decode a DualSense output report.

    Returns {"rumble": (left, right) | None, "effects": [TriggerEffect, ...]}.
    Unknown or truncated reports yield empty results rather than raising --
    this is driven by whatever the game and kernel driver send.
    """
    result = {"rumble": None, "effects": []}
    if not data:
        return result
    if data[0] == DS_OUTPUT_REPORT_USB:
        base = 1
    elif data[0] == DS_OUTPUT_REPORT_BT:
        base = 2
    else:
        return result
    # common: flag0, flag1, motor_right, motor_left, reserved[4], mute_led,
    #         power_save, right_type, right[10], left_type, left[10], ...
    if len(data) < base + 32:
        return result

    flag0 = data[base]
    motor_right = data[base + 2]
    motor_left = data[base + 3]
    flag2 = data[base + 38] if len(data) > base + 38 else 0

    # Flydigi accepts motor data when valid_flag0 is exactly 1, 2 or 3, i.e. it
    # treats USE_RUMBLE_NOT_HAPTICS (0x02) on its own as valid. Testing only
    # MOTOR (0x01) would miss games that set just 0x02. Using a bitmask rather
    # than their exact-value match, so motor data still registers when trigger
    # bits are set in the same report.
    if flag0 & (FLAG0_MOTOR | FLAG0_USE_RUMBLE_NOT_HAPTICS) \
            or flag2 & FLAG2_COMPATIBLE_VIBRATION:
        result["rumble"] = (motor_left, motor_right)

    if flag0 & FLAG0_RIGHT_TRIGGER:
        result["effects"].append(TriggerEffect(
            "right", data[base + 10], data[base + 11:base + 21]))
    if flag0 & FLAG0_LEFT_TRIGGER:
        result["effects"].append(TriggerEffect(
            "left", data[base + 21], data[base + 22:base + 32]))
    return result
