# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Profile byte layout, bank addressing and wire command IDs."""
import struct

from ...domain.controls import SIDES, SIDE_LEFT, SIDE_RIGHT


CMD_STATUS = 161
CMD_APPLY = 162
CMD_READ = 163
CMD_WRITE_START = 164
CMD_WRITE_PACK = 165
CMD_SAVE = 166
CMD_SAVE_SWITCH = 171
CMD_READ_MACROS = 172
CMD_WRITE_MACROS_START = 173
CMD_WRITE_MACROS_PACK = 174
CMD_RESET = 175


# The pad keeps **two** banks of four profiles, not four profiles. 0..3 are the
# XInput ones every other command in this module addresses; 4..7 are the
# Nintendo Switch ones, which the pad plays when it is in Switch mode and which
# nothing here used to touch. `ApplySwitchConfigAsync` in Flydigi's service is
# the tell -- it refuses any id outside `> 3 && < 8` -- and their `SaveConfig`
# accepts a live slot anywhere in 0..7.
SLOTS = 4
SWITCH_BANK = SLOTS

PROFILE_BYTES = 840         # v3.1 and v3.2, independent of byte 2
OFF_PROTO_VERSION = 0
OFF_PACKAGE_COUNT = 2
OFF_KEY_TABLE = 13
OFF_JOYSTICK_CURVE = 109   # 2 x 7: sensitivity curve per stick
OFF_TRIGGER_CURVE = 123    # 2 x 7: travel curve per trigger
OFF_MOTION = 137           # 8: the gyro mapped to a stick
OFF_GRIP_VIBRATION = 145   # 1 + 2 x 4: the grip motors
OFF_TRIGGER_MOTOR = 154    # 1 + 2 x 14: the trigger motors
OFF_FORCE_TRIGGER = 185    # 2 x 20: the adaptive-trigger effect
OFF_DATA_VERSION = 225
OFF_MACROS = 230           # 538 bytes: the macro page, header and bodies
OFF_TITLE = 770
OFF_JOYSTICK_EXTRA = 790   # 2 x 12: the 9-point bank, circularity and edge
OFF_MACRO_CYCLE = 820      # v3.1+: one repeat interval per macro slot
OFF_MOTION_CURVE = 830     # v3.1+: 6, the gyro's response curve
TITLE_BYTES = 20
PROTO_V32 = 770


CURVE_ENTRY = 7            # type, zero, p1.x, p1.y, p2.x, p2.y, end
JOYSTICK_EXTRA_ENTRY = 12  # type, bank[9], isRound, end
KEY_SLOTS = 32
KEY_ENTRY = 3
MOTION_CURVE_ENTRY = 6


def side_index(side):
    if isinstance(side, str):
        return SIDES.index(side)
    return SIDE_RIGHT if side else SIDE_LEFT


def proto_version(blob):
    return struct.unpack_from("<H", blob, OFF_PROTO_VERSION)[0]


def logical_slot(cfg_id):
    """Map Switch-bank IDs 4..7 to their corresponding logical slots 0..3."""
    if SWITCH_BANK <= cfg_id < SWITCH_BANK + SLOTS:
        return cfg_id - SWITCH_BANK
    return cfg_id


def switch_cfg_id(cfg_id):
    """The Switch-bank id for one of the four XInput slots."""
    if not 0 <= cfg_id < SLOTS:
        raise ValueError(f"no profile slot {cfg_id}; there are {SLOTS}")
    return cfg_id + SWITCH_BANK


def profile_slots(cfg_id):
    """163, 167 and 172 reply with the slot in the current bank.

    A request for 2 can return 6 in Switch mode and vice versa. A single
    transfer must still come from one raw ID, as checked by read_blob.
    """
    if 0 <= cfg_id < 2 * SWITCH_BANK:
        return (cfg_id, cfg_id ^ SWITCH_BANK)
    return (cfg_id,)
