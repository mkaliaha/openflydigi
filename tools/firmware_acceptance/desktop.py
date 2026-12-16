# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run desktop worker jobs on the two GPA6 images without starting Qt."""

import os
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from unicorn import UC_HOOK_CODE

from flydigi import gpa6
from flydigi.application.gpa6_profiles import EditorWrite, draft
from flydigi.application.restore import preview
from flydigi.application.settings import SettingChange
from flydigi.codecs.gpa6 import blocks, feedback, migration, profile
from flydigi.domain.devices import Driver
from flydigi.drivers.gpa6_capture import Connection
from flydigi.drivers.journal import RollbackTimeout, WriteTimeout
from flydigi.runtime.controller import Binding
from flydigi.runtime.gpa6_jobs import Backup, Gpa6Request, Profile, Read, Restore, Setting, Switch
from flydigi.runtime.gpa6_sessions import EditorFailure, Gpa6Job, Recovery
from flydigi.runtime.settings import SettingsRequest, SettingsTarget
from flydigi.storage.catalog import Catalog, Publisher

from .apex import ApexLoader
from .gpa6_profiles import ApexProfiles, _read, switch_reports
from .machine import FLASH, INPUT
from .vader import Firmware


class Desktop:
    """Keep the original binding through every job, including file operations."""

    def __init__(self, chip, loader):
        self.chip = chip
        self.loader = loader
        self.protocol = chip.boot()
        self.uid = self.protocol.uid()
        self.driver = Driver.VADER5 if isinstance(chip, Firmware) else Driver.APEX6
        connection = Connection(chip, self.driver, self.uid)
        self.binding = Binding(chip, self.driver, connection.target.observation.code, self.uid, connection)
        self.catalog = Catalog(self.driver)
        self.unverified = set()
        self.counts = {}

    def execute(self, operation):
        settings = None
        if isinstance(operation, Setting):
            change = operation.change
            settings = SettingsRequest(SettingsTarget(self.uid, self.driver), 1, change.name,
                                       change, operation.baseline)
        job = Gpa6Job(Gpa6Request(self.driver, self.uid, operation), path=self.chip.path, settings_request=settings)
        recovery = Recovery()
        history = []
        send = self.chip.send

        def dispatch(report, **kwargs):
            history.append((report[3], bytes(report[5:report[4] + 3])))
            reply = send(report, **kwargs)
            if report[3] == 0xa2:
                reply.extend(switch_reports(self.chip))
            return reply

        with patch.object(self.chip, "send", dispatch):
            result = job.execute(selector="uid:" + self.uid, unverified=self.unverified, recovery=recovery,
                                 profile_matches=lambda uid: uid == self.uid, cached=lambda uid: self.binding,
                                 check_cancelled=self.chip.check_connected)
        return result, history, job.dispatched.is_set(), recovery.path

    def submit(self, name, operation, *, limit=None):
        result, history, dispatched, recovery = self.execute(operation)
        if isinstance(result, EditorFailure):
            raise result.error
        if isinstance(result, Profile):
            assert not result.file_error, result.file_error
        snapshot = result.snapshot
        mapping = any(cmd == 0xa4 and body[:2] == b"\x00\x05" for cmd, body in history)
        activated = mapping or isinstance(operation, Switch)
        if isinstance(self.chip, Firmware):
            loads = self.chip.activate()
            assert loads == ([0] if activated else []), (name, loads)
        elif activated:
            # The Apex loader resets its CPU. Keep the active slot on the original one.
            assert self.loader.load(snapshot.block(5)) == 0, name
        # These independent reads always download all four blocks. Exclude
        # them from the desktop traffic and compare the actual firmware bytes.
        assert snapshot.blocks() == _read(self.protocol), name
        if isinstance(operation, Read):
            return snapshot
        assert not self.unverified and all(cmd != 4 for cmd, _ in history), name
        if limit is not None:
            assert len(history) <= limit, (name, len(history), limit)
        self.counts[name] = len(history)
        if isinstance(operation, Restore):
            plan = operation.review.plan
            assert snapshot.same_baseline(plan.wanted)
            assert bool(plan.steps) == dispatched == (recovery is not None)
            if recovery:
                assert self.catalog.load_backup(recovery).contents.same_baseline(plan.before)
            assert not any(cmd in (0xa2, 0xa7) or cmd == 0xa3 and not body[0] for cmd, body in history)
        else:
            assert recovery is None
        if isinstance(operation, (Backup, Switch)):
            reads = history
            if isinstance(operation, Switch):
                assert history[0] == (0xa2, bytes([operation.destination]))
                assert snapshot.slot == operation.destination
                reads = history[1:]
            assert all(cmd == 0xa3 for cmd, _ in reads)
            domains = [4, 5, 6] if isinstance(operation, Switch) else [1, 4, 5, 6]
            assert sorted(body[1] for _, body in reads if body[0]) == domains
        if isinstance(operation, EditorWrite):
            assert not any(cmd == 0xa3 and not body[0] for cmd, body in history)
            assert sum(cmd == 0xa7 for cmd, _ in history) == int(operation.save)
            if operation.save:
                self.chip.call(self.chip.save_task)
        return snapshot


