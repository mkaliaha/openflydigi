# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Shared offline report adapter for the Apex 5 and legacy Vader 5 Pro.

Call the Thumb command handlers directly. The USB identity, recorder samples,
storage and board notifications are synthetic. See docs/protocol/profiles.md.
"""
from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

from flydigi.application import legacy_profiles as profiles
from flydigi.drivers.legacy_sessions import LegacyProfiles
from flydigi.mock.pad import FakePad

from .images import Image
from .machine import FLASH, SRAM, Machine

SLOT = 2
REPORT = SRAM + 0xd000


class LegacyPad(Machine):
    """Run a build's actual configuration handlers, stubbing identity and storage."""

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
        self.uid = self.identity.uid
        self.port = LegacyProfiles(self, self.uid)
        self.storage = {f"fdg_cfg_random_{i}".encode(): b"\xff\xff" for i in range(8)}
        self.commands: list[int] = []
        for offset in (self.store_write, self.store_read, *self.notifications):
            self.cpu.hook_add(UC_HOOK_CODE, self._service, begin=FLASH + offset, end=FLASH + offset)
        self.reset()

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
        if cmd in (1, 4):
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
        return [cmd for cmd in self.commands if cmd not in (161, 163, 172)]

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
