# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Apex 5 7.0.4.5 inline profiles, macro playback and per-slot lighting."""

from pathlib import Path
import struct

from flydigi import lighting
from flydigi.application import legacy_profiles as profiles
from flydigi.application.legacy_import import Backup
from flydigi.codecs import legacy
from flydigi.codecs.legacy import framing
from flydigi.domain.controls import MACRO_PRESS, MACRO_RELEASE
from flydigi.domain.models import APEX5_SKUS
from flydigi.effects import MODE_NORMAL
from flydigi.mock.pad import blank_blob

from .images import APEX5
from .legacy_pad import LegacyPad, SLOT
from .machine import INPUT, SRAM

ACTIVE = SRAM + 0x83a
PROFILE = SRAM + 0x3854


class FirmwarePad(LegacyPad):
    """Real configuration and effect handlers with synthetic identity and storage."""

    handlers = {
        4: 0xba0e, 81: 0xbfa2, 82: 0xbfc8, 161: 0xc138, 162: 0xc212,
        163: 0xc244, 164: 0xc2a8, 165: 0xc2f2, 166: 0xc364,
        167: 0xc3a8, 168: 0xc40e, 169: 0xc458,
    }
    read_packets = {163: 42, 167: 19}
    stored_bytes = 840
    store_write, store_read = 0x19192, 0x18644

    def __init__(self, path: Path, device_type: int = 128):
        self.path = f"offline:apex5-7045-{device_type}"
        super().__init__(path, APEX5, device_type=device_type, firmware="7.0.4.5")
        initial = legacy.MappingConfig(blank_blob("Acceptance"), SLOT)
        for side in ("left", "right"):
            initial.set_trigger_effect(side, MODE_NORMAL, [])
        self.cpu.mem_write(PROFILE, legacy.pack_config(initial))
        self.cpu.mem_write(ACTIVE, bytes([SLOT]))
        self.call(0x9a8a)  # Parse the initial profile only. Reload uses command 162.

    ack_ok = staticmethod(framing.ack_ok)

    def command(self, cmd_id, payload=b"", wait=0.3, until=None):
        return self.send(framing.build(cmd_id, payload), wait=wait, until=until)

    def check_request(self, buf) -> None:
        # 81 and 82 omit the checksum. These are the frame lengths of the
        # effect builders exercised here, independent of the host encoder.
        if buf[3] == 81:
            length = {0: 3, 1: 6, 4: 6}.get(buf[7])  # Normal, Race, Lock
            self.check(buf[4] == length, f"unexpected command 81 length or mode {buf[7]}")
            self.check(buf[5] == 1 and buf[6] in (1, 2), "expected single-side Apply")
        elif buf[3] == 82:
            self.check(buf[4] == 11, "unexpected command 82 length")
            self.check(buf[5] in (1, 2), "expected single-side grip binding")
        else:
            super().check_request(buf)

    def tap(self, key: int, duration: int) -> list[int]:
        """Tap for one millisecond, observing the firmware's outgoing XInput mask."""
        output = []
        for tick in range(duration):
            if tick:
                self.call(0x8870, 1)  # Advance active macro and Turbo timers.
            # The input mapper consumes a button mask and two trigger samples.
            self.cpu.mem_write(INPUT, struct.pack("<IHH", 1 << key if tick == 0 else 0, 0, 0))
            self.call(0x8f8a, INPUT, INPUT + 4)
            output.append(int.from_bytes(self.cpu.mem_read(INPUT, 4), "little"))
        return output