def _without_reply(desktop, operation, command, subcommand=None):
    """Suppress one reply only after the actual command handler has returned."""
    send = desktop.chip.send
    missed = False

    def drop_once(report, **kwargs):
        nonlocal missed
        reply = send(report, **kwargs)
        if not missed and report[3] == command and (subcommand is None or report[5] == subcommand):
            assert reply
            missed = True
            return []
        return reply

    with patch.object(desktop.chip, "send", drop_once):
        result, history, dispatched, recovery = desktop.execute(operation)
    assert missed and dispatched and isinstance(result, EditorFailure)
    return result.error, history, recovery


def _lost_single(desktop):
    """A missing reply to a single edit must end the job without an inverse write."""
    before = desktop.submit("open", Read())
    for command in (0xa0, 0xa4):
        if command == 0xa0:
            operation = Setting(SettingChange(before.uid, "sleep_time", 31), before)
            subcommand = None
        else:
            operation = EditorWrite.for_lighting(before, _lighting(), save=False)
            subcommand = 2
        error, history, recovery = _without_reply(desktop, operation, command, subcommand)
        assert isinstance(error, WriteTimeout) and recovery is None, error
        assert desktop.unverified == {desktop.uid}
        assert history[-1][0] == command
        if subcommand is not None:
            assert history[-1][1][0] == subcommand
        assert history.count(history[-1]) == 1
        before = desktop.submit("open", Read())
        assert not desktop.unverified and before.block(1)[5] == 31
    assert before.block(4) == _lighting()


def _lost_commit(desktop, backup, before):
    """Drop the reply after firmware commits lighting, following a sleep change."""
    review = preview(backup, before)
    assert review.plan.touched == (1, 4)
    error, history, recovery = _without_reply(desktop, Restore(review), 0xa4, 2)
    assert isinstance(error, RollbackTimeout) and not desktop.unverified, error
    assert sum(cmd == 0xa0 for cmd, _ in history) == 2
    assert sum(cmd == 0xa4 and body[0] == 2 for cmd, body in history) == 2
    assert desktop.catalog.load_backup(recovery).contents.same_baseline(before)
    assert _read(desktop.protocol) == before.blocks()


def _shortcut_during_recovery(desktop, package, before):
    """Run the firmware's slot change task while the recovery file is being published."""
    publish = Publisher.__call__

    def switch(publisher, config):
        path = publish(publisher, config)
        desktop.protocol.ask(0xa2, 11, bytes([1]))
        return path

    with patch.object(Publisher, "__call__", switch):
        result, history, dispatched, recovery = desktop.execute(Restore(preview(package, before)))
    assert isinstance(result, EditorFailure) and isinstance(result.error, gpa6.ReloadRequired)
    assert desktop.catalog.load_backup(recovery).contents.same_baseline(before)
    assert not dispatched and desktop.protocol.slot() == 1
    assert not any(cmd in (0x53, 0xa0, 0xa4, 0xa7) for cmd, _ in history)


def _lighting():
    base = {"mode": 4, "config": {"brightness": 27, "speed": 36}}
    return blocks.encode_lighting({"base": base, "vibration": False})


