# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Vader 5 Pro GPA6 main chip with a synthetic board and in-memory storage."""

import contextlib
import struct

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

from flydigi import gpa6
from .images import VADER
from .machine import FLASH, INPUT, RX, TX, Machine


class Firmware(Machine):
    """A synthetic report interface to the actual Thumb command dispatcher."""

    dialect = "gpa6"
    path = "mock:vader5-7228"
    report_layout = gpa6.ReportLayout(0, 32)
    switch_task = 0x22108
    save_task = 0x22e34

    def __init__(self, path):
        super().__init__(path, VADER, 0x311e0, 0x43a8)
        self.store = {}
        self.loads = []
        # Diagnostics, board services, serial number and key/value storage.
        for pc in (0x2ee14, 0x2eee4, 0x20b40, 0x12434, 0x124c4, 0x122bc,
                   0x212bc, 0x20b74, 0x124a8, 0x159bc, 0x15a5c):
            self.cpu.hook_add(UC_HOOK_CODE, self.service, begin=FLASH + pc, end=FLASH + pc)
        # Observe the real return code after the queued mapping load. The
        # "ready" bit alone can be left set by the previous successful load.
        self.cpu.hook_add(UC_HOOK_CODE, self.loaded, begin=FLASH + 0x1866e, end=FLASH + 0x1866e)

    def loaded(self, cpu, pc, size, user):
        self.loads.append(cpu.reg_read(arm.UC_ARM_REG_R0))

    def service(self, cpu, pc, size, user):
        arg = cpu.reg_read(arm.UC_ARM_REG_R0)
        result = 0
        if pc == FLASH + 0x124a8:
            cpu.mem_write(arg, bytes(range(1, 13)))
        elif pc in (FLASH + 0x159bc, FLASH + 0x15a5c):
            key = bytes(cpu.mem_read(arg, 40)).split(b"\0")[0]
            buf = cpu.reg_read(arm.UC_ARM_REG_R1)
            length = cpu.reg_read(arm.UC_ARM_REG_R2)
            if pc == FLASH + 0x159bc:
                value = self.store.get(key, b"")
                out_size = cpu.reg_read(arm.UC_ARM_REG_R3)
                if out_size:
                    cpu.mem_write(out_size, struct.pack("<I", len(value)))
                result = min(len(value), length)
                if result and buf:
                    cpu.mem_write(buf, value[:result])
            else:
                self.store[key] = bytes(cpu.mem_read(buf, length))
        cpu.reg_write(arm.UC_ARM_REG_R0, result)
        cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))

    def boot(self, *, reload=False):
        if not reload:
            self.store.clear()
        self.reset()
        self.loads.clear()
        # Registration, mapping, shortcuts, identity, configuration, event pump.
        for pc in (0x1dd64, 0x18614, 0x18d5c, 0x21b48, 0x21854, 0x22108):
            self.call(pc)
        assert self.activate() == [0]
        return gpa6.Protocol(self)

    def activate(self):
        self.call(0x18748)
        loads, self.loads = self.loads, []
        return loads

    def claim(self, timeout=None):
        return contextlib.nullcontext()

    def check_connected(self):
        """The emulated interface stays open for the entire replay."""

    def send(self, buf, wait=0, until=None):
        assert len(buf) == 33 and buf[0] == 0
        self.cpu.mem_write(TX, bytes(buf[1:]))
        self.cpu.mem_write(RX, bytes(32))
        size = self.call(0x1de70, TX, RX)
        assert size in (0, 32)
        return [bytes(self.cpu.mem_read(RX, size))] if size else []

    def step(self, buttons):
        self.cpu.mem_write(INPUT, struct.pack("<IB", buttons, 1).ljust(70, b"\0"))
        assert self.call(0x187f0, INPUT, 1) == 0
        return int.from_bytes(self.cpu.mem_read(INPUT + 0x24, 2), "little")
