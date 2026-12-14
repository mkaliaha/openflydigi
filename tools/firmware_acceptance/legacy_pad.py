# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Shared offline report adapter for the Apex 5 and legacy Vader 5 Pro.

Call the Thumb command handlers directly. Command 1, chip serial numbers,
recorder samples, storage and board notifications are synthetic.
"""
from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

from flydigi import blobs, identity
from flydigi.application import legacy_profiles as profiles
from flydigi.codecs import legacy
from flydigi.drivers import legacy_profiles as packets
from flydigi.drivers.legacy_sessions import LegacyProfiles
from flydigi.mock.pad import FakePad

from .images import Image
from .machine import FLASH, SRAM, Machine

SLOT = 2
REPORT = SRAM + 0xd000
CHIP_SERIAL = 0x1ffff7e8


class LegacyPad(Machine):
    """Run a build's actual configuration and UID handlers."""

    path: str
    handlers: dict[int, int]
    read_packets: dict[int, int]
    stored_bytes: int
    store_write: int
    store_read: int
    notifications: tuple[int, ...] = ()

    def __init__(self, path: Path, image: Image, *, device_type: int, firmware: str):
        super().__init__(path, image)
        self.identity = FakePad(device_type=device_type, firmware=firmware)
        self.cpu.mem_map(CHIP_SERIAL & ~0xfff, 0x1000)
        self._board(bytes(range(1, 13)))
        self.storage = {f"fdg_cfg_random_{i}".encode(): b"\xff\xff" for i in range(8)}
        self.commands: list[int] = []
        for offset in (self.store_write, self.store_read, *self.notifications):
            self.cpu.hook_add(UC_HOOK_CODE, self._service, begin=FLASH + offset, end=FLASH + offset)
        self.reset()

    def _board(self, serial: bytes) -> None:
        # Both zero-initialized fixtures prefix the last 11 serial bytes
        # with 14 20. The UID reply itself comes from command 4 below.
        self.cpu.mem_write(CHIP_SERIAL, serial)
        self.uid = self.identity.uid = (b"\x14\x20" + serial[1:]).hex()
        self.port = LegacyProfiles(self, self.uid)

    def check(self, ok: bool, message: str) -> None:
        if not ok:
            raise AssertionError(f"{self.path}: {message}")

    def _service(self, cpu, pc, size, user) -> None:
        result = 0  # Successful write or ignored notification.
        if pc - FLASH in (self.store_read, self.store_write):
            name = bytes(cpu.mem_read(cpu.reg_read(arm.UC_ARM_REG_R0), 60)).split(b"\0", 1)[0]
            address = cpu.reg_read(arm.UC_ARM_REG_R1)
            length = cpu.reg_read(arm.UC_ARM_REG_R2)
            if pc - FLASH == self.store_write:
                self.storage[name] = bytes(cpu.mem_read(address, length))
            else:
                data = self.storage[name]
                self.check(len(data) == length, "unexpected storage read size")
                cpu.mem_write(address, data)
                result = length
        cpu.reg_write(arm.UC_ARM_REG_R0, result)
        cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))

    def claim(self):
        return nullcontext(self)

    def check_request(self, buf) -> None:
        """Validate framing before calling a handler directly, outside the USB loop."""
        end = 3 + buf[4]
        self.check(end < len(buf) and buf[end] == (sum(buf[3:end]) & 255), f"bad checksum for command {buf[3]}")

    def send(self, buf, wait=0, until=None) -> list[bytes]:
        self.check(len(buf) == 32 and buf[:3] == b"\x03\x5a\xa5", "invalid legacy report")
        cmd = buf[3]
        if cmd == 1:
            return self.identity.send(buf, wait=wait, until=until)
        self.check_request(buf)
        self.commands.append(cmd)
        self.cpu.mem_write(REPORT, bytes(buf[1:]))
        packets = []
        count = self.read_packets.get(cmd, 1)
        for index in range(count):
            if index:
                self.cpu.mem_write(REPORT + 3, b"\xff")  # Continue the current stream.
            self.call(self.handlers[cmd], REPORT)
            reply = b"\x04" + bytes(self.cpu.mem_read(REPORT, 31))
            self.check(reply[3] == cmd, f"unexpected reply to command {cmd}")
            if cmd in self.read_packets:
                # All these fixtures use XInput slots, so the stream must
                # report the requested slot on every packet.
                self.check(reply[4:7] == bytes([count, index, buf[5]]), f"bad command {cmd} stream")
            if cmd == 174:
                self.check(reply[6] == buf[5], "macro acknowledgement index mismatch")
            packets.append(reply)
            if until is not None:
                self.check(until(packets) == (index == count - 1), f"command {cmd} completion mismatch")
        return packets

    def mutations(self) -> list[int]:
        """Exclude status and reads of the already active slot."""
        return [cmd for cmd in self.commands if cmd not in (4, 161, 163, 172)]

    def verify_transfers(self, replacement: LegacyPad) -> None:
        """Seed identical flash and compare working bytes, active slot and saved tag."""
        mock = self.identity
        for slot in (0, 1):
            self.storage[f"fdg_buttons_config_{slot}".encode()] = bytes(mock.blobs[slot])
            self.storage[f"fdg_rgb_config_{slot}".encode()] = bytes(mock.led_slots.get(slot, mock.led_blob))
            if 172 in self.handlers:
                self.storage[f"fdg_macro_ex_config_{slot}".encode()] = bytes(mock.macro_blobs[slot][:1656])
        for ctrl in (self, mock):
            self._stray_packets(ctrl)
        for read in self.read_packets:
            for destination in (0, 1):
                original = blobs.read_blob(mock, read, destination, "fixture")
                for ctrl in (self, mock):
                    self._transfer(ctrl, read, destination, original)
        self._switch_after_header()
        replacement.storage.update(self.storage)
        replacement._board(bytes(range(0xa1, 0xad)))
        self.check(identity.read_uid(replacement) == replacement.uid != self.uid, "replacement UID")
        self.check(packets.apply_config(replacement, 0), "replacement selection")
        self._switch_after_header(replacement)
        print(f"{self.path}: firmware and mock agree on {len(self.read_packets)} transfer types, "
              "interleaved UID/status, working bytes, saved tags and shared packet offset. "
              "Slot and controller changes after header stopped before data")

    def _stray_packets(self, ctrl) -> None:
        """A receiver can forward data to a peer that missed the header."""
        for start, previous in enumerate((None, *self.read_packets)):
            if previous is not None:
                # Complete a one-packet transfer before switching slots.
                data = blobs.read_blob(ctrl, previous, 0, "source")
                header = bytes([0, start, 1, 20])
                self.check(blobs.acked(ctrl, previous + 1, header, 0.5), "prior header")
                packet = b"\0" + data[start * 20:start * 20 + 20]
                self.check(blobs.acked(ctrl, previous + 2, packet, 0.5), "prior data")
            for read in self.read_packets:
                # All data handlers use the same last start, initially zero,
                # even for an index beyond the previous header's count.
                expected = blobs.read_blob(ctrl, read, 1, "destination")
                offset = (start + 1) * 20
                expected[offset + 5] ^= 1
                data = b"\1" + expected[offset:offset + 20]
                label = f"{type(ctrl).__name__} packet {read + 2} after {previous}"
                self.check(blobs.acked(ctrl, read + 2, data, 0.5), label)
                self.check(blobs.read_blob(ctrl, read, 1, label) == expected, label)
        self.check(packets.apply_config(ctrl, 0), "discard stray data")

    def _transfer(self, ctrl, read: int, destination: int, original: bytearray) -> None:
        """Run an intentionally unguarded two-packet transfer with or without a switch."""
        label = f"{type(ctrl).__name__} command {read}, slot {destination}"
        self.check(blobs.read_blob(ctrl, read, destination, label) == original, f"{label} fixture")
        # Packet 11 includes the mapping tag. 161 must still report its saved
        # value while a fresh 163 reads the new bytes in the working profile.
        index = 11 if read == 163 else 1
        changed = bytearray(original)
        header = bytes([0, index, 2, 20])
        self.check(blobs.acked(ctrl, read + 1, header, 0.5), f"{label} header")
        if destination:
            self.check(packets.apply_config(ctrl, destination), f"{label} switch")
        for offset in range(2):
            self.check(identity.read_uid(ctrl) == self.uid, f"{label} UID")
            status = packets.read_status(ctrl)
            self.check(status and status["raw_active"] == destination, f"{label} active")
            start = (index + offset) * 20
            changed[start + 5] ^= offset + 1
            payload = bytes([offset]) + changed[start:start + 20]
            self.check(blobs.acked(ctrl, read + 2, payload, 0.5), f"{label} packet {offset}")
        self.check(blobs.read_blob(ctrl, read, destination, label) == changed, f"{label} working bytes")
        self.check(packets.read_status(ctrl)["versions"][destination] == 0xffff, f"{label} saved tag")
        self.check(packets.apply_config(ctrl, 1 - destination), f"{label} switch away")
        self.check(blobs.read_blob(ctrl, read, destination, label) == original, f"{label} unsaved bytes")

    def _switch_after_header(self, replacement: LegacyPad | None = None) -> None:
        """Interrupt production Save with a slot switch or a new receiver peer."""
        before = profiles.read_editor(self.port, select=0).baseline
        candidate = before.draft()
        candidate.title = "Renamed"
        send = self.send

        def interrupt(buf, **kwargs):
            nonlocal send
            result = send(buf, **kwargs)
            if buf[3] == 164:
                if replacement is None:
                    self.check(packets.apply_config(self, 1), "switch after header failed")
                else:
                    send = replacement.send
            return result

        self.commands.clear()
        if replacement is not None:
            replacement.commands.clear()
        with patch.object(self, "send", interrupt):
            try:
                profiles.save_editor(self.port, before, profile=legacy.pack_config(candidate))
            except profiles.ProfileWriteRefused:
                if replacement is None:
                    self.check(self.commands[-4:] == [164, 162, 4, 161], "expected refusal before data")
                else:
                    self.check(self.commands[-1:] == [164] and replacement.commands == [4],
                               "expected replacement UID check before any data")
            else:
                raise AssertionError("Save continued after a slot or controller switch")

    def apply(self, previous: bytes, candidate: bytes, *, save: bool) -> profiles.WriteResult:
        result = profiles.apply_profile(self.port, profiles.ProfileEdit(
            SLOT, SLOT, previous, candidate, save, raw=SLOT))
        if save:
            self.check(result.saved and result.verified is not None, "Save unconfirmed")
            self.check(result.data_version not in (0xffff, int.from_bytes(previous[225:227], "little")),
                       "unchanged Save tag")
        return result

    def reload_saved(self, saved: profiles.WriteResult, expected: bytes) -> bytes:
        """Discard SRAM. Let command 162 load the saved slot from simulated flash."""
        self.reset()
        self.check(profiles.activate(self.port, SLOT).acknowledged, "slot activation failed")
        current = profiles.select_and_read(self.port, SLOT)
        tag = profiles.read_status(self.port).versions[SLOT]
        self.check(tag == saved.data_version == current.draft().data_version, "saved version mismatch")
        # Only the change tag differs. On Vader the final four transfer bytes are padding.
        size = self.stored_bytes
        wanted = expected[:225] + tag.to_bytes(2, "little") + expected[227:size]
        self.check(current.packed[:size] == saved.verified[:size] == wanted, "reloaded profile mismatch")
        return current.packed
