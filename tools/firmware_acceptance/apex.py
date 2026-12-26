# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Apex 6 family mapping engine and motor command handlers."""

import struct

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

from flydigi import gpa6, identity, xhaptics
from flydigi.codecs.gpa6 import blocks as ram_blocks, profile as xmul
from flydigi.drivers import apex_profiles
from flydigi.mock.apex6 import FakeApex6

from .images import APEX
from .machine import FLASH, INPUT, RX, SRAM, TX, Machine


class ApexLoader(Machine):
    """Shared 9.0.8.6 mapping engine and selected command handlers."""

    def __init__(self, path):
        super().__init__(path, APEX, 0x2f1c8, 0x4738)

    def load(self, blob):
        self.reset()
        body = ram_blocks.unwrap_blob(bytes(blob), b"XMUL")
        assert self.call(0x24720) == 0
        self.cpu.mem_write(TX, body)
        return self.call(0x248d0, TX, len(body))

    def step(self, buttons):
        self.cpu.mem_write(INPUT, struct.pack("<IB", buttons, 1).ljust(84, b"\0"))
        assert self.call(0x24904, INPUT, 1) == 0
        return int.from_bytes(self.cpu.mem_read(INPUT + 0x26, 2), "little")

    def compare_mock(self):
        """Compare complete replies from the Pro handlers, with synthetic slot data."""
        pad = FirmwarePad(self, sku=150)
        for slot in range(4):
            pad.change_profile(slot)
            pad.global_data[5] = 20 + slot
            pad.configs[slot][5] = xmul.timing(pad.ram(5), double_ms=140 + slot)
            assert gpa6.Protocol(pad).slot() == slot
        for request in ("0102030040", "0112024000", "010200", "011200",
                        "010002004006", "010102004006", "01100140", "01110140",
                        "01020400205520", "01120140", "010202004006"):
            pad.send(pad.report_layout.wrap(gpa6.frame(0x53, bytes.fromhex(request))))
        print("Pro 9.0.8.6 mock matched all four A1 replies and 11 motor replies byte for byte")


class FirmwarePad(FakeApex6):
    """Use firmware for state checks, motor commands and waveform routing.

    The synthetic pad supplies board identity, A3/A4 transfers and slot data. It also
    validates outgoing frames and predicts replies independently. Only the
    firmware replies to A1 and 53 reach the application.
    """

    def __init__(self, chip, *, sku):
        super().__init__(device_type=sku)
        self.set_firmware(0x9086)
        self.chip = chip
        self.trigger_routes = []
        self.grip_samples = []
        self.refused = []
        chip.reset()
        cpu = chip.cpu
        # The waveform handler accesses two peripheral pages after routing.
        # Neither page represents a real peripheral or produces feedback.
        cpu.mem_map(0x40012000, 0x1000)
        cpu.mem_map(0x40020000, 0x1000)
        cpu.mem_write(SRAM + 0x24, b"\1\0\0")
        cpu.mem_write(SRAM + 0x5b43, bytes([bool(self.features & 0x80)]))
        for pc in (0x8950, 0x70dc, 0x15604, 0x1e00c, 0x93d8, 0xbf64, 0x12678, 0x1498a):
            cpu.hook_add(UC_HOOK_CODE, self._service, begin=FLASH + pc, end=FLASH + pc)

    def _service(self, cpu, pc, size, user):
        offset = pc - FLASH
        if offset == 0x1498a:
            # Observe the two routing decisions without interrupting execution.
            sp = cpu.reg_read(arm.UC_ARM_REG_SP)
            self.trigger_routes.append(tuple(int.from_bytes(cpu.mem_read(sp + k, 4), "little")
                                             for k in (0x20, 0x1c)))
            return
        # Board queries, timer, motor output and inactive storage.
        value = {0x8950: 1, 0x70dc: 100, 0x93d8: 1}.get(offset, 0)
        if offset == 0xbf64:
            self.grip_samples.append((cpu.reg_read(arm.UC_ARM_REG_R0) & 255,
                                      cpu.reg_read(arm.UC_ARM_REG_R1) & 255))
        if offset == 0x1e00c:
            slot = cpu.reg_read(arm.UC_ARM_REG_R0) - 3
            assert slot in range(4) and slot != self.slot and cpu.reg_read(arm.UC_ARM_REG_R2) == 4
            cpu.mem_write(cpu.reg_read(arm.UC_ARM_REG_R1), self.configs[slot][5][:4])
            value = 4
        cpu.reg_write(arm.UC_ARM_REG_R0, value)
        cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))

    def send(self, report, wait=0.3, until=None):
        expected = super().send(report, wait)
        command, payload = report[3], bytes(report[5:report[4] + 3])
        if command in (1, 4, 7, 0xa3, 0xa4):
            assert command != 0xa3 or payload[1] in (5, 6)
            if command == 0xa4 and payload[0] == 0:
                assert payload[1] == 5
            replies = expected
        else:
            cpu = self.chip.cpu
            if command == 0xa1:
                blob = self.ram(5)
                cpu.mem_write(SRAM + 0xa960, self.ram(1))
                cpu.mem_write(SRAM + 0x254, struct.pack("<HH", self.slot, len(blob)))
                cpu.mem_write(SRAM + 0x264, blob)
            handler = {0xa1: 0x184b8, 0x53: 0x18fb8, 0x57: 0x18e58}[command]
            cpu.mem_write(TX, payload.ljust(32, b"\0"))
            cpu.mem_write(RX, bytes(32))
            size = self.chip.call(handler, 0, TX, len(payload), RX)
            assert size == (0 if command == 0x57 else 32)
            replies = [bytes(cpu.mem_read(RX, 32))] if size else []
            assert expected == replies, f"mock/firmware mismatch at {command:#x} on SKU {self.device_type}"
            if command == 0x53 and replies[0][3:6] == bytes((0, 0, 1)):
                self.refused.append(payload.hex())
        if replies and until:
            until(replies)
        return replies

    def modes(self):
        return [payload.hex() for command, payload in self.history if command == 0x53]


