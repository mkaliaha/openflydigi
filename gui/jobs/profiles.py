# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read, apply, reset and save the selected controller’s profiles and lighting."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event

from flydigi import factory_config
from flydigi.application import legacy_profiles as profiles
from flydigi.codecs import legacy
from flydigi.domain.native import Snapshot

from .requests import ApexSwitch, ProfileWrite
from .requests import LegacyProfileWrite, LegacyReset, LegacySwitchCopy

from . import reports
from .base import Task
from .executor import DeviceExecutor


@dataclass(frozen=True)
class ReadProfile(Task):
    """Read a single legacy profile, leaving the pad on it.

    Reading switches the pad, and that is the intended effect: opening a
    profile is how you switch to it, the way Space Station does it. The
    pad then runs what is on screen, which is also what makes saving
    correct -- the save command commits whichever profile is running.

    Reading is not free: the pad audibly re-seats its trigger motors on
    every config read, so profiles are fetched one at a time, when first
    opened, never all four to fill a list.
    """
    cfg_id: int
    label = 'load profile'

    def reject(self, publish):
        publish(reports.ProfileLoadFailed(self.cfg_id))

    def run(self, io: DeviceExecutor):
        cfg_id = self.cfg_id
        if io.native(self, lambda pad: self.reject(io.publish)):
            return
        if io._uid in io._unverified_profiles:
            io.publish(reports.ProfileWriteRefused("Profile state unverified. Use Reload from pad."))
            self.reject(io.publish)
            return
        io.publish(reports.Status(f"Reading profile {cfg_id + 1}…"))

        def work(ctrl):
            return profiles.read_editor(io.legacy_profiles(ctrl), select=cfg_id)

        editor = io._attempt(work, f"reading profile {cfg_id + 1}")
        if editor is None:
            self.reject(io.publish)
            return
        io.check_cancelled()
        snapshot, lights = editor.profile, editor.lighting
        io.publish(reports.ProfileLoaded(snapshot.raw, snapshot.packed, snapshot.title))
        io.publish(reports.ActiveChanged(editor.slot))
        io.publish(reports.LightingLoaded(lights.data, editor.uid, lights.slot))
        io.publish(reports.Status(f"Profile {cfg_id + 1} read"))


@dataclass(frozen=True)
class SwitchApexProfile(Task):
    """An explicit A2 needs the reviewed outgoing profile and a recovery copy."""
    request: ApexSwitch
    label = 'switch profile'

    def reject(self, publish):
        publish(reports.CurrentProfileLoaded(self.request, None))

    def run(self, io: DeviceExecutor):
        def switch(pad):
            io._require_verified_native(pad.uid)
            pad.switch_profile(self.request)

        if not io.native(self, switch, slot=self.request.baseline.slot):
            self.reject(io.publish)


@dataclass(frozen=True)
class ReadCurrentProfile(Task):
    """Resolve the live slot on the worker, never from cached picker state."""
    request: object
    label = 'load current profile'
    needs_ready = False

    def reject(self, publish):
        publish(reports.CurrentProfileLoaded(self.request, None))

    def run(self, io: DeviceExecutor):
        request = self.request
        def read(pad):
            pad.load_current_profile(request, verify_global=pad.uid in io._unverified_profiles)
            io.check_cancelled()
            io._unverified_profiles.discard(pad.uid)

        if io.native(self, read):
            return

        editor = io._attempt(lambda ctrl: profiles.read_editor(io.legacy_profiles(ctrl)),
                             "reading the active profile and lighting")
        if editor is not None:
            # Command 166 commits both. Only a complete read lifts the guard.
            io.check_cancelled()
            io._unverified_profiles.discard(editor.uid)
        io.publish(reports.CurrentProfileLoaded(request, editor))


