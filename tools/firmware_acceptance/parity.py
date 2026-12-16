# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Drive the GPA6 mock and the matching image with identical configuration reports."""

from collections import Counter
from itertools import product
from pathlib import Path
import runpy
import struct
import zlib

from flydigi import gpa6
from flydigi.codecs.gpa6 import blocks, feedback, layout, profile
from flydigi.mock.apex6 import FakeVader5, build_pad

from .gpa6_profiles import ApexProfiles, _abort, _read, settings
from .vader import Firmware


class _Pair:
    """Compare entire replies before Protocol decodes them, including refused commands."""

    dialect = "gpa6"
    report_layout = gpa6.ReportLayout(0, 32)

    def __init__(self, chip):
        self.chip = chip
        self.apex = isinstance(chip, ApexProfiles)

    def boot(self):
        self.chip.boot()
        if self.apex:
            self.pad = build_pad(self.chip.path, 0, dict(code="k6", device_type=self.chip.sku, firmware="9.0.8.6"))
        else:
            self.pad = FakeVader5()
        self.pad.auto_advance = False
        self.initial = {ram: self.pad.ram(ram) for ram in (1, 4, 5, 6)}
        return gpa6.Protocol(self)

    def claim(self, timeout=None):
        return self.pad.claim()

    def send(self, report, wait=0, until=None):
        observed = self.chip.send(report, wait)
        simulated = self.pad.send(report, wait)
        assert observed == simulated, (type(self.pad).__name__, report.hex(), observed, simulated)
        return observed

    @property
    def store(self):
        # Compare effective records. An absent key reads back as the board's
        # initial value. RAM 1's prefix and the live half of RAM 6 are volatile.
        storage = self.chip.store
        index, system = (21, 31) if self.apex else (b"fdg_cfg_index", b"sys.gcfg")
        assert storage.get(index, b"\0") == bytes([self.pad._stored_slot])
        assert storage.get(system, self.initial[1][2:]) == self.pad._stored_globals
        for n, config in enumerate(self.pad.stored_configs):
            light, mapping, motor = ((12 + n, 3 + n, 22 + n) if self.apex else
                                     (f"dev_lit_{n}".encode(), f"dev_map_{n}".encode(), f"dev_aud_{n}".encode()))
            assert storage.get(light, self.initial[4]) == config[4]
            assert storage.get(mapping, self.initial[5]) == config[5]
            assert storage.get(motor, self.initial[6][:32]) == self.pad._stored_maps[n]
        return storage

    def drain(self):
        self.chip.call(self.chip.switch_task)
        self.chip.call(self.chip.save_task)
        self.pad.run_tasks()
        return self.store


def _transfer(p, ram, value, *, after_chunk=None):
    """Keep the original A4 receipt even when the image normalizes the bytes."""
    signature = struct.pack("<HI", len(value), zlib.crc32(value))

    def ask(payload):
        return p.ask(0xa4, 10, payload, v21=True)

    assert ask(bytes([0, ram]) + signature)[1] == 0
    for offset in range(0, len(value), 16):
        chunk = value[offset:offset + 16]
        assert ask(struct.pack("<BHB", 1, offset, len(chunk)) + chunk)[1] == 0
        if offset == 0 and after_chunk:
            after_chunk()
    return ask(b"\2" + signature)


def _staging(pair):
    for ram in (4, 5):
        p = pair.boot()
        original = _read(p)
        before = pair.store.copy()
        lighting = blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 27, "speed": 36}},
                                           "vibration": True})
        mapping = profile.timing(original[5], double_ms=341)
        for target, value in ((4, lighting), (5, mapping)):
            p.write_ram(target, value, expected=p.ram_info(target))
        p.set_global(32, b"\x2a")
        p.configure_trigger(0, 1, feedback.scene_params("machine-gun"))
        outgoing = _read(p)
        assert all(outgoing[n] != original[n] for n in outgoing)
        # A single idle pass leaves the delayed writes pending.
        assert pair.drain() == before

        def switch():
            assert p.ask(0xa2, 11, b"\1")[0] == 1
            assert pair.store == before and _read(p) == outgoing
            assert pair.drain() != before
            assert p.slot() == 1 and p.read_ram(ram) == original[ram]

        receipt = _transfer(p, ram, outgoing[ram], after_chunk=switch)
        assert receipt[:4] == bytes([2, 0, ram, 1])
        assert p.read_ram(ram) == outgoing[ram]
        p.set_global(32, b"\x1c")
        p.configure_trigger(1, 0)
        changed = _read(p)
        pending = pair.store.copy()
        # The request still names slot zero. The task saves slot one.
        assert p.ask(0xa7, 1, b"\1\0") == b"\0" and pair.store == pending
        assert pair.drain() != pending and _read(p) == changed
        p.ask(0xa2, 11, b"\0")
        pair.drain()
        assert _read(p) == {**outgoing, 1: b"\1\0" + changed[1][2:]}