def _mapping(pad, loader):
    """Apply with the production editor, then play the bytes committed to mock RAM."""
    def bind(blob):
        cfg = xmul.MappingConfig(blob)
        cfg.set_activators("m1", [{"type": "simple", "target": {"type": "btn_gamepad", "id": "x"}}])
        return bytes(cfg.blob)

    def apply(transform, output):
        edited = apex_profiles.edit_ram(pad, 5, transform, expected_uid=pad.uid, expected_slot=0)
        assert edited.data == pad.ram(5)
        assert loader.load(edited.data) == 0
        assert loader.step(1 << 18) == output and loader.step(0) == 0

    before = pad.ram(5)
    apply(bind, 4)
    apply(lambda _: before, 0)


def run(image):
    """Drive the production Fusion lifecycle with deterministic renderer output."""
    for sku, linear in ((149, False), (150, True), (152, True), (153, True),
                        (154, False), (155, False), (156, False), (157, True)):
        pad = FirmwarePad(ApexLoader(image), sku=sku)
        assert bool(pad.features & 0x80) == linear
        if not linear:
            try:
                xhaptics.FusionSession(pad, expected_uid=pad.uid, experimental=True).start()
            except identity.WrongDevice as exc:
                assert "rotary" in str(exc) and not pad.modes()
            else:
                raise AssertionError("Grip-only playback started on rotary hardware")

        with xhaptics.FusionSession(pad, expected_uid=pad.uid, experimental=True,
                                    stream_triggers=True, stream_grips=linear, clock=lambda: 0) as session:
            assert session.info["device_type"] == pad.device_type
            assert pad.modes() == (["0102030040", "0112024000"] if linear else ["0102030040"])
            # Prime with three 8 ms packets. Non-neutral input on disabled
            # columns must not reach rotary grips.
            session._feed_routed([(mask | (12 if linear else 0), 1 / 3, 0.41, -0.41)
                                  for mask in (1, 2, 3) for _ in range(8)])
            for index in range(3):
                assert session.tick(index * 0.008)
                payload = pad.frames[-1][4:29]
                assert payload[0] == (0x9c if linear else 0x84) + index
                assert payload[1:] == bytes([170, 180, 75] if linear else [170, 128, 128]) * 8
            # The pinned 9.0.8.6 handler maps even single-side selectors to both triggers.
            assert pad.trigger_routes == [(1, 1)] * 3
            assert len(pad.grip_samples) == (48 if linear else 0)
            assert pad.grip_samples[1::2] == ([(154, 102)] * 24 if linear else [])
            assert pad.chip.cpu.mem_read(SRAM + 0x6212, 2) == b"\1\1"

        assert pad.frame_count == 3 and not session.dirty
        assert pad.chip.cpu.mem_read(SRAM + 0x6212, 2) == bytes(2)
        assert pad.chip.cpu.mem_read(SRAM + 0x6650, 2) == bytes(2)
        # Native cleanup replays saved records without waiting for replies.
        # The Pro handler refuses the last two requests. Check those replies
        # against the mock without inferring physical restoration.
        assert pad.modes() == (
            ["0102030040", "0112024000", "010200", "011200",
             "010000", "010100", "0110014b", "0111013c"] if linear else
            ["0102030040", "010200", "010000", "010100"])
        assert pad.refused == (["0110014b", "0111013c"] if linear else [])
        _mapping(pad, ApexLoader(image))
        print(f"Apex 6 SKU {pad.device_type} simulated board: Fusion setup, three selectors, "
              "stop, RAM replay, M1 to X and mapping reset passed")