@dataclass(frozen=True)
class ResetProfile(Task):
    """Command 175 always resets all slots. A single slot needs factory bytes."""
    request: LegacyReset

    def reject(self, publish):
        publish(reports.ProfileResetFinished(self.request, None))

    def run(self, io: DeviceExecutor):
        request = self.request
        if not io._profile_target_matches(request.uid):
            io.publish(reports.ProfileResetFinished(request, None))
            return
        scope = "every profile" if request.all_slots else f"profile {request.cfg_id + 1}"
        io.publish(reports.Status(f"Restoring {scope} to factory…"))

        def work(ctrl):
            port = io.legacy_profiles(ctrl, request.uid)
            if request.all_slots:
                return profiles.reset_all_profiles(port)
            return profiles.reset_profile(port, request.cfg_id, factory_config, require_active=True)

        result = io._attempt(work, f"restoring {scope}")
        if result is None or not result.saved:
            io._unverified_profiles.add(request.uid)
        io.publish(reports.ProfileResetFinished(request, result))
        if result is None or not result.saved:
            return
        lights = io._attempt(
            lambda ctrl: profiles.read_lighting(io.legacy_profiles(ctrl, request.uid),
                                                result.slot, expected_raw=result.raw),
            "checking lighting after reset")
        if lights is None:
            io._unverified_profiles.add(request.uid)
            io.publish(reports.LegacyLightingUncertain(request.uid))
            return
        io.publish(reports.LightingLoaded(lights.data, request.uid, lights.slot))
        io.publish(reports.Status(f"Restored {scope} to factory"))


@dataclass(frozen=True)
class CopyToSwitch(Task):
    request: LegacySwitchCopy

    def reject(self, publish):
        publish(reports.SwitchCopyFinished(self.request, None))

    def run(self, io: DeviceExecutor):
        request = self.request
        if not io._profile_target_matches(request.uid):
            io.publish(reports.SwitchCopyFinished(request, None))
            return
        slot = request.cfg_id
        target = legacy.switch_cfg_id(slot)
        io.publish(reports.Status(f"Copying profile {slot + 1} to Switch slot {target}…"))

        def work(ctrl):
            return profiles.copy_to_switch(io.legacy_profiles(ctrl, request.uid), slot,
                                           select_source=False, reviewed=request.reviewed)

        result = io._attempt(work, f"copying profile {slot + 1} to Switch")
        if result is None or not result.source_verified:
            io._unverified_profiles.add(request.uid)
        io.publish(reports.SwitchCopyFinished(request, result))


@dataclass(frozen=True)
class WriteLegacyProfile(Task):
    """Apply a legacy draft to the pad and slot it was submitted for."""
    request: LegacyProfileWrite
    reviewed: profiles.EditorBaseline | None

    def reject(self, publish):
        publish(reports.ProfileWriteFinished(self.request, None, False))

    def run(self, io: DeviceExecutor):
        request = self.request
        if not io._profile_target_matches(request.uid):
            io.publish(reports.ProfileWriteFinished(request, None, request.uid in io._unverified_profiles))
            return
        cfg_id = request.cfg_id
        io.publish(reports.Status(f"Writing profile {cfg_id + 1}…"))
        dispatched = Event()

        def work(ctrl):
            port = io.legacy_profiles(ctrl, request.uid, dispatched=dispatched)
            if request.save:
                before = self.reviewed
                if (before is None or (before.uid, before.raw) != (request.uid, request.raw)
                        or before.packed != request.previous or request.active != cfg_id
                        or cfg_id != legacy.logical_slot(request.raw)):
                    raise profiles.ProfileWriteRefused("Reload the profile and lighting before saving.")
                return profiles.save_editor(port, before, profile=request.blob)
            edit = profiles.ProfileEdit(cfg_id, request.active, request.previous, request.blob,
                                        False, raw=request.raw)
            return profiles.apply_profile(port, edit)

        result = io._attempt(work, f"writing profile {cfg_id + 1}", retry=False)
        uncertain = (dispatched.is_set() if result is None else
                     request.save and (not result.saved or result.committed is None))
        if uncertain:
            io._unverified_profiles.add(request.uid)
        io.publish(reports.ProfileWriteFinished(request, result, uncertain))