def _motors(pair):
    p = pair.boot()
    # Raw dispatcher observations, independent of production feature gates.
    for body in ("00100133", "001200", "0012024000", "01020400205520", "0102030040",
                 "0112024000", "01120140", "010202004006"):
        pair.send(p.layout.wrap(gpa6.frame(0x53, bytes.fromhex(body))))
        p.read_ram(6)
    p.ask(0xa2, 11, b"\1")
    pair.drain()
    p.read_ram(6)
    for target in (2, 18):
        p.mode(target, 0)
        p.read_ram(6)


def _chunks(pair):
    p = pair.boot()
    initial = p.read_ram(5)
    signature = struct.pack("<HI", len(initial), zlib.crc32(initial))

    def ask(payload):
        return p.ask(0xa4, 10, payload, v21=True)

    def chunk(offset, data):
        return ask(struct.pack("<BHB", 1, offset, len(data)) + data)

    assert ask(b"\0\5" + signature)[1] == 0
    assert chunk(3, b"XYZ")[1] == 0
    assert chunk(0, b"test")[1] == 0
    assert chunk(0, b"test")[1] == 0
    # A rejected commit reports the length and CRC of the staged data.
    assert ask(b"\2" + signature) == struct.pack("<4BHI", 2, 4, 5, 0, 6, zlib.crc32(b"testYZ"))
    assert ask(b"\2" + signature) == b"\0\0\2" + bytes(7)
    assert ask(b"\0\5" + signature)[1] == 0
    assert chunk(0, initial[:16])[1] == 0
    assert chunk(len(initial), b"X")[1] == 2
    assert ask(b"\2" + signature) == b"\0\0\2" + bytes(7)
    corrupt = initial[:-1] + bytes([initial[-1] ^ 1])
    assert _transfer(p, 5, corrupt)[1] == 4 and p.read_ram(5) == initial


def _vader_gyro(pair):
    """Vary the fields carried from old gyro to the new tilt record."""
    p = pair.boot()
    parsed = layout.parse(p.read_ram(5))
    start = next(record.start + 2 for record in parsed.extensions if record.kind == 5)
    data = bytearray(parsed.data)
    previous = p.read_ram(5)
    slots = ((), (0,), (1,), (2,), (0, 1), (1, 3), (0, 1, 2))
    results = Counter()
    for x, y, inversion, keys in product(range(4), range(4), range(4), slots):
        data[start + 11:start + 13] = bytes([inversion, 1])
        data[start + 13:start + 21] = b"".join(bytes([n % 2, n + 7]) if n in keys else b"\0\xff" for n in range(4))
        data[start + 21:start + 23] = bytes([x, y])
        receipt = _transfer(p, 5, blocks.wrap_blob(data))
        current = p.read_ram(5)
        if not x or not y or len(keys) > 2:
            assert receipt[1] == 4 and current == previous
            results["refused"] += 1
        else:
            assert receipt[1] == 0 and current[8] == 10
            results["normalized"] += 1
        previous = current
    assert results == {"normalized": 216, "refused": 232}
    print("Vader legacy gyro conversions matched", dict(results))


def _mappings(pair, cases):
    results = Counter()
    for index, (suite, raw) in enumerate(cases):
        p = pair.boot()
        initial = p.read_ram(5)
        wanted = blocks.wrap_blob(raw)
        receipt = _transfer(p, 5, wanted)
        after = p.read_ram(5)
        if receipt[1] == 4:
            assert suite == "activators" and after == initial
            results["refused"] += 1
            continue
        assert receipt[1] == 0, (index, suite, receipt)
        if after != wanted:
            assert suite == "gyro"
            results["normalized"] += 1
        else:
            results["exact"] += 1
        p.save_slot(0)
        pair.drain()
        for slot in (1, 0):
            p.ask(0xa2, 11, bytes([slot]))
            pair.drain()
            assert p.slot() == slot
        assert p.read_ram(5) == after, (index, suite)
    assert results == ({"exact": 483} if pair.apex else {"exact": 473, "normalized": 8, "refused": 2})
    print(type(pair.pad).__name__, "matched firmware receipts, RAM and deferred storage, original XMUL", dict(results))


def run(apex, vader):
    replay = runpy.run_path(str(Path(__file__).resolve().parents[1] / "replay-vader5"))
    cases = list(replay["mappings"]())
    for chip in (ApexProfiles(apex, sku=149), ApexProfiles(apex), Firmware(vader)):
        pair = _Pair(chip)
        settings(pair)
        _abort(pair)
        _chunks(pair)
        _staging(pair)
        _motors(pair)
        _mappings(pair, cases)
        if not pair.apex:
            _vader_gyro(pair)
