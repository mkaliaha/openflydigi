# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Stateful GPA6 emulator. These are explicit firmware assumptions, not a pad.

The wire decoder is independent of the production encoder. Area 1 is assumed
volatile; area-0 trigger writes update RAM 6 and clear unused record bytes,
as measured on Pro 9.0.6.8. Profile selection resets live motor modes.
Grip and trigger waveform channels require their respective runtime setup.
No claim is made about actuator response, receiver timing or selector routing.
In particular, the emulator accepts grip mode-1 restoration, which the tested
Pro firmware 9.0.6.8 refuses; passing lifecycle tests do not resolve that gap.
"""
from collections import deque
import binascii
import contextlib
import struct
import threading
import zlib

from ..device import DeviceBusy
from ..gpa6 import ReportLayout


class FakeApex6:
    dialect = "gpa6"
    fd = None
    main_firmware = 0x7010
    mapping_version = 9

    def __init__(self, device_type=150, *, features=0xf7, uid=None,
                 layout=None, versions=(22, 19, 10), path="mock:apex6"):
        self.path = path
        self.device_type, self.features = device_type, features
        self.uid = uid or "000102030405060708090a0b0c0d0e0f"
        self.report_layout = layout or ReportLayout(0, 32)
        self.versions = versions
        self.present = True
        self.takeover_active = False
        self.raw_motion = False
        self.slot = 0
        self.maps = []
        for _ in range(4):
            mapping = bytearray(64)
            mapping[0] = 2
            mapping[23:27] = bytes((1, 75, 1, 60))
            self.maps.append(mapping)
        # Synthetic configuration data, not factory/vendor assets. Encoding
        # here is deliberately independent of the production readers.
        self.global_data = bytearray(82)
        self.global_data[0:2] = struct.pack("<H", 82)
        self.global_data[5:7] = bytes((10, 1))
        self.global_data[9:18] = b"Mock Apex"
        self.global_data[43:46] = struct.pack("<HB", 1000, 12)
        self.configs = []
        for _ in range(4):
            mapping = (b"XMUL" + struct.pack("<I", self.mapping_version) + b"\x01\0\0\0"
                       + struct.pack("<HHI", 500, 250, 0)
                       + bytes((0, 0, 0, 0, 1, 0, 0, 0)) + bytes(12) + b"\xff\0")
            header = b"LGHT" + struct.pack("<HI", 2, 2)
            lighting = header + struct.pack("<H", sum(header)) + bytes(4)
            def wrap(data):
                return struct.pack("<HH", len(data) + 4, binascii.crc_hqx(data, 0xffff)) + data
            self.configs.append({4: wrap(lighting), 5: wrap(mapping)})
        self.stored_configs = [dict(config) for config in self.configs]
        self.transfer = None
        self.runtime = {0x10: (1, b"\x4b"), 0x11: (1, b"\x3c")}
        self.trigger_runtime = {0: (0, b""), 1: (0, b"")}
        self.history = deque(maxlen=256)
        self.frames = deque(maxlen=256)
        self.frame_count = 0
        self.faults = {}  # command -> deque of None/error/packet_error/drop/malformed/write_error/disconnect
        self._lock = threading.RLock()
        self._bus = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        pass

    @contextlib.contextmanager
    def claim(self, timeout=5):
        if not self._lock.acquire(timeout=timeout):
            raise DeviceBusy("emulated Apex 6 is in use")
        try:
            yield self
        finally:
            self._lock.release()

    def change_profile(self, slot):
        self.slot = slot
        mapping = self.maps[slot]
        self.runtime = {target: (mapping[offset], bytes(mapping[offset + 1:offset + 2])
                                if mapping[offset] else b"")
                        for target, offset in ((16, 23), (17, 25))}
        self.trigger_runtime = {target: (mapping[offset], bytes(
            mapping[offset + 1:offset + 1 + (0, 10, 3)[mapping[offset]]]))
            for target, offset in ((0, 1), (1, 12))}

    def power_cycle(self):
        """Restart from saved blocks; tested Pro edits persist without A7 too.

        The emulator persists A4 commits immediately as a conservative model.
        Hardware tests establish persistence, not the exact flash-write timing.
        """
        self.configs = [dict(config) for config in self.stored_configs]
        self.transfer = None
        self.takeover_active = False
        self.raw_motion = False
        self.change_profile(self.slot)

    def ram(self, ram_id):
        if ram_id == 1:
            return bytes(self.global_data)
        if ram_id == 6:
            return bytes(self.maps[self.slot])
        return bytes(self.configs[self.slot][ram_id])

    def config_state(self):
        # Fingerprint composition is an emulator assumption. The protocol
        # exposes these CRC16s without specifying their firmware coverage.
        crcs = [binascii.crc_hqx(self.configs[slot][4] + self.configs[slot][5]
                               + self.maps[slot], 0xffff) for slot in range(4)]
        return struct.pack("<B5H", self.slot, *crcs,
                           binascii.crc_hqx(self.global_data, 0xffff))

    def _reply(self, command, payload, v21=False):
        report = bytearray(32)
        report[:3] = bytes((0x5a, 0xa5, command))
        start = 3 if v21 else 5
        if not v21:
            report[3:5] = b"\x01\x00"
        report[start:start + len(payload)] = payload
        report[31] = sum(report[2:31]) & 255
        if self.report_layout.input_ids != (0,):
            report = bytes([self.report_layout.input_ids[0]]) + report
        return bytes(report)

    def check_connected(self):
        if self._bus:
            from . import entry_for
            entry = entry_for(self.path)
            if entry is None or not entry.get("present", True):
                raise OSError("emulated Apex 6 disconnected")
        if not self.present:
            raise OSError("emulated Apex 6 disconnected")

    def send(self, report, wait=0.3, until=None):
        with self.claim():
            self.check_connected()
            layout = self.report_layout
            if len(report) != layout.output_size + 1 or report[0] != layout.output_id:
                raise ValueError("legacy or incorrect HID report rejected by Apex 6")
            body = bytes(report[1:33])
            if body[:2] != b"\x5a\xa5" or any(report[33:]):
                raise ValueError("invalid private frame/padding")
            if sum(body[2:31]) & 255 != body[31] or not 2 <= body[3] <= 29:
                raise ValueError("invalid private frame checksum/length")
            command, payload = body[2], body[4:body[3] + 2]
            if any(body[body[3] + 2:31]):
                raise ValueError("invalid private frame padding")
            self.history.append((command, payload))
            faults = self.faults.get(command)
            fault = faults.popleft() if faults else None
            if fault == "write_error":
                raise OSError("emulated HID write failure")
            if fault == "disconnect":
                self.present = False
                raise OSError("emulated disconnect during write")
            if fault in ("error", "packet_error"):
                reply = self._reply(command, b"\x01")
                if fault == "packet_error":
                    # A transport-level refusal, distinct from a success
                    # packet whose command-specific status byte is nonzero.
                    reply = bytearray(reply)
                    prefix = int(layout.input_ids != (0,))
                    reply[prefix + 3] = 0
                    reply[prefix + 31] = sum(reply[prefix + 2:prefix + 31]) & 255
                    reply = bytes(reply)
            elif command == 1:
                info = bytearray(25)
                info[0:2] = bytes((self.device_type, 1))
                info[6] = 5
                info[10:24] = struct.pack(">7H", self.main_firmware, 0, 0, 0x1010, 0, 0, 0)
                info[24] = self.features
                reply = self._reply(command, info)
            elif command == 4:
                reply = self._reply(command, bytes.fromhex(self.uid))
            elif command == 7:
                reply = self._reply(command, struct.pack("<3H", *self.versions))
            elif command == 0x10:
                # Pro 9.0.6.8 status: active at byte 0, permission at byte 4.
                # This is not the legacy transport-flags/owner-name layout.
                status = bytearray(25)
                status[0] = self.takeover_active
                status[4] = self.global_data[49] == 1
                reply = self._reply(command, status)
            elif command == 0x11:
                if (len(payload) != 27 or payload[0] != 0xff or payload[1] not in (0, 1)
                        or payload[2:] != b"\xff\xff\xff" + bytes(22)):
                    raise ValueError("invalid raw motion routing request")
                if self.features & 1:
                    self.raw_motion = bool(payload[1])
                return []
            elif command == 0x1c:
                if len(payload) != 21 or payload[0] not in (0, 1):
                    raise ValueError("invalid cooperative takeover request")
                # Measured single-caller grant/release behavior only; owner
                # arbitration, expiry and raw input streaming are not modeled.
                self.takeover_active = bool(payload[0] and self.global_data[49] == 1)
                granted = not payload[0] or self.takeover_active
                reply = self._reply(command, bytes([granted]))
            elif command == 0xa1:
                reply = self._reply(command, self.config_state())
            elif command == 0xa0:
                fields = {20: (6, 1), 25: (41, 1), 23: (42, 1),
                          32: (5, 1), 33: (43, 2), 34: (45, 1),
                          37: (49, 1), 38: (54, 1)}
                field = payload[0]
                if field not in fields or len(payload) != fields[field][1] + 1:
                    raise ValueError("invalid global field write")
                offset, width = fields[field]
                self.global_data[offset:offset + width] = payload[1:]
                if field == 37 and not payload[1]:
                    self.takeover_active = False
                reply = self._reply(command, bytes([0, field]))
            elif command == 0xa2:
                if len(payload) != 1 or payload[0] > 3:
                    raise ValueError("invalid profile slot")
                self.change_profile(payload[0])
                reply = self._reply(command, self.config_state())
            elif command == 0xa7:
                if payload != bytes([1, self.slot]):
                    raise ValueError("invalid profile save")
                self.stored_configs[self.slot] = dict(self.configs[self.slot])
                reply = self._reply(command, b"\0")
            elif command == 0xa4:
                operation = payload[0]
                if operation == 3:
                    self.transfer = None
                    ack = bytes([3, 0, 0, self.slot]) + bytes(6)
                elif operation == 0:
                    ram_id = payload[1]
                    length, crc = struct.unpack("<HI", payload[2:])
                    if ram_id not in (4, 5) or not 1 <= length <= 4096:
                        raise ValueError("invalid RAM write target/length")
                    self.transfer = (ram_id, self.slot, length, crc, bytearray())
                    ack = struct.pack("<4BHI", 0, 0, ram_id, self.slot, length, crc)
                else:
                    if self.transfer is None:
                        raise ValueError("RAM write has not begun")
                    ram_id, slot, length, crc, content = self.transfer
                    if self.slot != slot:
                        raise ValueError("profile changed during RAM write")
                    if operation == 1:
                        offset, count = struct.unpack("<HB", payload[1:4])
                        if not 1 <= count <= 16 or len(payload) != count + 4:
                            raise ValueError("invalid RAM chunk")
                        if offset == len(content):
                            content.extend(payload[4:])
                        elif offset + count != len(content) or content[offset:] != payload[4:]:
                            raise ValueError("conflicting or out-of-order RAM chunk")
                        if len(content) > length:
                            raise ValueError("RAM chunk exceeds target length")
                        ack = struct.pack("<4BHI", 1, 0, ram_id, slot, len(content), 0)
                    elif operation == 2:
                        if (struct.unpack("<HI", payload[1:]) != (length, crc)
                                or len(content) != length or zlib.crc32(content) != crc):
                            raise ValueError("RAM commit length/CRC mismatch")
                        self.configs[slot][ram_id] = bytes(content)
                        # On Pro 9.0.6.8 an A4 edit survived a full controller
                        # and receiver power cycle without a separate A7 save.
                        self.stored_configs[slot][ram_id] = bytes(content)
                        self.transfer = None
                        ack = struct.pack("<4BHI", 2, 0, ram_id, slot, length, crc)
                    else:
                        raise ValueError("unsupported RAM write operation")
                reply = self._reply(command, ack, v21=True)
            elif command == 0xa3:
                if len(payload) < 2 or payload[1] not in (1, 4, 5, 6):
                    raise ValueError("unsupported RAM read")
                operation, ram_id = payload[:2]
                data = self.ram(ram_id)
                if operation == 1 and len(payload) == 2:
                    reply = self._reply(command, struct.pack("<4BHI", 1, 0, ram_id,
                                        self.slot, len(data), zlib.crc32(data)), v21=True)
                elif operation == 0 and len(payload) == 4 and payload[3] in (16, 20):
                    index = payload[2]
                    width = payload[3]
                    chunk = data[index * width:(index + 1) * width]
                    if not chunk:
                        raise ValueError("invalid RAM chunk index")
                    reply = self._reply(command, struct.pack("<4BH2B", 0, 0, ram_id,
                                        self.slot, len(data), index, len(chunk)) + chunk, v21=True)
                else:
                    raise ValueError("unsupported RAM read operation")
            elif command == 0x53:
                valid = (len(payload) >= 3 and payload[0] in (0, 1)
                         and payload[1] in (0, 1, 2, 16, 17, 18))
                if valid:
                    target, mode, params = payload[1], payload[2], payload[3:]
                    if target <= 2:
                        if mode == 3:
                            valid = (payload[0] == 1 and len(params) == 2
                                     and self.features & 0x10)
                        elif mode == 4:
                            valid = (payload[0] == 1 and target in (0, 1)
                                     and len(params) == 4 and params[0] in (0, 1)
                                     and self.features & 0x10)
                        else:
                            valid = mode < 3 and len(params) == (0, 10, 3)[mode]
                    else:
                        valid = payload[0] == 1 and ((mode == 0 and not params)
                                 or (mode == 1 and len(params) == 1)
                                 or (mode == 2 and params == b"\x40\x00" and self.features & 128))
                if valid:
                    runtime = self.trigger_runtime if target <= 2 else self.runtime
                    for side in ({2: (0, 1), 18: (16, 17)}.get(target, (target,))):
                        runtime[side] = mode, params
                        if payload[0] == 0:
                            offset = 1 + side * 11
                            self.maps[self.slot][offset:offset + 11] = bytes([mode]) + params.ljust(10, b"\0")
                reply = self._reply(command, bytes([0 if valid else 1]))
            elif command == 0x57:
                if len(payload) != 25 or payload[0] & 0xe0 != 0x80:
                    raise ValueError("invalid waveform control byte")
                selector = payload[0] & 3
                if payload[0] & 4:
                    if selector > 2 or not self.features & 0x10:
                        raise ValueError("unsupported trigger waveform target")
                    targets = (0, 1) if selector == 2 else (selector,)
                    if any(self.trigger_runtime[t][0] != 3 for t in targets):
                        raise ValueError("waveform received before trigger setup")
                elif any(x != 128 for x in payload[1::3]):
                    raise ValueError("disabled trigger column must be neutral")
                if payload[0] & 0x18 and not self.features & 0x80:
                    raise ValueError("rotary grips have no waveform channels")
                for bit, side in ((8, 16), (16, 17)):
                    if payload[0] & bit and self.runtime[side][0] != 2:
                        # Neutral cleanup is accepted after partial setup too.
                        column = 2 if side == 16 else 3
                        if any(x != 128 for x in payload[column::3]):
                            raise ValueError("waveform received before grip setup")
                self.frames.append(body)
                self.frame_count += 1
                return []
            else:
                raise ValueError(f"legacy/unsupported command 0x{command:02x} refused")
            if fault == "drop":
                return []  # mutation happened, ACK lost
            if fault == "malformed":
                reply = reply[:-1] + bytes([reply[-1] ^ 0xff])
            replies = [reply]
            if command == 0x10 and self.raw_motion:
                # One checksummed representative of the independently enabled
                # stream. The motion observer also handles real samples.
                replies.append(self._reply(0xef, b""))
            if until:
                until(replies)
            return replies


class FakeVader5(FakeApex6):
    """Vader command subset. Use tools/replay-vader5 for activation and persistence."""

    main_firmware = 0x7228
    mapping_version = 8

    def __init__(self, *, uid="01" * 13 + "000000", path="mock:vader5"):
        super().__init__(device_type=130, features=0x27, uid=uid, versions=(22, 110, 10), path=path)
        self.global_data[9:18] = b"Mock F5\0\0"
        for motors in self.maps:
            motors[1:5] = motors[12:16] = bytes((2, 0, 64, 1))

    def ram(self, ram_id):
        data = super().ram(ram_id)
        return bytes((1, self.slot)) + data[2:] if ram_id == 1 else data

    def send(self, report, wait=0.3, until=None):
        if report[3] not in (1, 4, 7, 0xa0, 0xa1, 0xa2, 0xa3, 0xa4, 0xa7, 0x53):
            raise AssertionError("unexpected configuration command on Vader")
        if report[3] == 0x53 and (report[5] != 0 or report[6] > 1 or report[7] not in (0, 2)):
            raise AssertionError("unexpected motor command on Vader")
        return super().send(report, wait, until)


def build_pad(path, index, entry):
    if entry.get("code") == "f5":
        pad = FakeVader5(uid=entry.get("uid", f"{index + 1:026x}000000"), path=path)
        pad.device_type = int(entry.get("device_type", pad.device_type))
        pad.features = int(entry.get("features", pad.features))
        pad.versions = tuple(entry.get("versions", pad.versions))
        if "firmware" in entry:
            parts = (entry["firmware"] or "0.0.0.0").split(".")
            if len(parts) != 4 or any(len(part) != 1 for part in parts):
                raise ValueError("expected four firmware nibbles")
            pad.main_firmware = int("".join(parts), 16)
        pad._bus = True
        return pad
    pad = FakeApex6(device_type=int(entry.get("device_type", 149)),
                   features=int(entry.get("features", 0xf7)),
                   uid=entry.get("uid", f"{index + 1:032x}"), path=path)
    pad._bus = True
    return pad
