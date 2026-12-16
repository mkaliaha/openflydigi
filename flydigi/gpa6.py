# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Experimental Apex 6 protocol, independent of the Apex 5 profile dialect.

Wire facts come from the pinned web client and xHaptics Engine 5.0.1.4 in
docs/research/apex6.md, with wired and receiver Apex 6 Pro checks on firmware 9.0.6.8.
Identity, bounded configuration edits and volatile grip output are implemented.
The grip-session motor lifecycle follows the native engine without mode ACKs; exact
live-mode restoration remains unresolved on the tested firmware.
"""
from dataclasses import dataclass
import math
import struct
import time
import zlib

from .codecs.gpa6.wire import (
    PRODUCT_IDS, SKUS, FEATURES, RAM_CHUNK_SIZE, MAX_RAM_SIZE, ProtocolError, ReplyTimeout,
    CommandRejected, ReloadRequired, motor_restore, grip_restore,
)


@dataclass(frozen=True)
class ReportLayout:
    output_id: int
    output_size: int
    input_ids: tuple = (0,)

    def wrap(self, frame):
        if len(frame) != 32 or not 32 <= self.output_size <= 64:
            raise ProtocolError("GPA6 needs a 32–64 byte output report")
        # hidraw requires the zero placeholder even for unnumbered outputs.
        return bytes([self.output_id]) + frame.ljust(self.output_size, b"\0")

    def unwrap(self, report):
        if self.input_ids == (0,):
            return bytes(report)  # unnumbered Linux reads have no placeholder
        if not report or report[0] not in self.input_ids:
            return b""
        return bytes(report[1:])


def report_layout(descriptor, *, unnumbered_size=None):
    """Read HID global items and vendor collections; never assume report ID 3.

    Reject ambiguous/undersized outputs instead of guessing a Linux framing.
    Report sizes include all fields of a report, including constant padding.
    """
    state = {"page": 0, "id": 0, "size": 0, "count": 0}
    stack, collections = [], []
    sizes, vendor = {}, set()
    pos = 0
    while pos < len(descriptor):
        prefix = descriptor[pos]
        pos += 1
        if prefix == 0xfe:
            raise ProtocolError("unsupported HID long item")
        size = (0, 1, 2, 4)[prefix & 3]
        if pos + size > len(descriptor):
            raise ProtocolError("truncated HID descriptor")
        value = int.from_bytes(descriptor[pos:pos + size], "little")
        pos += size
        kind, tag = (prefix >> 2) & 3, prefix >> 4
        if kind == 1:
            field = {0: "page", 7: "size", 8: "id", 9: "count"}.get(tag)
            if field:
                state[field] = value
            elif tag == 10:
                stack.append(state.copy())
            elif tag == 11:
                if not stack:
                    raise ProtocolError("unbalanced HID globals")
                state = stack.pop()
        elif kind == 0:
            if tag == 10:
                collections.append(state["page"] == 0xffa0 or any(collections))
            elif tag == 12:
                if not collections:
                    raise ProtocolError("unbalanced HID collection")
                collections.pop()
            elif tag in (8, 9):
                key = (tag, state["id"])
                sizes[key] = sizes.get(key, 0) + state["size"] * state["count"]
                if any(collections):
                    vendor.add(key)
    outputs = [(rid, sizes[(tag, rid)]) for tag, rid in vendor if tag == 9]
    inputs = tuple(sorted(rid for tag, rid in vendor if tag == 8))
    if collections or stack or len(outputs) != 1 or not inputs:
        raise ProtocolError("ambiguous or incomplete vendor HID reports")
    rid, bits = outputs[0]
    if bits % 8 or not 256 <= bits <= 512 or not 0 <= rid <= 255:
        raise ProtocolError("unsupported GPA6 output report size/id")
    if any(not 0 <= report_id <= 255 or sizes[(8, report_id)] % 8
           or not 256 <= sizes[(8, report_id)] <= 512 for report_id in inputs):
        raise ProtocolError("unsupported GPA6 input report size/id")
    if 0 in inputs and inputs != (0,):
        raise ProtocolError("mixed numbered/unnumbered HID input reports")
    if unnumbered_size is not None and (
            rid != 0 or inputs != (0,) or bits != 8 * unnumbered_size
            or sizes[(8, 0)] != 8 * unnumbered_size):
        raise ProtocolError(f"Expected unnumbered {unnumbered_size}-byte input and output reports")
    return ReportLayout(rid, bits // 8, inputs)


def frame(command, payload=b""):
    if len(payload) > 27:
        raise ValueError("GPA6 payload exceeds 27 bytes")
    buf = bytearray(32)
    buf[:4] = bytes((0x5a, 0xa5, command, len(payload) + 2))
    buf[4:4 + len(payload)] = payload
    buf[31] = sum(buf[2:31]) & 255
    return bytes(buf)


def _payload(body, command, size, v21=False):
    if len(body) < 4 or body[:3] != bytes((0x5a, 0xa5, command)):
        return None
    start = 3 if v21 else 5
    error = not v21 and body[3] == 0
    count = 1 if error else (size(body[start:]) if callable(size) else size)
    end = start + count
    # Both compact web replies and padded engine replies occur in the source.
    # Unlike the web parser, a corrupt checksum is never accepted as an ACK.
    for check in dict.fromkeys((end, 31, len(body) - 1)):
        if check < end or check >= len(body):
            continue
        if any(body[end:check]) or any(body[check + 1:]):
            continue
        if (sum(body[2:check]) & 255) != body[check]:
            continue
        if error:
            raise CommandRejected(command, body[start])
        if not v21 and body[3:5] != b"\x01\x00":
            raise ProtocolError("unexpected GPA6 packet count/index")
        return body[start:end]
    raise ProtocolError(f"malformed GPA6 reply to 0x{command:02x}")


def _decode_info(p):
    return {"device_type": p[0], "connection_mode": p[1],
            # GPA6's mode byte is not the legacy Apex 5 ConnectType enum.
            # Confirmed by testing direct USB and receiver separately.
            "connect_type": {0: "wired", 1: "dongle"}.get(p[1], "unknown"),
            "mac": ":".join(f"{b:02X}" for b in reversed(p[2:6])) if any(p[2:6]) else None,
            "battery_level": p[6] & 15, "charging": bool(p[6] >> 4),
            "firmware": tuple(struct.unpack(">7H", p[10:24])),
            "features_raw": p[24],
            **{key: bool(p[24] & (1 << bit)) for bit, key in enumerate(FEATURES)}}


def parse_uid_reply(body):
    payload = _payload(body, 0x04, 16)
    return payload.hex() if payload is not None else None


def parse_motion_status(body):
    payload = _payload(body, 0x10, 25)
    if payload is None:
        raise ProtocolError("expected GPA6 transport status")
    return bool(payload[0])


def parse_motion(body):
    """Decode an unwrapped GPA6 operator frame into gyro and acceleration."""
    if (len(body) < 32 or body[:3] != b"\x5a\xa5\xef"
            or sum(body[2:31]) & 255 != body[31]):
        return None
    gx, gy, gz, ax, ay, az = struct.unpack_from("<6h", body, 17)
    return (gy, -gx, -gz), (ax, az, -ay)


def check_mapping_crc(state, mapping, when):
    """Compare A1's active slot with a reviewed, wrapped XMUL block."""
    if (mapping is not None and mapping[4:8] == b"XMUL"
            and state[1 + state[0]] != int.from_bytes(mapping[2:4], "little")):
        raise ReloadRequired(f"mapping changed on the controller {when}")


