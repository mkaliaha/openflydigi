# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Paired GPA6 command/task replay. All board services and storage are synthetic."""

import binascii
from collections import Counter
from contextlib import nullcontext
from itertools import product
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
import zlib

from unicorn import UC_HOOK_CODE
from unicorn import arm_const as arm

from flydigi import gpa6
from flydigi.application.gpa6_profiles import EditorWrite, FactoryReset, draft
from flydigi.application.restore import preview
from flydigi.application.settings import SettingChange, set_setting
from flydigi.codecs.gpa6 import blocks, feedback, profile
from flydigi.codecs.gpa6.motors import MotorConfig
from flydigi.drivers.apex_profiles import Apex6
from flydigi.drivers.gpa6_capture import Connection
from flydigi.drivers.gpa6_write import check_ram
from flydigi.drivers.settings import ProfileSettings
from flydigi.drivers.vader5 import Gpa6Vader5
from flydigi.mock.apex6 import build_pad
from flydigi.storage.catalog import Catalog, reviewed_loader

from .apex import ApexLoader
from .machine import FLASH, RX, SRAM, TX
from .vader import Firmware


class ApexProfiles(ApexLoader):
    """Call the shared 9.0.8.6 handlers with seeded RAM and an in-memory store."""

    report_layout = gpa6.ReportLayout(0, 32)
    path = "mock:apex-9086"
    dialect = "gpa6"
    switch_task = 0x1c7c8
    save_task = 0x1d600
    handlers = {0xa0: 0x1990c, 0xa1: 0x184b8, 0xa2: 0x184c4, 0xa3: 0x18ab0,
                0xa4: 0x18584, 0xa7: 0x182f0, 0xaf: 0x18290, 0x53: 0x18fb8}

    def __init__(self, path, *, sku=150):
        super().__init__(path)
        self.sku = sku
        self.store = {}
        self.writes = []
        for pc in (0x8950, 0x70dc, 0x15604, 0x1e00c, 0x1e030, 0x1e17c, 0x1e098):
            self.cpu.hook_add(UC_HOOK_CODE, self._service, begin=FLASH + pc, end=FLASH + pc)

    def _service(self, cpu, pc, size, user):
        key, buf, length = (cpu.reg_read(arm.UC_ARM_REG_R0 + i) for i in range(3))
        pc -= FLASH
        result = {0x8950: 1, 0x70dc: 100}.get(pc, 0)
        if pc in (0x1e00c, 0x1e098):
            data = self.store.get(key, b"")
            if pc == 0x1e00c:
                data = data[:length]
                result = len(data)
            else:
                result = 0 if data else 1
            if data:
                cpu.mem_write(buf, data)
        elif pc in (0x1e030, 0x1e17c):
            self.store[key] = bytes(cpu.mem_read(buf, length))
            self.writes.append(key)
        cpu.reg_write(arm.UC_ARM_REG_R0, result)
        cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))

    def boot(self):
        seed = self.board = build_pad(self.path, 0, dict(code="k6", device_type=self.sku, firmware="9.0.8.6"))
        self.reset()
        self.store.clear()
        self.writes.clear()
        self.cpu.mem_write(SRAM + 0x24, b"\1\0\0")
        self.cpu.mem_write(SRAM + 0x5b43, bytes([bool(seed.features & 0x80)]))
        self.cpu.mem_write(SRAM + 0xa960, seed.ram(1))
        self.cpu.mem_write(SRAM + 0x254, struct.pack("<HH", 0, len(seed.ram(5))))
        self.cpu.mem_write(SRAM + 0x264, seed.ram(5))
        self.cpu.mem_write(SRAM + 0xa904, seed.ram(6)[:32])
        self.cpu.mem_write(self.call(0x12b2c), seed.ram(6)[32:])
        self.cpu.mem_write(SRAM + 0xad0c, struct.pack("<H", len(seed.ram(4))))
        self.cpu.mem_write(SRAM + 0xad10, seed.ram(4))
        for slot in range(4):
            self.store[3 + slot] = seed.configs[slot][5]
            self.store[12 + slot] = seed.configs[slot][4]
            self.store[22 + slot] = bytes(seed.maps[slot][:32])
        return gpa6.Protocol(self)

    def claim(self, timeout=None):
        return nullcontext()

    def check_connected(self):
        """The emulated interface stays open for the entire replay."""

    def send(self, report, wait=0, until=None):
        assert len(report) == 33 and report[0] == 0
        command, payload = report[3], bytes(report[5:report[4] + 3])
        # This image runs individual configuration handlers. Supply only
        # board information, UUID and format discovery from the board fixture.
        # All configuration commands below execute on the emulated CPU.
        if command in (1, 4, 7):
            return self.board.send(report, wait=wait, until=until)
        self.cpu.mem_write(TX, payload.ljust(32, b"\0"))
        self.cpu.mem_write(RX, bytes(32))
        assert self.call(self.handlers[command], 0, TX, len(payload), RX) == 32
        return [bytes(self.cpu.mem_read(RX, 32))]


