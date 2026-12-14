# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Check the Apex 5 command handlers' live state separately from profile RAM."""

from flydigi import effects
from flydigi.application import legacy_profiles as profiles
from flydigi.codecs import legacy
from flydigi.device import SIDE_LEFT, SIDE_RIGHT

from .apex5 import FirmwarePad, PROFILE
from .legacy_pad import SLOT
from .machine import SRAM

LIVE = SRAM + 0x8cc  # Two records, each a mode followed by five parameters.


def run(pad: FirmwarePad) -> None:
    def expect(left: bytes, right: bytes) -> None:
        actual = bytes(pad.cpu.mem_read(LIVE, 12))
        expected = left + right
        pad.check(actual == expected, f"live triggers {actual.hex()} != {expected.hex()}")

    original = bytes(pad.cpu.mem_read(PROFILE, pad.stored_bytes))
    storage = pad.storage.copy()
    normal = bytes(6)
    race = bytes([1, 44, 55, 1, 0, 0])
    lock = bytes([4, 63, 255, 1, 0, 0])
    bind = bytes([5, 21, 1, 1, 68, 0])

    pad.check(effects.race(pad, SIDE_LEFT, 44, 55), "left Race was not acknowledged")
    expect(race, normal)
    pad.check(effects.lock(pad, SIDE_RIGHT, 63), "right Lock was not acknowledged")
    expect(race, lock)
    pad.check(pad.cpu.mem_read(PROFILE, len(original)) == original, "command 81 edited the profile")

    # 82 writes one profile block and rebuilds BOTH live records from the
    # profile. The live-only Race on the opposite side disappears.
    pad.check(effects.bind_grip(pad, SIDE_RIGHT, 2, 3, 44, [21, 1, 1, 68]),
              "right grip binding was not acknowledged")
    expect(normal, bind)
    edited = legacy.unpack_config(original, SLOT)
    edited.set_trigger_effect("right", 5, [21, 1, 1, 68], (3, 44, [21, 1, 1, 68]))
    expected = legacy.pack_config(edited)
    pad.check(pad.cpu.mem_read(PROFILE, len(original)) == expected, "command 82 profile mismatch")

    # Both sides must be active or a reset sent twice to one side could pass.
    pad.check(effects.race(pad, SIDE_LEFT, 44, 55), "left Race was not restored")
    expect(race, bind)
    pad.check(effects.reset_triggers(pad).confirmed, "Normal was not acknowledged on both sides")
    expect(normal, normal)

    # Reset did not erase the bind from RAM. A selecting read returns it
    # through command 163 and the application's stored-effect replay uses 82.
    before = len(pad.commands)
    current = profiles.select_and_read(pad.port, SLOT)
    pad.check(current.packed == expected, "profile readback after Normal differs")
    replay = [cmd for cmd in pad.commands[before:] if cmd in (81, 82)]
    pad.check(replay == [81, 82], f"unexpected stored trigger replay {replay}")
    expect(normal, bind)
    pad.check(pad.storage == storage, "live trigger exercise changed simulated storage")
    print("Apex 5 7.0.4.5: live Race and Lock, grip bind, Normal and profile replay passed")