def _slot_lighting(pad: FirmwarePad) -> None:
    """Prove the selection side effects before exercising the guarded workflow."""
    def seed(slot, colour):
        pad.storage[f"fdg_buttons_config_{slot}".encode()] = bytes(pad.identity.blobs[slot])
        lights = lighting.LedConfig(pad.identity.led_blob, slot)
        lights.set_solid(colour)
        pad.storage[f"fdg_rgb_config_{slot}".encode()] = bytes(lights.blob)
        return lights

    zero = seed(0, (255, 0, 0))
    original = seed(SLOT, (0, 0, 255))

    # Deliberately address another slot at the packet layer. Both a read
    # and a write header can switch the active profile before a Save.
    pad.check(profiles.read_status(pad.port).raw == SLOT, "unexpected initial slot")
    pad.check(lighting.read_config(pad, 0).blob == zero.blob and profiles.read_status(pad.port).raw == 0,
              "167 did not load slot zero and its lighting")
    staged = original.copy()
    staged.brightness = 42
    lighting.write_config(pad, staged, old=original)
    pad.check(profiles.read_status(pad.port).raw == SLOT, "168 did not select the addressed slot")

    # A refresh must read both working copies without switching away.
    # A separate slot-zero LED read here would discard both edits.
    current = profiles.read_editor(pad.port)
    pad.check(current.profile.raw == current.lighting.slot == SLOT and current.lighting.data == staged.blob,
              "lost staged lighting on read")
    edit = current.profile.draft()
    edit.title = "Work"
    pad.apply(current.profile.packed, legacy.pack_config(edit), save=False)
    working = profiles.read_editor(pad.port)
    pad.check(working.profile.title == "Work" and working.lighting == current.lighting,
              "same-slot refresh did not preserve both working copies")

    lighting.read_config(pad, 0)
    pad.check(profiles.read_status(pad.port).raw == 0, "inactive lighting read did not switch profiles")
    restored = profiles.read_editor(pad.port, select=SLOT)
    pad.check(restored.profile.packed == current.profile.packed and restored.lighting.data == original.blob,
              "expected a lighting selection to discard both unsaved edits")

    before = restored.lighting
    wanted = original.copy()
    wanted.brightness = 66
    result = profiles.apply_lighting(pad.port, before, bytes(wanted.blob), save=True)
    pad.check(result.saved and result.packets == 1 and result.observed.data == wanted.blob,
              "per-slot lighting Save failed")
    pad.check(lighting.read_config(pad, 0).blob == zero.blob, "Save changed slot zero")

    pad.commands.clear()
    try:
        profiles.apply_lighting(pad.port, result.observed, before.data, save=True)
    except profiles.ProfileWriteRefused:
        pad.check(set(pad.commands) == {4, 161}, "stale lighting triggered a selection or write")
    else:
        raise AssertionError("A stale lighting edit switched profiles")
    pad.check(lighting.read_config(pad, SLOT).blob == wanted.blob, "saved lighting lost on reload")
    print("Apex 5 7.0.4.5: 167 and 168 select profiles, same-slot refresh preserves drafts, "
          "switching discards them, per-slot lighting Save, stale edit refusal and reload passed")


def run(image: Path) -> None:
    pad = FirmwarePad(image)
    original = profiles.select_and_read(pad.port, SLOT)
    draft = original.draft()
    pad.check(original.raw == SLOT and len(original.packed) == 840 and draft.proto_version == 0x0301,
              "expected one complete v3.1 slot")
    pad.check(pad.mutations() == [81, 81], "expected both live triggers after selecting the profile")

    # Physical B and M1 use key ids 5 and 18. The firmware returns XInput
    # bits for A, B and X independently of our own mapping decoder.
    a, b, x = 0x1000, 0x2000, 0x4000
    pad.check(pad.tap(5, 2) == [b, 0] and pad.tap(18, 2) == [0, 0], "unexpected baseline outputs")
    draft.set_mapping("b", "x")
    draft.set_macro("m1", [
        dict(key="a", event=MACRO_PRESS, delay=0),
        dict(key="a", event=MACRO_RELEASE, delay=40),
        dict(key="b", event=MACRO_PRESS, delay=60),
        dict(key="b", event=MACRO_RELEASE, delay=40),
    ])
    wanted = legacy.pack_config(draft)
    pad.commands.clear()
    staged = pad.apply(original.packed, wanted, save=False)
    pad.check(staged.verified == wanted and not staged.saved and staged.packets == 5,
              "Apply did not verify the mapping and inline macro")
    transfer = [164, 165, 164, 165, 164, 165, 165, 164, 165, 162]
    pad.check(staged.macro_reapplied and pad.mutations() == transfer + [81, 81],
              "expected changed packets, selection and both live triggers")

    # A stale Save must compare working bytes even while the tag is unchanged.
    pad.commands.clear()
    try:
        pad.apply(original.packed, original.packed, save=True)
    except profiles.ProfileWriteRefused:
        pad.check(pad.mutations() == [81, 81], "stale Save did more than re-engage live effects")
    else:
        raise AssertionError("A stale Save persisted another draft")

    pad.commands.clear()
    saved = pad.apply(wanted, wanted, save=True)
    pad.check(saved.packets == 0 and pad.mutations() == [166, 81, 81], "expected Save without restaging")
    # Same-slot command 162 may skip loading. Only claim macro playback
    # after command 166 rebuilds the playback table, and after reloading.
    macro = [a] * 40 + [0] * 60 + [b] * 40 + [0] * 10
    pad.check(pad.tap(5, 2) == [x, 0] and pad.tap(18, 150) == macro, "playback after Save")
    live = pad.reload_saved(saved, wanted)
    pad.check(pad.tap(5, 2) == [x, 0] and pad.tap(18, 150) == macro, "playback after reload")

    restored = Backup(original.packed).review(live, SLOT).resolve()
    pad.commands.clear()
    recovery = pad.apply(live, restored, save=True)
    pad.check(pad.mutations() == transfer + [166, 81, 81], "unexpected recovery sequence")
    pad.reload_saved(recovery, original.packed)
    pad.check(pad.tap(5, 2) == [b, 0] and not any(pad.tap(18, 150)), "original outputs not restored")
    print("Apex 5 7.0.4.5: 840-byte profile, 5-packet Apply, stale Save refusal, Save-only, "
          "B to X and timed M1 playback after reload, backup restore passed")
    _slot_lighting(FirmwarePad(image))
    for sku in APEX5_SKUS:
        FirmwarePad(image, sku).verify_transfers(FirmwarePad(image, sku))
