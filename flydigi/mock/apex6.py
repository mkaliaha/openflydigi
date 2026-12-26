# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Stateful GPA6 emulator. These are explicit firmware assumptions, not a pad.

The wire decoder is independent of the production encoder. Area 1 is assumed
volatile; area-0 trigger writes update RAM 6 and clear unused record bytes,
as measured on Pro 9.0.6.8. Pro 9.0.8.6 and Vader 7.2.2.8 retain overrides across
profile switches. Other models reload the selected profile's motor modes.
Grip and trigger waveform channels require their respective runtime setup.
On these two builds Mode 0 reloads the saved motor records. The dispatcher
can accept commands outside the driver's policy. No claim is made about
actuator response, receiver timing or selector routing.
"""
from collections import deque
import binascii
import contextlib
import struct
import threading
import zlib

from ..codecs.gpa6 import blocks, layout as xmul
from ..device import DeviceBusy
from ..domain.models import APEX6_PRO_SKUS, code_for
from ..gpa6 import ReportLayout


class FakeApex6:
    """Set auto_advance=False to inspect deferred actions before run_tasks()."""

    dialect = "gpa6"
    fd = None
    main_firmware = 0x7010
    _other_firmware = (0, 0, 0x1010, 0, 0, 0)
    _info_status = bytes((5, 0, 0, 0))
    mapping_version = 9
    _mapping_extensions = b""
    _press_times = (500, 250)
    _light_payload = bytes((0, 0))

    def __init__(self, device_type=150, *, features=0xf7, uid=None, usb_product=None,
                 layout=None, versions=(22, 19, 10), path="mock:apex6", auto_advance=True):
        self.path = path
        self.device_type, self.features = device_type, features
        self.usb_product = usb_product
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
            mapping[0] = mapping[32] = 2  # Both halves use motor layout 2.
            mapping[23:27] = bytes((1, 75, 1, 60))
            self.maps.append(mapping)
        # Synthetic configuration data, not factory/vendor assets. Encoding
        # here is deliberately independent of the production readers.
        self.global_data = bytearray(82)
        self.global_data[0] = 1
        self.global_data[5:7] = bytes((10, 1))
        self.global_data[9:18] = b"Mock Apex"
        self.global_data[43:46] = struct.pack("<HB", 1000, 12)
        self.configs = []
        for _ in range(4):
            mapping = (b"XMUL" + struct.pack("<I", self.mapping_version) + b"\x01\0\0\0"
                       + struct.pack("<HHI", *self._press_times, 0)
                       + bytes((0, 0, 0, 0, 1, 0, 0, 0)) + bytes(12)
                       + self._mapping_extensions + b"\xff\0")
            payload = self._light_payload
            header = b"LGHT" + struct.pack("<HI", 2, len(payload))
            lighting = header + struct.pack("<H", sum(header)) + payload + struct.pack("<H", sum(payload))
            def wrap(data):
                return struct.pack("<HH", len(data) + 4, binascii.crc_hqx(data, 0xffff)) + data
            self.configs.append({4: wrap(lighting), 5: wrap(mapping)})
        self.stored_configs = [dict(config) for config in self.configs]
        self.auto_advance = auto_advance
        self._pending_slots = deque()
        self._pending_save = False
        self._pending_reset = False
        self._stored_slot = self.slot
        self._overrides = {}
        self._init_profile_state()
        self.transfer = None
        self._a3_snapshot = (None, b"")
        self.history = deque(maxlen=256)
        self.frames = deque(maxlen=256)
        self.frame_count = 0
        self.faults = {}  # command -> deque of None/error/packet_error/drop/malformed/write_error/disconnect
        self._lock = threading.RLock()
        self._entry_for = None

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

    def _saved_motor(self, target):
        mapping = self.maps[self.slot]
        if target < 2:
            offset, widths = 1 + 11 * target, (0, 10, 3)
        else:
            offset, widths = 23 + 2 * (target - 16), (0, 1)
        mode = mapping[offset]
        size = widths[mode] if mode < len(widths) else 0
        return mode, bytes(mapping[offset + 1:offset + 1 + size])

    def set_firmware(self, version):
        self.main_firmware = version
        if self._apex_firmware in (0x9041, 0x9068, 0x9086):
            self.features = 0x9f if self.device_type in APEX6_PRO_SKUS else 0x1f
            self.versions = (25, 110, 10) if version == 0x9086 else (22, 19, 10)

    @property
    def _apex_firmware(self):
        return self.main_firmware if code_for(self.device_type, self.usb_product) == "k6" else None

    @property
    def _apex9086(self):
        return self._apex_firmware == 0x9086

    @property
    def _vader7228(self):
        return code_for(self.device_type, self.usb_product) == "f5" and self.main_firmware == 0x7228

    @property
    def _paired_dispatcher(self):
        """The two exact builds checked by tools/firmware_acceptance/parity.py."""
        return self._apex9086 or self._vader7228

    @property
    def _queued_profiles(self):
        return self._apex9086

    def _init_profile_state(self):
        self._factory_globals = bytes(self.global_data)
        self._factory_maps = [bytes(motors) for motors in self.maps]
        self._factory_configs = [dict(config) for config in self.stored_configs]
        self._stored_globals = bytes(self.global_data[2:])
        self._stored_maps = [bytes(motors[:32]) for motors in self.maps]
        self._load_slot(self.slot)

    def _load_slot(self, slot):
        self.slot = slot
        self.runtime = {t: self._overrides.get(t, self._saved_motor(t)) for t in (16, 17)}
        self.trigger_runtime = {t: self._overrides.get(t, self._saved_motor(t)) for t in (0, 1)}

    def change_profile(self, slot):
        # A switch flushes the outgoing profile, including its index.
        # The new active index waits for the next save or switch.
        if self._queued_profiles and slot != self.slot:
            self._flush()
        self._load_slot(slot)

    def _flush(self):
        slot = self.slot
        self.stored_configs[slot] = dict(self.configs[slot])
        self._stored_globals = bytes(self.global_data[2:])
        self._stored_maps[slot] = bytes(self.maps[slot][:32])
        self._stored_slot = slot

    def _factory_reset(self):
        self.global_data = bytearray(self._factory_globals)
        self.maps = [bytearray(motors) for motors in self._factory_maps]
        self.stored_configs = [dict(config) for config in self._factory_configs]
        self.slot = self._stored_slot = 0
        self._init_profile_state()
        self.power_cycle()

    def run_tasks(self):
        """Process an acknowledged reset, or any queued switches and Save."""
        with self.claim():
            if self._pending_reset:
                self._factory_reset()
                return
            while self._pending_slots:
                # Selection was checked against the active slot at dispatch.
                self._flush()
                self._load_slot(self._pending_slots.popleft())
            if self._pending_save:
                self._flush()
                self._pending_save = False

    def power_cycle(self):
        """Restart from saved blocks, dropping queued work and volatile overrides."""
        self._pending_slots.clear()
        self._pending_save = False
        self._pending_reset = False
        self._overrides.clear()
        if self._queued_profiles:
            self.slot = self._stored_slot
            self.global_data[2:] = self._stored_globals
            for motors, stored in zip(self.maps, self._stored_maps):
                motors[:32] = stored
                motors[32:] = bytes([2]) + bytes(31)
        self.configs = [dict(config) for config in self.stored_configs]
        self.transfer = None
        self._a3_snapshot = (None, b"")
        self.takeover_active = False
        self.raw_motion = False
        self._load_slot(self.slot)

    def _select_slot(self, slot):
        if self._queued_profiles:
            if slot != self.slot:
                self._pending_slots.append(slot)
            return bytes([slot]) + self.config_state()[1:]
        self.change_profile(slot)
        return self.config_state()

    def _save_slot(self, slot):
        if self._queued_profiles:
            self._pending_save = True
            return
        if slot != self.slot:
            raise ValueError("invalid profile save")
        self.stored_configs[self.slot] = dict(self.configs[self.slot])

    def _transfer_slot(self, slot):
        if self._queued_profiles:
            # A4 staging survives a switch. Each ACK and commit uses
            # the slot active at dispatch, even if begin saw another.
            return self.slot
        if self.slot != slot:
            raise ValueError("profile changed during RAM write")
        return slot

    def _commit_ram(self, ram_id, data):
        self.configs[self.slot][ram_id] = data
        # A4 alone queues no storage task on Apex 6 firmware 9.0.8.6. Keep the
        # conservative immediate persistence assumption on older builds.
        if not self._apex9086:
            self.stored_configs[self.slot][ram_id] = data

    def _transfer_reply(self, payload):
        operation = payload[0]
        if operation == 3:
            self.transfer = None
            return bytes([3, 0, 0, self.slot]) + bytes(6)
        if operation == 0:
            ram_id = payload[1]
            length, crc = struct.unpack("<HI", payload[2:])
            if ram_id not in (4, 5) or not 1 <= length <= 4096:
                raise ValueError("invalid RAM write target/length")
            self.transfer = (ram_id, self.slot, length, crc, bytearray())
            return struct.pack("<4BHI", 0, 0, ram_id, self.slot, length, crc)
        if self.transfer is None:
            if self._paired_dispatcher and operation in (1, 2):
                # Includes a late commit after abort or refusal.
                return bytes([0, 0, 2]) + bytes(7)
            raise ValueError("RAM write has not begun")

        ram_id, slot, length, crc, content = self.transfer
        slot = self._transfer_slot(slot)
        if operation == 1:
            offset, count = struct.unpack("<HB", payload[1:4])
            end = offset + count
            if count > 16 or len(payload) != count + 4:
                raise ValueError("invalid RAM chunk")
            if self._paired_dispatcher:
                # Offsets address a zeroed staging buffer. The receipt
                # carries the highest byte reached, even after a retry.
                if end > length:
                    self.transfer = None
                    return struct.pack("<4BHI", 1, 2, ram_id, slot, len(content), 0)
                if end > len(content):
                    content.extend(bytes(end - len(content)))
                content[offset:end] = payload[4:]
            elif not count or end > length:
                raise ValueError("invalid RAM chunk")
            elif offset == len(content):
                content.extend(payload[4:])
            elif end != len(content) or content[offset:] != payload[4:]:
                raise ValueError("conflicting or out-of-order RAM chunk")
            return struct.pack("<4BHI", 1, 0, ram_id, slot, len(content), 0)
        if operation != 2:
            raise ValueError("unsupported RAM write operation")

        # A commit consumes staging even when refused. Its receipt describes
        # the received bytes, before any firmware conversion of the mapping.
        self.transfer = None
        received = len(content), zlib.crc32(content)
        if struct.unpack("<HI", payload[1:]) != received or (length, crc) != received:
            if not self._paired_dispatcher:
                raise ValueError("RAM commit length/CRC mismatch")
            candidate = None
        elif self._paired_dispatcher and ram_id == 5:
            candidate = self._import_mapping(bytes(content))
        else:
            candidate = bytes(content)
        if candidate is not None:
            self._commit_ram(ram_id, candidate)
        status = 4 if candidate is None else 0
        return struct.pack("<4BHI", 2, status, ram_id, slot, *received)

    def _import_mapping(self, blob):
        # The XMUL envelope is checked at A4 commit. Lighting is opaque.
        if (blob[4:8] != b"XMUL" or struct.unpack_from("<HH", blob) !=
                (len(blob), binascii.crc_hqx(blob[4:], 0xffff))):
            return None
        return _vader_mapping(blob) if self._vader7228 else blob

    def ram(self, ram_id):
        if ram_id == 1:
            return bytes((1, self.slot)) + self.global_data[2:]
        if ram_id == 6:
            # A3 exposes the saved records followed by the live overrides.
            motors = bytearray(self.maps[self.slot])
            for target, (mode, params) in self._overrides.items():
                offset = 32 + (1 + 11 * target if target < 2 else 23 + 2 * (target - 16))
                data = bytes([mode]) + (params if target < 2 else params[:1])
                motors[offset:offset + len(data)] = data
            return bytes(motors)
        return bytes(self.configs[self.slot][ram_id])

    def _slot_mapping(self, slot):
        return self.configs[slot][5]

    def _a3_data(self, ram_id, *, refresh):
        # These dispatchers cache one block across chunks. A switch changes
        # the slot in the reply header while the cached bytes stay intact.
        if not self._paired_dispatcher:
            return self.ram(ram_id)
        cached_id, data = self._a3_snapshot
        if refresh or cached_id != ram_id:
            data = self.ram(ram_id)
            self._a3_snapshot = (ram_id, data)
        return data

    def config_state(self):
        # A1 exposes the XMUL envelope CRCs, independent of lighting and
        # motors. The global checksum uses the same magic in place of the
        # two RAM 1 prefix bytes (Vader 7.2.2.8 and Apex 6 9.0.6.8/9.0.8.6).
        crcs = [int.from_bytes(self._slot_mapping(slot)[2:4], "little") for slot in range(4)]
        global_crc = binascii.crc_hqx(b"XMUL" + self.global_data[2:], 0xffff)
        return struct.pack("<B5H", self.slot, *crcs, global_crc)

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

    def _packet_error(self, command):
        # A normal GPA6 error has packet count/index 0/0 and status 1.
        # Emit all three bytes explicitly, including the two header bytes.
        return self._reply(command, b"\0\0\1", v21=True)

    def _motor_reply(self, payload):
        if len(payload) < 3 or payload[0] not in (0, 1) or payload[1] not in (0, 1, 2, 16, 17, 18):
            return self._reply(0x53, b"\x01")
        area, target, mode = payload[:3]
        params = payload[3:]
        measured = self._paired_dispatcher
        trigger = target <= 2
        # Both runtime handlers reject these saved modes before
        # touching the overrides, including requests addressing both sides.
        # Older evidence covers the individual replay commands only.
        if area == 1:
            if measured and (mode == 1 or (mode == 2 and (trigger or self._vader7228))):
                return self._packet_error(0x53)
            if self._apex_firmware in (0x9041, 0x9068) and target in (16, 17) and mode == 1:
                return self._packet_error(0x53)
            if self._apex_firmware == 0x9068 and target in (0, 1) and mode == 2 and params == b"\x00\x40\x06":
                return self._packet_error(0x53)

        if trigger:
            if mode == 3:
                valid = area == 1 and len(params) == 2 and (self._vader7228 or self.features & 0x10)
            elif mode == 4:
                valid = (area == 1 and (target != 2 or measured) and len(params) == 4
                         and params[0] in (0, 1) and (self._vader7228 or self.features & 0x10))
            else:
                valid = mode < 3 and len(params) == (0, 10, 3)[mode]
        else:
            valid = (area == 1 or measured) and ((mode == 0 and not params)
                    or (mode == 1 and len(params) == 1)
                    or (area == 1 and mode == 2 and self.features & 128
                        and (len(params) == 2 if measured else params == b"\x40\x00")))
        if not valid:
            return self._packet_error(0x53) if measured else self._reply(0x53, b"\x01")

        runtime = self.trigger_runtime if trigger else self.runtime
        for side in {2: (0, 1), 18: (16, 17)}.get(target, (target,)):
            if area == 0:
                offset, size = (1 + side * 11, 11) if trigger else (23 + (side - 16) * 2, 2)
                self.maps[self.slot][offset:offset + size] = bytes([mode]) + params.ljust(size - 1, b"\0")
                if side in self._overrides:
                    continue  # An active override lasts until the runtime stop.
            elif measured:
                if mode == 0:
                    self._overrides.pop(side, None)
                    runtime[side] = self._saved_motor(side)
                    continue
                self._overrides[side] = mode, params
            runtime[side] = mode, params
        return self._reply(0x53, b"\0")

    def check_connected(self):
        if self._entry_for is not None:
            entry = self._entry_for(self.path)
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
            if fault == "packet_error":
                reply = self._packet_error(command)
            elif fault == "error":
                reply = self._reply(command, b"\x01")
            elif command == 1:
                info = bytearray(25)
                info[0:2] = bytes((self.device_type, 1))
                info[6:10] = self._info_status
                info[10:24] = struct.pack(">7H", self.main_firmware, *self._other_firmware)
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
                changing = payload[0] != self.slot
                reply = self._reply(command, self._select_slot(payload[0]))
            elif command == 0xa7:
                if len(payload) != 2 or payload[0] != 1 or payload[1] > 3:
                    raise ValueError("invalid profile save")
                self._save_slot(payload[1])
                reply = self._reply(command, b"\0")
            elif command == 0xaf:
                if payload != b"\xff":
                    return [self._packet_error(command)]
                self._pending_reset = True
                reply = self._reply(command, b"\0")
            elif command == 0xa4:
                reply = self._reply(command, self._transfer_reply(payload), v21=True)
            elif command == 0xa3:
                if len(payload) < 2 or payload[1] not in (1, 4, 5, 6):
                    raise ValueError("unsupported RAM read")
                operation, ram_id = payload[:2]
                if operation == 1 and len(payload) == 2:
                    data = self._a3_data(ram_id, refresh=True)
                    reply = self._reply(command, struct.pack("<4BHI", 1, 0, ram_id,
                                        self.slot, len(data), zlib.crc32(data)), v21=True)
                elif operation == 0 and len(payload) == 4 and payload[3] in (16, 20):
                    index = payload[2]
                    width = payload[3]
                    data = self._a3_data(ram_id, refresh=index == 0)
                    chunk = data[index * width:(index + 1) * width]
                    if not chunk:
                        raise ValueError("invalid RAM chunk index")
                    reply = self._reply(command, struct.pack("<4BH2B", 0, 0, ram_id,
                                        self.slot, len(data), index, len(chunk)) + chunk, v21=True)
                else:
                    raise ValueError("unsupported RAM read operation")
            elif command == 0x53:
                reply = self._motor_reply(payload)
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
            try:
                if fault == "drop":
                    return []  # mutation happened, ACK lost
                if fault == "malformed":
                    reply = reply[:-1] + bytes([reply[-1] ^ 0xff])
                replies = [reply]
                if command == 0x10 and self.raw_motion:
                    # One checksummed representative of the independently enabled
                    # stream. The motion observer also handles real samples.
                    replies.append(self._reply(0xef, b""))
                if until and until(replies):
                    return replies
                if command == 0xa2 and changing:
                    if self.auto_advance:
                        self.run_tasks()
                    if self.slot == payload[0]:
                        replies.append(self._reply(0xa1, self.config_state()))
                        if until:
                            until(replies)
                return replies
            finally:
                # A dropped or malformed reply cannot undo a queued command.
                if self.auto_advance and (self._pending_slots or self._pending_save or self._pending_reset):
                    self.run_tasks()


def _vader_mapping(blob):
    """Model the Vader 7.2.2.8 A4 import of XMUL 1.8/1.9, independent
    of the editor's deliberate conversion to 1.10. None means status 4.
    """
    if len(blob) < 12:
        return None
    if struct.unpack_from("<I", blob, 8)[0] not in (8, 9):
        return blob
    try:
        parsed = xmul.parse(blob)
    except ValueError:
        return None
    if (any(layer.number != index for index, layer in enumerate(parsed.layers))
            or xmul.legacy_extension_error(parsed.extensions)):
        return None
    for kind, start, stop in parsed.extensions:
        motion = parsed.data[start + 2:stop]
        if kind != 5 or len(motion) != 24 or motion[12] != 1:
            continue
        # Only left-stick gyro causes this conversion. The old record
        # numbers IMU axes from one and uses different inversion signs.
        x, y = motion[21:23]
        keys = [motion[i:i + 2] for i in range(13, 21, 2) if motion[i + 1] != 255]
        if not (1 <= x <= 3 and 1 <= y <= 3) or len(keys) > 2:
            return None
        inversion = motion[11] ^ int(x != 1) ^ (2 * int(y == 1))
        tilt = (bytes((x - 1, y - 1, 0, inversion)) + motion[:9] + bytes([len(keys)])
                + b"".join(keys) + b"\0\xff" * (2 - len(keys)))
        data = bytearray(parsed.data)
        data[4] = 10
        data[start:stop] = bytes((33, len(tilt))) + tilt
        return blocks.wrap_blob(data)
    return blob


def _vader5_extensions():
    """Construct the 7.2.2.8 default XMUL records from their field values."""
    stick = bytes((13, 0, 255, 255)) + bytes(8)
    linear = bytes((0, 0, 255, 255)) + bytes(7)
    # Identity curve, disabled gyro, LB activation, X/Y axes and mouse radius.
    gyro = linear + bytes((0, 0, 0, 4, 0, 255, 0, 255, 0, 255, 1, 2, 32))
    trigger_vibration = bytes((0,)) + linear

    def grip(start, end, first, second):
        return bytes((1, 0, start, 255, end, 2, *first, *second, 0, 0))

    records = (stick, stick, linear, linear, gyro, trigger_vibration, trigger_vibration,
               grip(76, 153, (55, 98), (132, 126)), grip(97, 194, (85, 142), (175, 172)))
    return b"".join(bytes((key, len(data))) + data for key, data in enumerate(records, 1))


class FakeVader5(FakeApex6):
    """Vader 7.2.2.8 configuration and storage with synthetic profiles.

    The desktop advances queued tasks after dispatch. Set auto_advance=False
    and call run_tasks() to exercise the gap between ACK and execution.
    Set sparse=True for an XMUL profile without the default extensions.
    Use tools/replay-vader5 for mapping activation and playback.
    """

    main_firmware = 0x7228
    _other_firmware = (0,) * 6
    _info_status = bytes((5, 69, 1, 0))
    mapping_version = 8
    _press_times = (300, 400)
    _light_payload = bytes((5, 80, 50, 0))
    _queued_profiles = True

    def __init__(self, *, uid="01" * 13 + "000000", path="mock:vader5", auto_advance=True, sparse=False,
                 device_type=130, usb_product=None):
        if not sparse:
            self._mapping_extensions = _vader5_extensions()
        super().__init__(device_type=device_type, usb_product=usb_product, features=0x27, uid=uid,
                         versions=(22, 110, 10), path=path,
                         auto_advance=auto_advance)
        self.global_data[5:7] = bytes((15, 0))
        self.global_data[9:41] = bytes(32)
        self.global_data[41] = self.global_data[54] = 1
        self.global_data[45] = 10
        self.global_data[50:54] = bytes((2,)) * 4
        for motors in self.maps:
            motors[1:5] = motors[12:16] = bytes((2, 0, 64, 1))
            motors[24] = motors[26] = 64
        self._mapping_dirty = False
        self._stored_mappings = set()
        self._init_profile_state()

    def _commit_ram(self, ram_id, data):
        if ram_id == 5 and self.configs[self.slot][5] != data:
            self._mapping_dirty = True
        self.configs[self.slot][ram_id] = data

    def _flush(self):
        slot = self.slot
        if self._mapping_dirty or self.configs[slot][5] != self.stored_configs[slot][5]:
            self._stored_mappings.add(slot)
        self._mapping_dirty = False
        super()._flush()

    def power_cycle(self):
        self._mapping_dirty = False
        super().power_cycle()

    def _factory_reset(self):
        self._stored_mappings.clear()
        super()._factory_reset()

    def _slot_mapping(self, slot):
        if slot == self.slot:
            return self.configs[slot][5]
        # Untouched inactive slots have no stored XMUL record.
        return self.stored_configs[slot][5] if slot in self._stored_mappings else b""

    def send(self, report, wait=0.3, until=None):
        if report[3] not in (1, 4, 7, 0xa0, 0xa1, 0xa2, 0xa3, 0xa4, 0xa7, 0xaf, 0x53):
            raise AssertionError("unexpected configuration command on Vader")
        if (not self._vader7228 and report[3] == 0x53 and
                (report[5] != 0 or report[6] > 1 or report[7] not in (0, 2))):
            raise AssertionError("unexpected motor command on Vader")
        return super().send(report, wait, until)


def build_pad(path, index, entry, *, entry_for=None):
    if entry.get("code") == "f5":
        pad = FakeVader5(device_type=int(entry.get("device_type", 130)), usb_product=entry.get("usb_product"),
                         uid=entry.get("uid", f"{index + 1:026x}000000"), path=path)
    else:
        pad = FakeApex6(device_type=int(entry.get("device_type", 149)), usb_product=entry.get("usb_product"),
                       uid=entry.get("uid", f"{index + 1:032x}"), path=path)
    if "firmware" in entry:
        parts = (entry["firmware"] or "0.0.0.0").split(".")
        if len(parts) != 4 or any(len(part) != 1 for part in parts):
            raise ValueError("expected four firmware nibbles")
        pad.set_firmware(int("".join(parts), 16))
    if pad._apex_firmware in (0x9068, 0x9086):
        # Both captured SKU 150 profiles used the same RAM 6 motor records.
        for motors in pad.maps:
            motors[1:5] = motors[12:16] = bytes((2, 0, 64, 6))
            motors[24] = motors[26] = 64
        pad._init_profile_state()
    pad.features = int(entry.get("features", pad.features))
    pad.versions = tuple(entry.get("versions", pad.versions))
    pad._entry_for = entry_for
    return pad