def switch_reports(chip):
    """Run the slot worker and collect the firmware's unsolicited reports at TX enqueue."""
    chip.call(chip.switch_task)
    return queued_status(chip)


def queued_status(chip):
    """Observe two passes of the report service, without asking the chip for A1."""
    service, enqueue = (0x1ebdc, 0x1d36c) if isinstance(chip, Firmware) else (0x18db4, 0x176d4)
    reports = []

    def sent(cpu, pc, size, user):
        reports.append(bytes(cpu.mem_read(cpu.reg_read(arm.UC_ARM_REG_R1), 32)))
        cpu.reg_write(arm.UC_ARM_REG_R0, 1)
        cpu.reg_write(arm.UC_ARM_REG_PC, cpu.reg_read(arm.UC_ARM_REG_LR))

    hook = chip.cpu.hook_add(UC_HOOK_CODE, sent, begin=FLASH + enqueue, end=FLASH + enqueue)
    try:
        chip.call(service)
        chip.call(service)
    finally:
        chip.cpu.hook_del(hook)
    return reports


def _read(protocol):
    return {ram: protocol.read_ram(ram) for ram in (1, 4, 5, 6)}


def _stage_and_verify(p, ram, data):
    """A3 reads during staging must leave the complete A4 transfer committable."""
    initial = _read(p)
    state = p.config_state()
    checked = False

    def before_commit():
        nonlocal checked
        assert _read(p) == initial
        check_ram(p, state[0], initial)
        assert p.config_state() == state
        checked = True

    p.write_ram(ram, data, expected=p.ram_info(ram), before_commit=before_commit)
    assert checked and _read(p) == {**initial, ram: data}


def settings(chip):
    """Compare every public A0 value and the vendor's LGHT and trigger vectors."""
    fixtures = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
    counts = Counter()
    for field, offset, values in blocks.GLOBAL_FIELDS.values():
        for value in values:
            p = chip.boot()
            expected = bytearray(p.read_ram(1))
            data = int(value).to_bytes(2 if field == 33 else 1, "little")
            expected[offset + 2:offset + 2 + len(data)] = data
            p.set_global(field, data)
            assert p.read_ram(1) == expected, (field, value)
            assert p.config_state()[5] == binascii.crc_hqx(b"XMUL" + expected[2:], 0xffff)
            counts["global"] += 1

    for case in json.loads((fixtures / "apex6-config.json").read_text())["lighting"]:
        _stage_and_verify(chip.boot(), 4, bytes.fromhex(case["wrapped_hex"]))
        counts["lighting"] += 1
    p = chip.boot()
    mapping = profile.timing(p.read_ram(5), double_ms=278)
    assert mapping != p.read_ram(5)
    _stage_and_verify(p, 5, mapping)

    scenes = json.loads((fixtures / "apex6-haptics.json").read_text())["scenes"]
    modes = [(0, b""), (2, bytes.fromhex("00 40 06"))]
    modes.extend((1, bytes.fromhex(case["params_hex"])) for case in scenes)
    for index, side in enumerate(("left", "right")):
        for mode, params in modes:
            p = chip.boot()
            expected = MotorConfig(p.read_ram(6))
            expected.set_trigger(side, mode, params)
            p.configure_trigger(index, mode, params)
            assert p.read_ram(6) == expected.blob
            counts["motor"] += 1
    assert counts == {"lighting": 12, "global": 275, "motor": 124}
    print(type(chip).__name__, "verified RAM edits", dict(counts), "and A3 checks during LGHT and XMUL staging")


