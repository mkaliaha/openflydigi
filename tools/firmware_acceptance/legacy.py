# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Vader 5 Pro 7.1.5.4 configuration, onboard recording and macro playback."""
from __future__ import annotations

from pathlib import Path
import struct
from unittest.mock import patch

from flydigi import factory_config
from flydigi.application import legacy_profiles as profiles
from flydigi.application.legacy_import import Backup
from flydigi.codecs import legacy
from flydigi.codecs.legacy import macros
from flydigi.codecs.legacy.macros import MACRO_WHILE_HELD
from flydigi.domain.controls import MACRO_PRESS, MACRO_RELEASE
from flydigi.domain.models import VADER5_SKUS
from flydigi.mock.pad import blank_blob

from .images import LEGACY
from .legacy_pad import LegacyPad, SLOT
from .machine import SRAM

BUTTONS = SRAM + 0x618
ACTIVE = SRAM + 0x6fa
PROFILE = SRAM + 0x6fa0
RECORDER = SRAM + 0x7a10
PLAYBACK = SRAM + 0x83ac


class FirmwarePad(LegacyPad):
    handlers = {
        4: 0xb662, 161: 0xbd2c, 162: 0xbe06, 163: 0xbe38, 164: 0xbe9c, 165: 0xbee6,
        166: 0xbf58, 167: 0xbf9c, 168: 0xc002, 169: 0xc04c,
        172: 0xc164, 173: 0xc1c8, 174: 0xc212,
    }
    # Independent packet counts also catch an SDK-sized short transfer.
    read_packets = {163: 42, 167: 16, 172: 83}
    stored_bytes = 2496
    store_write, store_read = 0x1656e, 0x15a20
    notifications = (0xa1a0, 0xc7bc)

    def __init__(self, image: Path, device_type: int = 130):
        self.path = f"offline:vader-7154-{device_type}"
        super().__init__(image, LEGACY, device_type=device_type, firmware="7.1.5.4")
        self.cpu.mem_write(PROFILE, bytes(blank_blob("Acceptance", legacy.PROTO_V32)))
        self.cpu.mem_write(ACTIVE, bytes([SLOT]))
        self.call(0x1141c)  # Initialize the separate playback table.

    def record(self, key: int, samples: tuple[tuple[int, int], ...]) -> None:
        """Feed timestamped button masks into the onboard recorder callback."""
        state = bytearray(0x318)
        state[0], state[1], state[0x304] = 6, key, len(samples)
        for index, (when, buttons) in enumerate(samples):
            struct.pack_into("<IIHH", state, 4 + 12 * index, 0, buttons, 0, when)
        self.cpu.mem_write(RECORDER, bytes(state))
        self.call(0x107a2)

    def playback(self, key: int, index: int, duration: int) -> list[int]:
        """Hold one key and sample the firmware's output mask every millisecond."""
        self.cpu.mem_write(BUTTONS, (1 << key).to_bytes(4, "little"))
        self.call(0x10f0c, key)
        output = []
        for tick in range(duration):
            if tick:
                self.call(0x113a0, 1)
            self.call(0x10d7c)
            output.append(int.from_bytes(self.cpu.mem_read(PLAYBACK + index * 16, 4), "little"))
        self.cpu.mem_write(BUTTONS, bytes(4))
        self.call(0x10d7c)
        return output


def _restore_reset_backup(pad: FirmwarePad) -> None:
    reset = profiles.reset_profile(pad.port, SLOT, factory_config)
    pad.check(reset.saved, "single-slot reset failed")
    factory = legacy.unpack_config(reset.profile, SLOT)
    # 56a49f966 serialized a fresh 81-packet store immediately after reset.
    # Checked byte-for-byte against that writer with the same tag and version.
    version = factory.macro_store.version
    with patch.object(macros, "MACRO_STORE_BYTES", 81 * legacy.PKG_SIZE):
        factory.macro_store = legacy.MacroStore(cfg_id=SLOT)
    factory.macro_store.version = version
    backup = Backup(legacy.pack_config(factory))
    pad.record(16, ((1, 128), (45, 0), (55, 256), (112, 0)))
    before = profiles.read_editor(pad.port).baseline
    pad.check(len(backup.data) == 2460 and before.draft().macro("c") is not None, "expected backup and onboard C")
    restored = backup.review(before.packed, SLOT).resolve()
    pad.commands.clear()
    result = profiles.save_editor(pad.port, before, profile=restored)
    pad.check(result.saved and pad.commands.count(166) == 1, "expected one confirmed Save")
    live = pad.reload_saved(result, restored)
    pad.check(not legacy.unpack_config(live).macros(), "recording survived reset backup restore")


def run(image: Path) -> None:
    pad = FirmwarePad(image)
    pad.record(18, ((0, 16), (79, 0), (121, 32), (173, 0)))  # M1 → A then B
    first = profiles.select_and_read(pad.port, SLOT)
    pad.record(16, ((1, 128), (45, 0), (55, 256), (112, 0)))  # C → X then Y
    original = profiles.select_and_read(pad.port, SLOT)
    pad.check(len(original.packed) == 2500 and original.packed[:840] == first.packed[:840],
              "recording changed the profile or its change tag")
    draft = original.draft()
    pad.check([m["key"] for m in draft.macros()] == ["m1", "c"], "lost onboard recordings")
    pad.commands.clear()
    try:
        pad.apply(first.packed, first.packed, save=True)
    except profiles.ProfileWriteRefused:
        pad.check(set(pad.commands) == {4, 161, 163, 172}, "stale Save did not stop at verification")
    else:
        raise AssertionError("A stale Save overwrote an onboard recording")

    draft.set_macro("m2", [dict(key="x", event=MACRO_PRESS, delay=0),
                           dict(key="x", event=MACRO_RELEASE, delay=7)],
                    macro_type=MACRO_WHILE_HELD, interval=13)
    candidate = legacy.pack_config(draft)
    pad.commands.clear()
    staged = pad.apply(original.packed, candidate, save=False)
    pad.check(staged.verified == candidate and not staged.saved and staged.packets == 4,
              "Apply did not verify both edited domains")
    pad.check(pad.mutations() == [164, 165, 173, 174, 173, 174, 174], "unexpected Apply order")
    pad.check(not any(pad.playback(19, 2, 28)), "M2 activated before Save")

    pad.commands.clear()
    saved = pad.apply(candidate, candidate, save=True)
    pad.check(saved.packets == 0 and pad.mutations() == [166], "expected one Save without restaging")
    # The first hold includes tick 0. The repeat starts one tick after the gap.
    repeat = [128] * 7 + [0] * 14 + [128] * 6 + [0]
    pad.check(pad.playback(19, 2, 28) == repeat, "M2 playback after Save")
    live = pad.reload_saved(saved, candidate)
    pad.check(pad.playback(19, 2, 28) == repeat, "M2 playback after reload")

    restored = Backup(original.packed).review(live, SLOT).resolve()
    pad.reload_saved(pad.apply(live, restored, save=True), original.packed)
    pad.check(not any(pad.playback(19, 2, 28)), "M2 survived restore")
    pad.check(pad.playback(18, 0, 122) == [16] * 79 + [0] * 42 + [32], "M1 playback after restore")
    _restore_reset_backup(pad)
    print("Vader 7.1.5.4: two onboard recordings, stale Save refusal, 4-packet Apply, "
          "Save-only, reload, M2 repeat, packed restore with M1 and older reset backup passed")
    for sku in VADER5_SKUS:
        FirmwarePad(image, sku).verify_transfers(FirmwarePad(image, sku))
