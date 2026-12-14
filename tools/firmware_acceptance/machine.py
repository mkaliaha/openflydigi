# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bounded Cortex-M calls using verified images and in-memory peripherals."""

from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB
from unicorn import arm_const as arm

from .images import Image

FLASH, SRAM = 0x08000000, 0x20000000
TX, RX, INPUT = SRAM + 0x10000, SRAM + 0x10100, SRAM + 0x11000


class Machine:
    def __init__(self, path: Path, image_spec: Image, offset=0, length=0):
        image = image_spec.read(path)
        self.data = image[offset:offset + length]
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        self.cpu.mem_map(FLASH, 0x40000)
        self.cpu.mem_write(FLASH + 0x5000, image)
        self.cpu.mem_map(SRAM, 0x20000)

    def reset(self):
        self.cpu.mem_write(SRAM, bytes(0x20000))
        self.cpu.mem_write(SRAM, self.data)
        self.cpu.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xf00000)

    def call(self, pc, a=0, b=0, c=0, d=0):
        cpu = self.cpu
        cpu.reg_write(arm.UC_ARM_REG_SP, SRAM + 0x1f000)
        cpu.reg_write(arm.UC_ARM_REG_LR, FLASH + 0x401)
        for i, value in enumerate((a, b, c, d)):
            cpu.reg_write(arm.UC_ARM_REG_R0 + i, value)
        cpu.emu_start(FLASH + pc + 1, FLASH + 0x400, count=500000)
        if cpu.reg_read(arm.UC_ARM_REG_PC) != FLASH + 0x400:
            raise RuntimeError(f"firmware routine {pc:#x} did not return")
        return cpu.reg_read(arm.UC_ARM_REG_R0)