def _mapping_change(desktop, current):
    edited = draft(desktop.driver, current)
    edited.upgrade_mapping()
    edited.mapping.blob[:] = profile.timing(edited.mapping.blob, double_ms=341)
    return EditorWrite.for_profile(current, edited.freeze(), save=False)


def _remap_during_upload(desktop):
    """Complete M1 + Turbo + A while the mapping upload is still staged."""
    chip = desktop.chip
    apex = isinstance(chip, ApexProfiles)
    if apex:
        # Stub the two board feedback calls for this final replay only.
        for pc in (0x1467c, 0x18da8):
            chip.cpu.hook_add(UC_HOOK_CODE, chip._service, begin=FLASH + pc, end=FLASH + pc)
        chip.call(0x11814)

    def hold(keys, duration):
        chip.cpu.mem_write(INPUT + (0x5c if apex else 0x4c), struct.pack("<IB13xB", keys, 1, 1))
        for t in range(0, duration, 10):
            chip.call(0x11828 if apex else 0x18da8, min(10, duration - t), INPUT)

    desktop.protocol.set_global(23, bytes([1]))
    before = desktop.submit("open", Read())
    operation = _mapping_change(desktop, before)
    m1, turbo, a = 1 << 18, 1 << 25, 1 << 4
    hold(0, 1)
    hold(m1, 100)
    hold(m1 | turbo, 100)
    hold(m1 | turbo | a, 1499)
    assert desktop.protocol.read_ram(5) == before.block(5)
    send = chip.send
    remapped = False

    def finish_shortcut(report, **kwargs):
        nonlocal remapped
        reply = send(report, **kwargs)
        if not remapped and report[3] == 0xa4 and report[5] == 1:
            hold(m1 | turbo | a, 1)
            chip.call(chip.switch_task)
            if isinstance(chip, Firmware):
                assert chip.activate() == [0]
            remapped = True
        return reply

    with patch.object(chip, "send", finish_shortcut):
        result, history, dispatched, recovery = desktop.execute(operation)
    assert remapped and not dispatched and recovery is None
    assert isinstance(result, EditorFailure) and isinstance(result.error, gpa6.ReloadRequired), result
    assert [body[0] for cmd, body in history if cmd == 0xa4 and body[0] != 1] == [0, 3]
    assert profile.MappingConfig(desktop.protocol.read_ram(5)).activators("m1")[0]["target"]["id"] == "a"