class _Storage(dict):
    """Distinguish no writes from a callback that writes identical bytes."""

    def __init__(self, initial):
        super().__init__(initial)
        self.writes = []

    def __setitem__(self, key, value):
        self.writes.append(key)
        super().__setitem__(key, value)


def _restore_scopes(chip):
    """Drive the same file, recovery and readback path through both firmwares."""
    pad_type = Apex6 if isinstance(chip, ApexProfiles) else Gpa6Vader5
    for full, desktop in product((False, True), repeat=2):
        p = chip.boot()
        uid = p.uid()
        connection = Connection(chip, pad_type.driver, uid) if desktop else None
        pad = pad_type(chip, uid, connection=connection)
        original = pad.read().freeze()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            catalog = Catalog(pad.driver, root / "library")
            source, recovery = root / "original.json", root / "recovery.json"
            catalog.export(source, original, full=full)
            package = catalog.load_backup(source) if full else catalog.load_profile(source)
            lighting = blocks.encode_lighting({"base": {"mode": 5, "config": {"brightness": 30, "speed": 42}}})
            _stage_and_verify(p, 4, lighting)
            p.set_global(32, bytes([21]))
            outgoing = pad.read_backup(original).freeze() if desktop else pad.read().freeze()
            assert outgoing.lighting != original.lighting and outgoing.global_data != original.global_data
            review = preview(package, outgoing)
            assert review.plan.touched == ((1, 4) if full else (4,))
            result = pad.restore(review, load=reviewed_loader(package),
                                 publish_recovery=catalog.publisher("restore", path=recovery))
            expected = original.blocks()
            if not full:
                expected[1] = outgoing.block(1)
            assert result.blocks() == _read(p) == expected
            assert catalog.load_backup(recovery).contents.same_baseline(outgoing)
    print(type(chip).__name__, "portable restore preserved settings, full restore reverted them, both recovered outgoing RAM")


def _reviewed_setting(chip, *, save_task):
    """A second writer can change the very setting the user just reviewed."""
    p = chip.boot()
    apex = isinstance(chip, ApexProfiles)
    pad = (Apex6 if apex else Gpa6Vader5)(chip, p.uid())
    before = pad.read().freeze()
    expected = _read(p)
    assert before.blocks() == expected and expected[1][5] not in (21, 28)
    change = SettingChange(before.uid, "sleep_time", 21)
    sent = Event()
    copies = []
    commands = []
    send = chip.send

    def dispatch(report, **kwargs):
        if report[3] not in (1, 4, 7, 0xa1, 0xa3):
            commands.append(report[3])
        return send(report, **kwargs)

    def submit(review):
        options = dict(dispatched=sent, publish_recovery=copies.append)
        port = ProfileSettings(pad, baseline=review, **options)
        return set_setting(change, port)

    # External A0. A post-write comparison with 21 alone would miss 28.
    p.set_global(32, bytes([28]))
    expected[1] = expected[1][:5] + bytes([28]) + expected[1][6:]
    assert _read(p) == expected
    with patch.object(chip, "store", _Storage(chip.store)), patch.object(chip, "send", dispatch):
        try:
            submit(before)
        except gpa6.ReloadRequired:
            pass
        else:
            raise AssertionError("A stale setting overwrote an external A0")
        chip.call(save_task)
        assert not (sent.is_set() or copies or commands or chip.store.writes)
        assert _read(p) == expected

        fresh = pad.read().freeze()
        result = submit(fresh)
        assert result.confirmed and sent.is_set() and commands == [0xa0]
        recovery, = copies
        assert recovery.freeze().same_baseline(fresh)
        expected[1] = expected[1][:5] + bytes([21]) + expected[1][6:]
        assert result.global_data == result.profile.freeze().block(1) == expected[1]
        chip.call(save_task)
        assert _read(p) == expected and not chip.store.writes
    print(type(pad).__name__, "stale sleep edit refused. Only a fresh review sent A0, without Save.")