class Protocol:
    def __init__(self, ctrl):
        if getattr(ctrl, "dialect", None) != "gpa6":
            raise ProtocolError("not a GPA6 command interface")
        self.ctrl = ctrl
        self.layout = ctrl.report_layout

    def write(self, command, payload=b""):
        self.ctrl.send(self.layout.wrap(frame(command, payload)), wait=0)

    def ask(self, command, size, payload=b"", v21=False, *, timeout=0.6):
        def parse(reply):
            return _payload(self.layout.unwrap(reply), command, size, v21)
        replies = self.ctrl.send(self.layout.wrap(frame(command, payload)),
                                 wait=timeout, until=lambda seen: parse(seen[-1]) is not None)
        for reply in replies:
            found = parse(reply)
            if found is not None:
                return found
        raise ReplyTimeout(f"no GPA6 reply to 0x{command:02x}")

    def info(self, *, timeout=0.6):
        return _decode_info(self.ask(1, 25, timeout=timeout))

    def uid(self):
        return self.ask(4, 16).hex()

    def versions(self):
        return struct.unpack("<3H", self.ask(7, 6))

    def rumble_reporting(self, op):
        """Send the GPA6 reporting switch (1, 3 to start, 2 to stop)."""
        if op not in (1, 2, 3):
            raise ValueError("unknown rumble reporting operation")
        # Unlike ordinary GPA6 frames, the checksum immediately follows op.
        body = bytes.fromhex("5a a5 fc 03") + bytes((op, op - 1)) + bytes(26)

        def matches(reply):
            b = self.layout.unwrap(reply)
            return (len(b) >= 11 and b[:6] == bytes.fromhex("5a a5 fc 08 01") + bytes((op,))
                    and sum(b[2:10]) & 255 == b[10])

        replies = self.ctrl.send(self.layout.wrap(body), wait=0.25, until=lambda seen: matches(seen[-1]))
        for reply in replies:
            if matches(reply):
                status = self.layout.unwrap(reply)
                if status[6] != 1 or status[7] != int(op != 2):
                    raise ProtocolError(f"unexpected rumble reporting status for operation {op}")
                return
        raise ReplyTimeout(f"no rumble reporting status for operation {op}")

    def motion_in_use(self):
        """Observe takeover and unsolicited EF on this handle before changing routing."""
        # A takeover starts EF on the tested receiver. Raw-only routing can
        # start EF independently, with no established route-state readback.
        replies = self.ctrl.send(self.layout.wrap(frame(0x10)), wait=0.060)
        status = None
        streaming = False
        for reply in replies:
            body = self.layout.unwrap(reply)
            if parse_motion(body) is not None:
                streaming = True
            elif body[:3] == b"\x5a\xa5\x10":
                status = parse_motion_status(body)
        if streaming:
            return True
        if status is None:
            raise ReplyTimeout("no GPA6 transport status during motion probe")
        return status

    def set_raw_motion(self, enabled):
        """Route raw input only, leaving the other GPA6 transport fields as they are."""
        payload = bytes((0xff, int(enabled), 0xff, 0xff, 0xff)) + bytes(22)
        self.write(0x11, payload)

    def slot(self):
        return self.config_state()[0]

    def config_state(self):
        """Active slot, four slot CRC16s and the global CRC16 (command A1)."""
        state = struct.unpack("<B5H", self.ask(0xa1, 11))
        slot = state[0]
        if slot > 3:
            raise ProtocolError(f"invalid active slot {slot}")
        return state

    def ram_info(self, ram_id):
        """A3 QUERY_RAM: slot, byte length and CRC32 of a current RAM block."""
        if ram_id not in (1, 4, 5, 6):
            raise ValueError("unsupported configuration RAM ID")
        p = self._ask_ram(10, bytes((1, ram_id)))
        if p[:3] != bytes((1, 0, ram_id)) or p[3] > 3:
            raise ProtocolError("RAM query status, ID or slot mismatch")
        return struct.unpack("<BHI", p[3:])

    def _ask_ram(self, size, payload):
        # Firmware 9.0.6.8 occasionally misses a RAM read reply. A3 is read
        # only: retry an unanswered request, retaining all echo/CRC checks.
        # Malformed replies, wrong targets and device errors still fail fast.
        for attempt in range(3):
            try:
                return self.ask(0xa3, size, payload, v21=True)
            except ReplyTimeout:
                if attempt == 2:
                    raise

    def read_ram(self, ram_id, *, expected=None):
        """Return the raw bytes, including any block-specific header."""
        return self.read_bank(ram_id, expected=expected)[1]

    def read_bank(self, ram_id, *, expected=None):
        """Read a bounded RAM block, verifying every echo and its CRC32.

        Before/after fingerprints detect changes during the transfer. These
        are consistency checks, not a firmware transaction or flash backup.
        Never wrap the one-byte index for blocks larger than 4096 bytes.
        """
        with self.ctrl.claim():
            before = self.ram_info(ram_id)
            if expected is not None and before != expected:
                raise ReloadRequired("RAM fingerprint changed before read")
            return before[0], self.read_queried_ram(ram_id, before, recheck=True)

    def read_queried_ram(self, ram_id, fingerprint, *, cached=None, recheck=False):
        """Consume a fresh A3 query under the caller's claim. Fetch only changed bytes."""
        slot, total, crc = fingerprint
        if total > MAX_RAM_SIZE:
            raise ProtocolError(f"RAM {ram_id} exceeds the {MAX_RAM_SIZE}-byte read limit")
        if cached is not None and len(cached) == total and zlib.crc32(cached) == crc:
            return cached
        data = bytearray()

        def payload_size(p):
            if len(p) < 8 or p[7] > RAM_CHUNK_SIZE:
                raise ProtocolError("invalid RAM chunk header/size")
            return 8 + p[7]

        for index in range((total + RAM_CHUNK_SIZE - 1) // RAM_CHUNK_SIZE):
            count = min(RAM_CHUNK_SIZE, total - len(data))
            p = self._ask_ram(payload_size, bytes((0, ram_id, index, RAM_CHUNK_SIZE)))
            if p[:3] != bytes((0, 0, ram_id)) or p[3] > 3 or p[6] != index:
                raise ProtocolError("RAM chunk status, ID, slot or index mismatch")
            if struct.unpack_from("<BH", p, 3) != (slot, total):
                raise ReloadRequired("RAM slot or length changed during read")
            # The web reader trims the final chunk to totalLen. Accept
            # either its meaningful size or a full padded final chunk.
            if p[7] not in (count, RAM_CHUNK_SIZE):
                raise ProtocolError("RAM chunk length mismatch")
            data.extend(p[8:8 + count])
        if recheck and self.ram_info(ram_id) != fingerprint:
            raise ReloadRequired("RAM fingerprint changed during read")
        if zlib.crc32(data) != crc:
            raise ProtocolError(f"RAM {ram_id} CRC32 mismatch")
        return bytes(data)

    def motor_map(self):
        """Native restore read (RVA 222dc0): A1, then 20-byte RAM 6 chunks.

        This deliberately differs from the general snapshot reader: no CRC
        queries, retries, cached map or final A1, and a 1500 ms reply timeout.
        """
        slot = self.ask(0xa1, 11, timeout=1.5)[0]
        if slot > 3:
            raise ProtocolError(f"invalid active slot {slot}")
        data = bytearray()

        def payload_size(p):
            if len(p) < 8 or not 1 <= p[7] <= 20:
                raise ProtocolError("invalid motor map chunk size")
            return 8 + p[7]

        index = 0
        while len(data) < 64:
            p = self.ask(0xa3, payload_size, bytes((0, 6, index, 20)),
                         v21=True, timeout=1.5)
            if p[:7] != bytes((0, 0, 6, slot, 64, 0, index)):
                raise ProtocolError("motor map ACK status, slot, length or chunk mismatch")
            data.extend(p[8:])
            index += 1
        if len(data) != 64:
            raise ProtocolError("motor map length mismatch")
        return slot, bytes(data)

    def grip_stream(self, enabled, *, linear_grips=True, triggers=False, grips=True):
        """Set up or stop the GPA6 real-time motor stream."""
        commands = [(2, 3, b"\x00\x40") if enabled and triggers else (2, 0, b"")]
        if linear_grips:
            commands.append((0x12, 2, b"\x40\x00") if enabled and grips else (0x12, 0, b""))
        errors = []
        for target, mode, params in commands:
            try:
                self.mode(target, mode, params, wait_for_ack=False)
            except OSError as exc:
                errors.append(exc)
        if errors:
            raise OSError("motor mode write failed: " + "; ".join(map(str, errors))) from errors[0]

    def restore_motors(self, *, linear_grips=True):
        """Replay fresh RAM for both triggers and any linear grips."""
        _, mapping = self.motor_map()
        for target, mode, params in motor_restore(mapping):
            if target < 0x10 or linear_grips:
                self.mode(target, mode, params, wait_for_ack=False)

    def check_destination(self, when="before dispatch", *, staging=False):
        """Configuration editors can pin an open handle to a specific build and slot.

        Return any fresh configuration state for the caller’s CRC check.
        The raw protocol supplies framing only.
        """

    def check_abort(self):
        """Editors may check the peer without requiring unchanged active RAM."""
        self.check_destination()

    def check_dispatch(self, *, staging=False):
        """A claimed editor may still cancel before the first mutation.

        A4 staging is abortable. A4 abort and rollback must never depend
        on the original caller still being active.
        """

    def check_begin(self, ram_id, expected):
        if self.ram_info(ram_id) != expected:
            raise ReloadRequired("configuration changed before write")
        self.check_destination()

    def check_commit(self, ram_id, expected, previous_mapping, *, reviewed):
        """Check the active slot and mapping unless the caller verified staged RAM."""
        state = self.check_destination("before commit")
        if not reviewed:
            state = state or self.config_state()
            if state[0] != expected[0]:
                raise ReloadRequired("active profile changed before commit")
            check_mapping_crc(state, previous_mapping, "before commit")

    def check_direct_write(self):
        self.check_destination()

    def verify_written(self, ram_id, data, expected):
        if self.read_ram(ram_id, expected=expected) != data:
            raise ProtocolError("configuration write read-back mismatch")

    def set_global(self, field, data):
        if not 0 <= field <= 255 or not 1 <= len(data) <= 26:
            raise ValueError("invalid global field or data length")
        self.check_direct_write()
        self.check_dispatch()
        ack = self.ask(0xa0, 2, bytes([field]) + bytes(data))
        if ack != bytes([0, field]):
            raise ProtocolError(f"global field {field} refused or mismatched: {ack.hex()}")

    def select_slot(self, slot, *, previous=None):
        """Select once and return the A2 state tuple after confirming the slot.

        A2 may acknowledge before the change. On Vader the echoed index is
        the destination but the checksums still describe the outgoing state.
        """
        ack, _ = self._select_and_confirm(slot, previous)
        return ack

    def _select_and_confirm(self, slot, previous, *, first_ram=None):
        """Confirm A2 with the first requested A3 block, or with A1 for a standalone switch."""
        if type(slot) is not int or not 0 <= slot <= 3:
            raise ValueError("profile slot must be 0..3")
        with self.ctrl.claim():
            self.check_destination()
            self.check_dispatch()
            ack = self.ask(0xa2, 11, bytes([slot]))
            if ack[0] != slot:
                raise ProtocolError("profile selection acknowledgment mismatch")
            # Wait through the old slot or a missed reply, but fail immediately
            # on a different physical selection. Never replay A2.
            for attempt in range(3):
                if first_ram is None or attempt:
                    time.sleep(0.100)
                if first_ram is not None:
                    # A3 already retries unanswered reads in _ask_ram.
                    fingerprint = self.ram_info(first_ram)
                    actual = fingerprint[0]
                else:
                    fingerprint = None
                    try:
                        actual = self.slot()
                    except ReplyTimeout:
                        if attempt == 2:
                            raise
                        continue
                if actual == slot:
                    return struct.unpack("<B5H", ack), fingerprint
                if actual != previous:
                    break
            raise ProtocolError("profile selection read-back mismatch")

    def save_slot(self, slot, *, expected_mapping=None):
        if type(slot) is not int or not 0 <= slot <= 3:
            raise ValueError("profile slot must be 0..3")

        def verify(when):
            state = self.check_destination(when) or self.config_state()
            if state[0] != slot:
                raise ProtocolError(f"active profile changed {when}")
            check_mapping_crc(state, expected_mapping, when)

        with self.ctrl.claim():
            verify("before save")
            self.check_dispatch()
            if self.ask(0xa7, 1, bytes([1, slot])) != b"\0":
                raise ProtocolError("profile save was refused")
            verify("during save")

    def write_ram(self, ram_id, data, *, expected, before_commit=None, previous_mapping=None):
        """Stage and verify a complete lighting/mapping block, without A7.

        The caller supplies the fingerprint it edited. A4 chunks use byte
        offsets, unlike A3's chunk indices. Only recovered configuration
        domains are writable. Firmware and motor RAM are never accepted here.
        A caller providing before_commit performs its own staged check.
        Otherwise check_commit verifies the slot and the old mapping.
        A4 edits can persist across power cycles even without explicit A7 save.
        """
        data = bytes(data)
        if ram_id not in (4, 5) or not 1 <= len(data) <= MAX_RAM_SIZE:
            raise ValueError("only bounded lighting and mapping RAM writes are supported")
        with self.ctrl.claim():
            slot, _, _ = expected
            crc = zlib.crc32(data)

            def exchange(payload):
                # Repeating an offset-addressed chunk is idempotent on the
                # tested firmware. Do not replay commit after a lost ACK.
                for attempt in range(3 if payload[0] == 1 else 1):
                    if payload[0] == 1:
                        self.check_destination(staging=True)
                        self.check_dispatch(staging=True)
                    try:
                        ack = self.ask(0xa4, 10, payload, v21=True)
                        break
                    except ReplyTimeout:
                        if payload[0] != 1 or attempt == 2:
                            raise
                if ack[:3] != bytes([payload[0], 0, ram_id]):
                    raise ProtocolError(f"A4 status or RAM mismatch: {ack.hex()}")
                if ack[3] != slot:
                    raise ReloadRequired(f"A4 slot mismatch: {ack.hex()}")
                return struct.unpack_from("<HI", ack, 4)

            # A preflight refusal cannot own a staging buffer to abort.
            self.check_begin(ram_id, expected)
            self.check_dispatch(staging=True)
            try:
                if exchange(bytes([0, ram_id]) + struct.pack("<HI", len(data), crc)) != (len(data), crc):
                    raise ProtocolError("A4 begin length/CRC mismatch")
                for offset in range(0, len(data), RAM_CHUNK_SIZE):
                    chunk = data[offset:offset + RAM_CHUNK_SIZE]
                    length, _ = exchange(bytes([1]) + struct.pack("<HB", offset, len(chunk)) + chunk)
                    if length != offset + len(chunk):
                        raise ProtocolError("A4 chunk offset mismatch")
                if before_commit is not None:
                    before_commit()
                self.check_commit(ram_id, expected, previous_mapping, reviewed=before_commit is not None)
                self.check_dispatch()
            except BaseException as exc:
                # Begin passed both guards. A lost ACK can still leave staging active.
                try:
                    self.check_abort()
                    ack = self.ask(0xa4, 10, b"\x03", v21=True)
                    if ack[:2] != b"\x03\x00":
                        raise ProtocolError("A4 abort refused")
                except Exception as cleanup:
                    raise ReloadRequired(f"{exc}; transfer abort failed: {cleanup}") from exc
                raise

            # Commit consumes the upload. A missing reply or failed readback
            # cannot be fixed by sending an abort after the commit.
            if exchange(bytes([2]) + struct.pack("<HI", len(data), crc)) != (len(data), crc):
                raise ProtocolError("A4 commit length/CRC mismatch")
            self.verify_written(ram_id, data, (slot, len(data), crc))

    def mode(self, target, mode, params=b"", *, wait_for_ack=True, timeout=0.5):
        """Set a runtime motor mode; the native lifecycle uses no ACKs.

        A successful unacknowledged write only establishes transport completion.
        Explicit motor configuration retains the acknowledged default.
        """
        payload = bytes((1, target, mode)) + params
        if not wait_for_ack:
            self.write(0x53, payload)
            return
        status = self.ask(0x53, 1, payload, timeout=timeout)[0]
        if status != 0:
            raise ProtocolError(f"motor configuration refused: status {status}")

    def configure_trigger(self, target, mode, params=b""):
        """Persistent area-0 trigger settings, distinct from runtime replay.

        The GPA6 editor and journal guard identity, slot and read-back.
        RAM 6 is not an A4 write domain. Never use this for stream cleanup.
        """
        if (type(target) is not int or target not in (0, 1, 2)
                or type(mode) is not int or mode not in (0, 1, 2)
                or len(params) != (0, 10, 3)[mode]):
            raise ValueError("invalid persistent trigger configuration")
        self.check_direct_write()
        self.check_dispatch()
        status = self.ask(0x53, 1, bytes((0, target, mode)) + bytes(params))[0]
        if status:
            raise ProtocolError(f"persistent trigger configuration refused: status {status}")


def quantize(sample):
    if not math.isfinite(sample):
        raise ValueError("waveform samples must be finite")
    def f32(x):
        return struct.unpack("<f", struct.pack("<f", x))[0]
    x = f32(max(-1.0, min(1.0, sample)))
    return max(0, min(255, math.floor(f32(f32(x + 1.0) * 127.5) + 0.5)))


def waveform(trigger=(), left=(), right=(), *, enabled=(False, True, True), selector=0):
    """Eight 1 kHz sample triples, exactly matching the native streaming builder.

    The trigger column can address left (0), right (1) or both (2).
    The two grip columns are independent.
    """
    if selector not in range(4) or len(enabled) != 3:
        raise ValueError("invalid waveform selector/channel enables")
    payload = bytearray([0x80 | selector | sum(b for b, on in zip((4, 8, 16), enabled) if on)])
    columns = [list(c)[-8:] for c in (trigger, left, right)]
    for i in range(8):
        for column, on in zip(columns, enabled):
            payload.append(quantize(column[i]) if on and i < len(column) else 128)
    return frame(0x57, payload)
