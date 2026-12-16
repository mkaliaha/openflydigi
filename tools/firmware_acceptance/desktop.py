# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run desktop worker jobs on the two GPA6 images without starting Qt."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flydigi import gpa6
from flydigi.application.gpa6_profiles import EditorWrite, draft
from flydigi.application.restore import preview
from flydigi.application.settings import SettingChange
from flydigi.codecs.gpa6 import blocks, feedback, profile
from flydigi.domain.devices import Driver
from flydigi.drivers.gpa6_capture import Connection
from flydigi.drivers.journal import RollbackTimeout
from flydigi.runtime.controller import Binding
from flydigi.runtime.gpa6_jobs import Backup, Gpa6Request, Profile, Read, Restore, Setting, Switch
from flydigi.runtime.gpa6_sessions import EditorFailure, Gpa6Job, Recovery
from flydigi.runtime.settings import SettingsRequest, SettingsTarget
from flydigi.storage.catalog import Catalog, Publisher

from .apex import ApexLoader
from .gpa6_profiles import ApexProfiles, _read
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
                self.chip.call(self.chip.switch_task)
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
            assert sorted(body[1] for _, body in reads if body[0]) == [1, 4, 5, 6]
        if isinstance(operation, EditorWrite):
            assert not any(cmd == 0xa3 and not body[0] for cmd, body in history)
            assert sum(cmd == 0xa7 for cmd, _ in history) == int(operation.save)
            if operation.save:
                self.chip.call(self.chip.save_task)
        return snapshot


def _lost_commit(desktop, backup, before):
    """Drop the reply after firmware commits lighting, following a sleep change."""
    review = preview(backup, before)
    assert review.plan.touched == (1, 4)
    send = desktop.chip.send
    missed = False

    def drop_once(report, **kwargs):
        nonlocal missed
        reply = send(report, **kwargs)
        if not missed and report[3] == 0xa4 and report[5] == 2:
            missed = True
            return []
        return reply

    with patch.object(desktop.chip, "send", drop_once):
        result, history, dispatched, recovery = desktop.execute(Restore(review))
    assert missed and dispatched and isinstance(result, EditorFailure)
    assert isinstance(result.error, RollbackTimeout) and not desktop.unverified, result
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
    base = {"mode": 4, "config": {"brightness": 27, "speed": 36}}
    lighting = blocks.encode_lighting({"base": base, "vibration": False})
    lit = submit("lighting", EditorWrite.for_lighting(current, lighting, save=False), limit=11)
    assert lit.block(4) == lighting != current.block(4)
    _lost_commit(desktop, backup, lit)
    saved = submit("force", EditorWrite(lit, lit, lighting=False, save=True))
    other = submit("switch", Switch(saved, 1))
    returned = submit("switch_back", Switch(other, slot))
    assert returned.same_baseline(saved)

    # The portable restore must replace the mapping and keep destination settings.
    current = submit("restore_lighting", Restore(preview(package, returned), entry["id"]))
    edited = draft(desktop.driver, current)
    edited.upgrade_mapping()
    edited.mapping.blob[:] = profile.timing(edited.mapping.blob, double_ms=341)
    mapped = submit("mapping", EditorWrite.for_profile(current, edited.freeze(), save=False),
                    limit=8 + (len(edited.mapping.blob) + 15) // 16)
    assert mapped.block(5) == edited.mapping.blob
    review = preview(package, mapped)
    assert review.plan.touched == (5,)
    size = len(review.plan.wanted.block(5))
    restored = submit("restore_mapping", Restore(review, entry["id"]), limit=17 + (size + 15) // 16)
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


def run(apex, vader):
    counts = {}
    loader = ApexLoader(apex)
    for label, chip in (("Apex 6", ApexProfiles(apex, sku=149)), ("Apex 6 Pro", ApexProfiles(apex)),
                        ("Vader 5 Pro", Firmware(vader))):
        with TemporaryDirectory() as folder, patch.dict(os.environ, XDG_DATA_HOME=folder):
            desktop = Desktop(chip, loader)
            _profiles(desktop, Path(folder))
            counts[label] = desktop.counts
            print(label, "desktop jobs matched firmware RAM. Requests", desktop.counts)
    return counts