def _reviewed_edits(chip, *, switch_task, save_task, global_key):
    """Run production editor operations across a competing A0 on the same slot."""
    driver = Apex6 if isinstance(chip, ApexProfiles) else Gpa6Vader5
    lighting = blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 27, "speed": 36}},
                                       "vibration": False})
    upload = [(0xa4, 0)] + [(0xa4, 1) for _ in range(0, len(lighting), gpa6.RAM_CHUNK_SIZE)]
    for action in ("profile", "lighting", "switch", "staging", "desktop staging"):
        p = chip.boot()
        uid = p.uid()
        desktop = action == "desktop staging"
        connection = Connection(chip, driver.driver, uid) if desktop or action == "switch" else None
        pad = driver(chip, uid, connection=connection)
        before = pad.read().freeze()
        original = _read(p)
        assert before.slot == 0 and original[4] != lighting
        revised = bytearray(original[1])
        revised[6] ^= 1
        expected = {**original, 1: bytes(revised)}
        copies = []
        commands = []
        send = chip.send
        late = desktop or action == "staging"

        def intervene():
            p.set_global(20, revised[6:7])  # Quick Switch on another client.

        def dispatch(report, **kwargs):
            nonlocal late
            command = report[3]
            if command not in (1, 4, 7, 0xa1, 0xa3):
                commands.append((command, report[5]))
            reply = send(report, **kwargs)
            if command == 0xa2:
                reply.extend(switch_reports(chip))
                if isinstance(chip, Firmware):
                    assert chip.activate() == [0]
            if late and command == 0xa4 and report[5] == 1:
                end = int.from_bytes(report[6:8], "little") + report[8]
                if end == len(lighting):
                    late = False
                    intervene()  # After the final chunk and before Commit.
            return reply

        def submit(review):
            if action == "switch":
                return pad.switch(1, expected_config=review, publish_recovery=copies.append)
            if action == "profile":
                edit = EditorWrite(review, review, lighting=False, save=True)
            else:
                edit = EditorWrite.for_lighting(review, lighting, save=True)
            return pad.write_editor(edit, publish_recovery=None if desktop else copies.append)

        with patch.object(chip, "store", _Storage(chip.store)), patch.object(chip, "send", dispatch):
            if not late:
                intervene()
                assert _read(p) == expected
            try:
                submit(before)
            except gpa6.ReloadRequired:
                pass
            else:
                raise AssertionError(f"{driver.__name__} accepted stale RAM 1 during {action}")
            assert not late
            if desktop or action == "staging":
                if desktop:
                    assert not copies
                else:
                    assert len(copies) == 1 and copies[0].freeze().same_baseline(before)
                assert commands == upload + [(0xa0, 20), (0xa4, 3)]
            else:
                assert not copies and commands == [(0xa0, 20)]
            chip.call(save_task)
            chip.call(switch_task)
            assert not chip.store.writes and _read(p) == expected

            # A fresh review must really reach the same firmware task.
            copies.clear()
            commands.clear()
            fresh = pad.read().freeze()
            assert fresh.blocks() == expected and not fresh.same_baseline(before)
            result = submit(fresh).freeze()
            if desktop:
                assert not copies
            else:
                assert len(copies) == 1 and copies[0].freeze().same_baseline(fresh)
            if action == "switch":
                assert commands == [(0xa2, 1)] and result.slot == 1
            else:
                changes = [] if action == "profile" else upload + [(0xa4, 2)]
                assert commands == changes + [(0xa7, 1)] and not chip.store.writes
                assert result.block(4) == (original[4] if action == "profile" else lighting)
                chip.call(save_task)
            assert global_key in chip.store.writes and chip.store[global_key] == expected[1][2:]
            assert result.blocks() == _read(p)
    print(driver.__name__, "stale A0 blocked Save, lighting Save and a backed-up switch. Late A0 aborted A4.",
          "Only fresh reviews reached storage.")


def _desktop_switch(chip):
    """Wait for firmware A1, then compare every returned byte with firmware RAM."""
    protocol = chip.boot()
    pad_type = Apex6 if isinstance(chip, ApexProfiles) else Gpa6Vader5
    uid = protocol.uid()
    pad = pad_type(chip, uid, connection=Connection(chip, pad_type.driver, uid))
    before = pad.read().freeze()
    send = chip.send
    for changed in (False, True):
        destination = 1 - before.slot
        if changed:
            protocol.set_global(20, bytes([before.block(1)[6] ^ 1]))
        history = []

        def dispatch(report, **kwargs):
            history.append((report[3], report[5], report[6]))
            reply = send(report, **kwargs)
            if report[3] == 0xa2:
                assert not kwargs["until"](reply)
                queued = switch_reports(chip)
                assert len(queued) == 1 and queued[0][2] == 0xa1
                reply.extend(queued)
                assert kwargs["until"](reply)
                if isinstance(chip, Firmware):
                    assert chip.activate() == [0]
            return reply

        with patch.object(chip, "send", dispatch):
            result = pad.switch(destination, expected_config=before).freeze()
        assert history[0][:2] == (0xa2, destination)
        assert all(cmd == 0xa3 for cmd, _, _ in history[1:])
        assert [ram for _, op, ram in history[1:] if op == 1] == ([1] if changed else []) + [4, 5, 6]
        assert result.slot == destination and result.blocks() == _read(protocol)
        assert (result.block(1)[6] != before.block(1)[6]) == changed
        before = result
    print(pad_type.__name__, "A2 queued A1. Only a changed global checksum required a settings read.")