@dataclass(frozen=True)
class WriteApexProfile(Task):
    request: ProfileWrite
    label = 'write profile'

    def reject(self, publish):
        publish(reports.Apex6ProfileWriteFailed(self.request))

    def run(self, io: DeviceExecutor):
        request = self.request
        if not io._profile_target_matches(request.baseline.uid):
            io.publish(reports.Apex6ProfileWriteFailed(request))
        elif not io.native(self, lambda pad: pad.write_profile(request), slot=request.baseline.slot):
            io.publish(reports.ProfileWriteRefused("Controller changed. Reload before applying the profile."))
            io.publish(reports.Apex6ProfileWriteFailed(request))


@dataclass(frozen=True)
class ReadLighting(Task):
    slot: int
    label = 'load lighting'
    needs_ready = False

    def run(self, io: DeviceExecutor):
        slot = self.slot
        if io.native(self, lambda pad: pad.load_lighting()):
            return

        def work(ctrl):
            return profiles.read_lighting(io.legacy_profiles(ctrl), slot)

        lights = io._attempt(work, "reading the lighting config")
        if lights is not None:
            io.publish(reports.LightingLoaded(lights.data, io._uid, lights.slot))


@dataclass(frozen=True)
class WriteLegacyLighting(Task):
    blob: bytes
    previous: bytes
    save: bool
    uid: str
    slot: int
    reviewed: profiles.EditorBaseline | None

    def reject(self, publish):
        publish(reports.LightingWriteFailed(self.blob, self.uid, self.slot))

    def run(self, io: DeviceExecutor):
        blob, previous, save, uid, slot = self.blob, self.previous, self.save, self.uid, self.slot
        if not io._profile_target_matches(uid):
            io.publish(reports.LightingWriteFailed(blob, uid, slot))
            return
        io.publish(reports.Status("Writing lighting…"))
        dispatched = Event()

        def work(ctrl):
            port = io.legacy_profiles(ctrl, uid, dispatched=dispatched)
            if save:
                before = self.reviewed
                if (before is None or (before.uid, before.raw) != (uid, slot)
                        or before.lighting != previous):
                    raise profiles.ProfileWriteRefused("Reload the profile and lighting before saving.")
                return profiles.save_editor(port, before, lighting=blob)
            return profiles.apply_lighting(port, profiles.Lighting(slot, previous), blob, save=False)

        result = io._attempt(work, "writing lighting")
        if result is None or (save and (not result.saved or result.committed is None)):
            if dispatched.is_set():
                io._unverified_profiles.add(uid)
                io.publish(reports.LegacyLightingUncertain(uid))
            if result is not None:
                io.publish(reports.ProfileWriteRefused("Lighting save unconfirmed. Reload the controller before writing."))
            io.publish(reports.LightingWriteFailed(blob, uid, slot))
            return
        committed = result.committed if save else None
        data = committed.lighting if committed is not None else result.observed.data
        io.publish(reports.LightingWritten(result.packets, result.saved, data, uid, slot, committed))


@dataclass(frozen=True)
class WriteApexLighting(Task):
    blob: bytes
    previous: bytes
    save: bool
    uid: str
    slot: int
    reviewed: Snapshot | None
    label = 'write lighting'

    def reject(self, publish):
        publish(reports.LightingWriteFailed(self.blob, self.uid, self.slot))

    def run(self, io: DeviceExecutor):
        blob, previous, save, uid, slot = self.blob, self.previous, self.save, self.uid, self.slot
        if not io._profile_target_matches(uid):
            io.publish(reports.LightingWriteFailed(blob, uid, slot))
        elif not io.native(self, lambda pad: pad.write_lighting(blob, previous, save, uid, slot, self.reviewed),
                           slot=slot):
            io.publish(reports.Failed("Controller changed; reload before writing Apex 6 lighting"))
            io.publish(reports.LightingWriteFailed(blob, uid, slot))