def _profiles(desktop, folder):
    submit = desktop.submit
    before = submit("open", Read())
    slot = before.slot
    change = SettingChange(before.uid, "sleep_time", 31)
    before = submit("sleep", Setting(change, before), limit=3)
    assert before.block(1)[5] == 31

    full = folder / "full.json"
    submit("backup", Backup(slot, filename=str(full), baseline=before), limit=4)
    backup = desktop.catalog.load_backup(full)
    assert backup.contents.same_baseline(before)
    submit("library", Backup(slot, name="Portable", baseline=before), limit=4)
    entry, = desktop.catalog.library.list()
    package = desktop.catalog.load_entry(entry["id"])
    assert package.contents.blocks() == {ram: before.block(ram) for ram in (4, 5, 6)}

    # An external edit must reach disk, while unchanged blocks stay cached.
    desktop.protocol.set_global(32, bytes([22]))
    stale, _, dispatched, recovery = desktop.execute(Restore(preview(backup, before)))
    assert isinstance(stale, EditorFailure) and isinstance(stale.error, gpa6.ReloadRequired), stale
    assert not dispatched and recovery is None
    path = folder / "changed.json"
    changed = submit("backup_changed", Backup(slot, filename=str(path), baseline=before), limit=10)
    assert changed.block(1)[5] == 22 and desktop.catalog.load_backup(path).contents.same_baseline(changed)
    restored = submit("restore_sleep", Restore(preview(backup, changed)), limit=15)
    assert restored.same_baseline(before)
    submit("restore_unchanged", Restore(preview(backup, restored)), limit=6)

    current = submit("sleep_again", Setting(SettingChange(before.uid, "sleep_time", 22), restored), limit=3)
    lighting = _lighting()
    lit = submit("lighting", EditorWrite.for_lighting(current, lighting, save=False), limit=9)
    assert lit.block(4) == lighting != current.block(4)
    _lost_commit(desktop, backup, lit)
    saved = submit("force", EditorWrite(lit, lit, lighting=False, save=True), limit=6)
    assert saved.block(5) == before.block(5)
    other = submit("switch", Switch(saved, 1))
    returned = submit("switch_back", Switch(other, slot))
    assert returned.same_baseline(saved)

    # The portable restore must replace the mapping and keep destination settings.
    current = submit("restore_lighting", Restore(preview(package, returned), entry["id"]))
    operation = _mapping_change(desktop, current)
    mapping = operation.candidate.block(5)
    mapped = submit("mapping", operation, limit=7 + (len(mapping) + 15) // 16)
    assert mapped.block(5) == mapping
    review = preview(package, mapped)
    assert review.plan.touched == (5,)
    size = len(review.plan.wanted.block(5))
    restored = submit("restore_mapping", Restore(review, entry["id"]), limit=16 + (size + 15) // 16)
    assert restored.block(1) == changed.block(1)

    candidate = draft(desktop.driver, restored)
    if desktop.driver is Driver.VADER5:
        candidate.motors.set_trigger("left", 2, feedback.BIND_PARAMS)
    else:
        # Entering scene mode can also disable a previous vibration binding.
        # Measure the direct replacement of one active scene with another.
        candidate.motors.set_trigger("left", 1, feedback.scene_params("sword"))
        restored = submit("enter_scene", EditorWrite.for_profile(restored, candidate.freeze(), save=False))
        candidate = draft(desktop.driver, restored)
        candidate.motors.set_trigger("left", 1, feedback.scene_params("submachine-gun"))
    trigger = submit("trigger", EditorWrite.for_profile(restored, candidate.freeze(), save=False), limit=6)
    assert trigger.block(6) == candidate.motors.blob != restored.block(6)
    _shortcut_during_recovery(desktop, package, trigger)


def _profiles_on_layout(chip, loader, *, upgrade=False):
    with TemporaryDirectory() as folder, patch.dict(os.environ, XDG_DATA_HOME=folder):
        desktop = Desktop(chip, loader)
        if upgrade:
            # Start the same jobs on an already saved 1.10 slot. The default
            # Apex fixture represents a firmware update that retained 1.9.
            p = desktop.protocol
            mapping = migration.upgrade_to_110(p.read_ram(5))
            p.write_ram(5, mapping, expected=p.ram_info(5))
            p.save_slot(0, expected_mapping=mapping)
            chip.call(chip.save_task)
            assert chip.store[3] == mapping
        if isinstance(chip, ApexProfiles):
            assert blocks.mapping_header(desktop.protocol.read_ram(5))["version"] == ("1.10" if upgrade else "1.9")
        _profiles(desktop, Path(folder))
        return desktop.counts


def run(apex, vader):
    counts = {}
    loader = ApexLoader(apex)
    for label, chip in (("Apex 6", ApexProfiles(apex, sku=149)), ("Apex 6 Pro", ApexProfiles(apex)),
                        ("Vader 5 Pro", Firmware(vader))):
        requests = _profiles_on_layout(chip, loader)
        if isinstance(chip, ApexProfiles):
            upgraded = _profiles_on_layout(chip, loader, upgrade=True)
            # Only slot zero was upgraded. Switching must now download
            # 46 bytes on the way out and 50 bytes on the way back.
            extra = {"switch": 3, "switch_back": 4, "restore_mapping": 1}
            assert upgraded == {k: v + extra.get(k, 0) for k, v in requests.items()}, upgraded
            requests.update({k + "_110": upgraded[k] for k in extra})
        with TemporaryDirectory() as folder, patch.dict(os.environ, XDG_DATA_HOME=folder):
            _lost_single(Desktop(chip, loader))
            _remap_during_upload(Desktop(chip, loader))
        counts[label] = requests
        print(label, "desktop jobs matched firmware RAM. Requests", requests)
    assert counts["Apex 6"] == counts["Apex 6 Pro"], counts
    return counts