def _desktop_saves(chip, save_task):
    """Compare the desktop's checksum-verified review with full firmware reads."""
    protocol = chip.boot()
    pad_type = Apex6 if isinstance(chip, ApexProfiles) else Gpa6Vader5
    uid = protocol.uid()
    pad = pad_type(chip, uid, connection=Connection(chip, pad_type.driver, uid))
    before = pad.read().freeze()
    for force, brightness, timing in ((False, 27, 341), (True, 39, 345)):
        base = {"mode": 4, "config": {"brightness": brightness, "speed": 36}}
        lighting = blocks.encode_lighting({"base": base, "vibration": False})
        before = pad.write_editor(EditorWrite.for_lighting(before, lighting, save=force)).freeze()
        assert before.block(4) == lighting and before.blocks() == _read(protocol)
        candidate = draft(pad.driver, before)
        candidate.upgrade_mapping()
        candidate.mapping.blob[:] = profile.timing(candidate.mapping.blob, double_ms=timing)
        before = pad.write_editor(EditorWrite.for_profile(before, candidate.freeze(), save=force)).freeze()
        assert before.block(5) == candidate.mapping.blob and before.blocks() == _read(protocol)
        if force:
            chip.call(save_task)
    return before.blocks()


def _compare_orders(chip, *, switch_task, save_task, mapping_key, lighting_key):
    """The application stages lighting first. Check both orders through storage and reload."""
    fixtures = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
    lights = [bytes.fromhex(case["wrapped_hex"]) for case in
              json.loads((fixtures / "apex6-config.json").read_text())["lighting"]]
    for double_ms in (278, 345, 367):
        for light in lights:
            results = []
            for order in ((5, 4), (4, 5)):
                p = chip.boot()
                initial = _read(p)
                if light == initial[4]:
                    _stage_and_verify(p, 4, next(other for other in lights if other != light))
                    initial = _read(p)
                wanted = {**initial, 4: light, 5: profile.timing(initial[5], double_ms=double_ms)}
                assert p.slot() == 0 and all(wanted[ram] != initial[ram] for ram in order)
                for ram in order:
                    _stage_and_verify(p, ram, wanted[ram])
                assert _read(p) == wanted
                p.save_slot(0)
                chip.call(save_task)
                assert chip.store[mapping_key(0)] == wanted[5]
                assert chip.store[lighting_key(0)] == wanted[4]
                for slot in (1, 0):
                    p.ask(0xa2, 11, bytes([slot]))
                    chip.call(switch_task)
                    assert p.slot() == slot
                assert _read(p) == wanted
                results.append((p.config_state(), dict(chip.store)))
            assert results[0] == results[1], (double_ms, light)


def _exercise(chip, *, index_key, global_key, mapping_key, lighting_key, motor_key):
    """Distinguish the wire response, active RAM and later storage callbacks."""
    switch_task, save_task = chip.switch_task, chip.save_task

    def check_stored(slot, ram):
        assert chip.store[lighting_key(slot)] == ram[4]
        assert chip.store[mapping_key(slot)] == ram[5]
        assert chip.store[motor_key(slot)] == ram[6][:32]  # The other half contains live overrides.

    _compare_orders(chip, switch_task=switch_task, save_task=save_task,
                    mapping_key=mapping_key, lighting_key=lighting_key)
    p = chip.boot()
    initial = _read(p)
    # Distinct destination records expose a wrong-slot or factory reset.
    destination = profile.timing(initial[5], double_ms=278)
    palette = blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 39, "speed": 41}},
                                      "vibration": False})
    chip.store[mapping_key(1)] = destination
    chip.store[lighting_key(1)] = palette
    state = p.config_state()
    assert state[0] == 0
    before = chip.store.copy()
    # The A0 field number and the offset in RAM 1 are independent.
    fields = ((32, 5, 42), (20, 6, 1), (25, 41, 1), (23, 42, 1),
              (33, 43, 500), (34, 45, 11), (37, 49, 1), (38, 54, 1))
    current = bytearray(initial[1])
    for field, offset, value in fields:
        if field in (20, 25, 23, 37, 38):
            value = int(not current[offset])
        data = value.to_bytes(2 if field == 33 else 1, "little")
        assert current[offset:offset + len(data)] != data
        p.set_global(field, data)
        current[offset:offset + len(data)] = data
        assert p.read_ram(1) == current, field
    assert _read(p) == {**initial, 1: current}
    assert p.config_state()[:5] == state[:5] and p.config_state()[5] != state[5]

    base = {"mode": 4, "config": {"brightness": 27, "speed": 36}}
    for sync in (False, True):
        lighting = blocks.encode_lighting({"base": base, "vibration": sync})
        assert lighting != p.read_ram(4)
        p.write_ram(4, lighting, expected=p.ram_info(4))
        assert p.read_ram(4) == lighting
    mapping = profile.timing(initial[5], double_ms=345)
    assert lighting != initial[4] and mapping != initial[5]
    p.write_ram(5, mapping, expected=p.ram_info(5))
    params = feedback.scene_params("machine-gun")
    p.configure_trigger(0, 1, params)
    motors = initial[6][:1] + b"\x01" + params + initial[6][12:]
    assert motors != initial[6]
    applied = _read(p)
    assert applied == {1: current, 4: lighting, 5: mapping, 6: motors}
    outgoing = p.config_state()
    assert outgoing[1] != state[1] and chip.store == before

    ack = struct.unpack("<B5H", p.ask(0xa2, 11, b"\x01"))
    assert ack == (1, *outgoing[1:])
    assert p.config_state() == outgoing and _read(p) == applied and chip.store == before
    chip.call(switch_task)
    assert p.slot() == 1
    selected = _read(p)
    assert selected[1] == b"\x01\x01" + current[2:]
    assert selected[4] == palette and selected[5] == destination
    assert chip.store[global_key] == current[2:]  # The two-byte runtime prefix is not stored.
    check_stored(0, applied)

    # A stale slot in A7 does not protect the user. Give the destination
    # a distinct edit so we can tell exactly which slot the task saved.
    other = profile.timing(selected[5], double_ms=367)
    p.write_ram(5, other, expected=p.ram_info(5))
    other_light = blocks.encode_lighting({"base": base, "vibration": False})
    assert other_light not in (palette, lighting)
    p.write_ram(4, other_light, expected=p.ram_info(4))
    p.set_global(32, b"\x1c")
    p.configure_trigger(1, 1, params)
    changed = _read(p)
    assert changed[1] == selected[1][:5] + b"\x1c" + selected[1][6:]
    assert changed[4] == other_light and changed[5] == other
    assert changed[6] == selected[6][:12] + b"\x01" + params + selected[6][23:]
    assert changed[6] != selected[6]
    before = chip.store.copy()
    assert p.ask(0xa7, 1, b"\x01\x00") == b"\0" and chip.store == before
    chip.call(save_task)
    assert chip.store[index_key] == b"\x01"
    assert chip.store[global_key] == changed[1][2:]
    check_stored(0, applied)
    check_stored(1, changed)
    # RAM 1 belongs to the controller. Slot-local bytes must come back
    # exactly, with the most recent global settings and original slot.
    p.ask(0xa2, 11, b"\x00")
    chip.call(switch_task)
    assert p.slot() == 0
    restored = {**applied, 1: b"\x01\x00" + changed[1][2:]}
    assert _read(p) == restored
    print(type(chip).__name__, "deferred A2, stale-slot A7, shared globals and slot-local storage passed")
    _reviewed_setting(chip, save_task=save_task)
    _reviewed_edits(chip, switch_task=switch_task, save_task=save_task, global_key=global_key)
    _desktop_switch(chip)
    saved = _desktop_saves(chip, save_task)
    assert chip.store[lighting_key(0)] == saved[4] and chip.store[mapping_key(0)] == saved[5]


def _abort(chip):
    """Begin and data packets can still be cancelled on both tested builds."""
    p = chip.boot()
    original = _read(p)
    stored = chip.store.copy()
    lighting = blocks.encode_lighting({"base": {"mode": 4, "config": {"brightness": 27, "speed": 36}},
                                       "vibration": False})
    for ram, value in ((4, lighting), (5, profile.timing(original[5], double_ms=345))):
        signature = struct.pack("<HI", len(value), zlib.crc32(value))
        for end in (0, 16, len(value)):
            def request(payload):
                return p.ask(0xa4, 10, payload, v21=True)

            assert request(bytes((0, ram)) + signature)[:4] == bytes((0, 0, ram, 0))
            for offset in range(0, end, 16):
                chunk = value[offset:offset + 16]
                reply = request(struct.pack("<BHB", 1, offset, len(chunk)) + chunk)
                assert reply[:4] == bytes((1, 0, ram, 0))
            assert _read(p) == original
            assert request(b"\x03")[:2] == b"\x03\0"
            # Even a commit matching the interrupted transfer cannot apply it.
            assert request(b"\x02" + signature)[:4] != bytes((2, 0, ram, 0))
            assert _read(p) == original and chip.store == stored
    print(type(chip).__name__, "A4 abort after Begin, first and last chunk kept both RAM blocks intact")


def _motor_records(chip, *, linear):
    # This measures command acceptance and RAM only. No peripherals are
    # connected. A successful response cannot qualify a physical effect.
    p = chip.boot()
    params = feedback.scene_params("machine-gun")
    p.configure_trigger(0, 1, params)
    assert p.read_ram(6)[1:12] == b"\x01" + params
    before = p.read_ram(6)
    try:
        assert p.ask(0x53, 1, bytes.fromhex("0112024000")) == b"\0"
    except gpa6.CommandRejected as exc:
        assert not linear and exc.command == 0x53 and p.read_ram(6) == before
    else:
        assert linear and p.read_ram(6) == before[:55] + bytes.fromhex("02400240") + before[59:]


def _factory_reset_ack(chip):
    """Run the actual AF handler. Stop before advancing the queued reset."""
    protocol = chip.boot()
    pad = (Apex6 if isinstance(chip, ApexProfiles) else Gpa6Vader5)(chip, protocol.uid())
    protocol.set_global(32, bytes([31]))
    before = pad.read(verify_global=True).freeze()
    review = FactoryReset.review(pad.driver, before)
    copies, sent = [], Event()
    with patch.object(chip, "store", _Storage(chip.store)), patch.object(chip, "send", wraps=chip.send) as send:
        pad.factory_reset(review, publish_recovery=copies.append, check_cancelled=lambda: None, dispatched=sent)
        writes = [call.args[0] for call in send.call_args_list if call.args[0][3] not in (1, 4, 7, 0xa1, 0xa3)]
        assert sent.is_set() and writes == [bytes.fromhex("00 5a a5 af 03 ff") + bytes(26) + b"\xb1"]
        copy, = copies
        assert copy.freeze().same_baseline(before)
        assert not chip.store.writes and pad.read().freeze().same_baseline(before)
    print(type(chip).__name__, "AF FF acknowledged once, storage and unsaved RAM still unchanged")


def run(apex, vader):
    base, pro = ApexProfiles(apex, sku=149), ApexProfiles(apex)
    for chip in (base, pro):
        _exercise(chip, index_key=21, global_key=31, mapping_key=lambda n: 3 + n,
                  lighting_key=lambda n: 12 + n, motor_key=lambda n: 22 + n)
    _exercise(Firmware(vader), index_key=b"fdg_cfg_index", global_key=b"sys.gcfg", mapping_key=lambda n: f"dev_map_{n}".encode(),
              lighting_key=lambda n: f"dev_lit_{n}".encode(), motor_key=lambda n: f"dev_aud_{n}".encode())
    for chip in (base, pro, Firmware(vader)):
        _restore_scopes(chip)
        _abort(chip)
        settings(chip)
        _factory_reset_ack(chip)
    _motor_records(base, linear=False)
    _motor_records(pro, linear=True)
    _motor_records(Firmware(vader), linear=False)
    print("All three stored the scene record. Only Pro accepted the linear grip streaming command.")
