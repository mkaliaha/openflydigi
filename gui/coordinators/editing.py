# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Synchronize the profile and lighting editors with verified device replies."""
from PySide6.QtCore import QObject, Signal, Slot

from flydigi.application.legacy_profiles import Destination, EditorBaseline, EditorSnapshot
from flydigi.codecs import legacy


class Editing(QObject):
    changed = Signal()
    requestInfo = Signal()
    requestSettings = Signal()
    requestStatus = Signal()
    requestTransport = Signal()

    def __init__(self, selection, devices, device, profile, lighting, vader5, settings, screen):
        super().__init__()
        self.selection = selection
        self._devices = devices
        self._device = device
        self._profile = profile
        self._lighting = lighting
        lighting.controller = profile.native
        profile.native.bind(lambda: selection.ready and profile.apex6 and not devices.currentIsDock
                            and not lighting.writing, selection.readyChanged, devices.currentChanged,
                            lighting.backendChanged, lighting.dirtyChanged, lights=lighting,
                            reload=lambda revision: self.reload(), rescan=devices.refresh)
        self._vader5 = vader5
        self._settings = settings
        self._screen = screen
        self.revision = 0
        self._devices.padChanged.connect(self.draft_changed)
        self._vader5.changed.connect(self.draft_changed)
        self._profile.editsChanged.connect(self.draft_changed)
        self._profile.loadedChanged.connect(self.draft_changed)
        self._lighting.dirtyChanged.connect(self.draft_changed)
        self._reset_lighting = None
        self._profile.resetRequested.connect(self.review_reset_lighting)
        self._lighting.dirtyChanged.connect(self.lighting_edited)
        self._lighting_profile = -1
        self._lighting_revision = None
        profile.loadCurrentRequested.connect(self.capture_lighting)
        self.native_refresh_pending = None
        self._global_crc = None
        profile.cfgIdChanged.connect(self.guard_lighting)
        profile.writingChanged.connect(self.guard_lighting)
        profile.cfgIdChanged.connect(self.profile_loading)
        selection.reconnect.connect(self.reconnected)
        selection.resetEditors.connect(self.clear_pad_editors)
        selection.retired.connect(self.retire_refresh)
        selection.retired.connect(profile.cancelSelection)
        selection.retired.connect(lighting.cancelSelection)

    @property
    def writing(self):
        return self._profile.writing or self._profile.fileBusy or self._lighting.writing or self._vader5.writing

    @property
    def exclusive(self):
        # The per-request handle must be released before retiring its draft.
        return self._vader5.busy

    @property
    def staged(self):
        # Only the legacy banks can lose RAM changes on a profile switch.
        if self._profile.apex6:
            return False, False
        return self._profile.saveNeeded, self._lighting.saveNeeded

    def inactive_dirty(self, current):
        # The cached connection also holds the legacy editor. A dock visit
        # can leave either draft in memory with no foreground native page.
        if current is self._vader5.native:
            return self._profile.dirty or self._lighting.dirty
        return self._vader5.dirty

    def connect_worker(self, worker, library):
        def submit_apex_lighting(blob, previous, save, uid, slot):
            # Lighting owns the edit. A7 also commits mapping and motors,
            # so capture the profile's reviewed bytes before queueing.
            worker.write_apex6_lighting(blob, previous, save, uid, slot, self._profile.reviewedSnapshot)

        library.requested.connect(worker.profile_library)
        worker.library_finished.connect(library.finished)
        worker.library_restored.connect(library.restored)
        self._profile.loadRequested.connect(worker.load_profile)
        self._profile.loadCurrentRequested.connect(worker.load_current_profile)
        self._worker = worker
        self._profile.writeRequested.connect(self.submit_legacy_profile)
        self._profile.apex6WriteRequested.connect(worker.write_apex6_profile)
        self._profile.resetRequested.connect(worker.reset_profile)
        self._profile.switchCopyRequested.connect(worker.copy_to_switch)
        self._lighting.writeRequested.connect(self.submit_legacy_lighting)
        self._lighting.apex6WriteRequested.connect(submit_apex_lighting)
        self._vader5.library.requested.connect(worker.vader_library)
        worker.vader_library_finished.connect(self._vader5.library.finished)
        self._vader5.requested.connect(worker.vader_config)
        worker.vader_recording_ready.connect(self._vader5.recordingReady)
        worker.vader_config_finished.connect(self._vader5.finished)
        worker.active_changed.connect(self.active_changed)
        worker.native_status.connect(self.native_status)
        worker.legacy_status.connect(self.legacy_status)
        worker.profile_loaded.connect(self._profile.profileLoaded)
        worker.current_profile_loaded.connect(self.current_profile_loaded)
        worker.profile_load_failed.connect(self._profile.loadFailed)
        worker.profile_reset_finished.connect(self.profile_reset_finished)
        worker.switch_copy_finished.connect(self.switch_copy_finished)
        worker.profile_write_finished.connect(self.profile_write_finished)
        worker.apex6_profile_written.connect(self.apex6_profile_written)
        worker.apex6_profile_write_failed.connect(self._profile.apex6WriteFailed)
        worker.apex6_reload_required.connect(self.apex6_reload_required)
        worker.lighting_loaded.connect(self.legacy_lighting_loaded)
        worker.lighting_written.connect(self.lighting_written)
        worker.lighting_write_failed.connect(self._lighting.writeFailed)
        worker.legacy_lighting_uncertain.connect(self.legacy_lighting_uncertain)
        worker.apex6_lighting_loaded.connect(self.apex6_lighting_loaded)
        worker.apex6_lighting_written.connect(self.apex6_lighting_written)

    def _legacy_baseline(self, uid, raw):
        profile = self._profile.legacyBaseline(uid, raw)
        lights = self._lighting.legacyBaseline(uid, raw)
        if profile is not None and lights is not None:
            return EditorBaseline(uid, raw, profile, lights)
        return None

    def submit_legacy_profile(self, request):
        before = self._legacy_baseline(request.uid, request.raw) if request.save else None
        self._worker.write_profile(request, before)

    def submit_legacy_lighting(self, blob, previous, save, uid, slot):
        before = self._legacy_baseline(uid, slot) if save else None
        self._worker.write_lighting(blob, previous, save, uid, slot, before)

    def retire_refresh(self):
        # A failed info poll can retire the connection before its A1 reply
        # ever arrives. The next connection has no discard approval, even
        # for the same UUID and an unchanged draft revision.
        self.native_refresh_pending = None

    def reconnected(self):
        self.read_the_rest(keep_edits=True)

    def draft_changed(self):
        self.revision += 1
        self.changed.emit()

    @Slot()
    def reload(self):
        """Re-read from the pad: device info and the running profile.

        Other profiles stay unread until opened, because each read makes the
        pad audibly re-seat its trigger motors.
        """
        if self.selection.polling and not self.selection.ready:
            self.selection.poll_pad(explicit=True)
            return
        self.requestInfo.emit()
        self.read_the_rest(keep_edits=False)

    def read_the_rest(self, keep_edits):
        """Everything the window shows apart from the device info.

        Apart, because the two callers arrive differently. The Reload button
        asks for the info along with the rest; a reconnect is *triggered* by an
        info reply, and asking again there would be putting a question to the
        pad it has just answered.

        `keep_edits` is the other difference. Pressing Reload is someone asking
        for the pad's version of the truth, so it wins over anything unsaved. A
        pad falling asleep on a half-finished remap and being woken again is not
        anyone asking for anything, and answering it by dropping the remap would
        be the app losing work nobody told it to lose -- and the pad does sleep,
        in minutes, while an editing session touches it not at all.
        """
        if self._profile.apex6:
            # Reconnecting during an explicit reload must not cancel the
            # current-profile read requested by the user.
            if not keep_edits or (self.native_refresh_pending is None and not self._profile.reloadRequired
                                  and not (self._lighting.dirty or self._profile.dirty
                                           or self._profile.writing or self._lighting.writing)):
                self.native_refresh_pending = (self.revision, keep_edits)
            self.requestStatus.emit()
            self.requestTransport.emit()
            self.requestSettings.emit()
            return
        # Legacy mapping and lighting reads both select a slot. Resolve
        # the running bank in the worker just before reading either one.
        # With an existing draft even a reconnect gets only passive status.
        if keep_edits and (self._profile.reloadRequired or self._profile.dirty
                           or self._profile.writing or self._lighting.dirty or self._lighting.writing):
            self.requestStatus.emit()
        else:
            self._profile.forget(retain=self._lighting.dirty or self._lighting.saveNeeded)
        self.requestTransport.emit()
        self.requestSettings.emit()

    def clear_pad_editors(self, code, uid=""):
        self.native_refresh_pending = None
        self._global_crc = None
        self._profile.clear(uid)
        self._profile.modelCode = code
        self._lighting.clear(code == "k6")
        self._settings.bind(code, uid)
        self._screen.clearStatus()
        self._device.versionsReceived({})
        self._device.transportReceived({})

    def guard_lighting(self):
        profile = self._profile
        if profile.apex6:
            # Both editors write against the same verified native snapshot.
            self._lighting.setProfileBlocked(profile.writing or not profile.canApply)
            return
        self._lighting.setProfileBlocked(profile.writing or profile.reloadRequired or profile.refreshing
                                         or (profile.loaded and profile.cfgId != profile.slots.active))

    def profile_loading(self):
        if self._profile.reloadRequired:
            # Revoke the write target. A matching recheck must keep the
            # lighting draft. A deliberate reload reads both editors anew.
            self._lighting.setActive(-1)
            if self._profile.apex6 and not self._profile.verifyRequired:
                self._lighting_profile = -1
            return
        slot = self._profile.cfgId
        if slot != self._lighting_profile:
            self._lighting.clear(apex6=self._profile.apex6)
        self._lighting_profile = slot

    @Slot(str, int)
    def apex6_reload_required(self, uid, slot):
        if self.selection.backend_key != ("k6", uid):
            return
        if slot == -1:
            # Settings apply across profiles. An uncertain A0 revokes the
            # active editor even if a quick switch has changed its slot.
            self._settings.setRecoveryRequired(True)
            slot = self._profile.cfgId
        if self._profile.requireReload(slot):
            self.native_refresh_pending = None

    def legacy_status(self, raw):
        # Passive observations must never start a selecting read. A Switch
        # bank can share a displayed number with an unrelated XInput slot.
        profile = self._profile
        if not self.selection.ready or profile.apex6 or profile.reloadRequired or not profile.loaded:
            return
        slot = legacy.logical_slot(raw)
        if slot == profile.cfgId and profile.config.cfg_id != raw:
            profile.requireReload(slot)
        elif slot != profile.slots.active:
            self.active_changed(slot)

    def native_status(self, state):
        profile, lights = self._profile, self._lighting
        if not self.selection.ready or not profile.apex6:
            return
        # Unlike Vader's all-in-one snapshot, Apex globals live in the
        # settings editor. A1 reports their checksum independently of XMUL.
        previous, self._global_crc = self._global_crc, state[5]
        if self.native_refresh_pending is not None or not profile.loaded:
            self.active_changed(state[0])
            return
        if previous is not None and previous != state[5]:
            self.requestSettings.emit()
        if profile.reloadRequired or profile.refreshing or profile.writing or lights.writing:
            return
        # A1 is a hint, never a new write baseline. An external switch
        # (even a switch back) needs a full, non-selecting read.
        profile.observeNative(state, lighting_dirty=lights.dirty)
        if not profile.reloadRequired:
            lights.setActive(profile.slots.active)

    def active_changed(self, slot):
        if not self.selection.ready:
            return
        # A status poll identifies a slot without reading its contents.
        if not self._profile.reloadRequired:
            self._lighting.setActive(slot)
        if self._profile.apex6 and self.native_refresh_pending is not None:
            revision, keep_edits = self.native_refresh_pending
            self.native_refresh_pending = None
            # Editing is already possible while the status reply is queued.
            # Even an explicit discard only covers the draft reviewed then.
            if (revision == self.revision and not (self._profile.writing or self._lighting.writing)
                    and not (keep_edits and (self._profile.dirty or self._lighting.dirty))):
                if not keep_edits:
                    self._lighting.clear(apex6=True, reloading=True)
                self._profile.reloadActive(slot, retain=self._lighting.dirty or self._lighting.saveNeeded)
                return
        if not self._profile.reloadRequired:
            self._profile.setActive(slot)

    def review_reset_lighting(self, request):
        self._reset_lighting = request

    def lighting_edited(self):
        # A later edit was never included in the discard confirmation.
        self._reset_lighting = None

    @Slot(object, object)
    def profile_reset_finished(self, request, result):
        discard = self._reset_lighting is request
        if not self._profile.finishReset(request, result):
            return
        self._reset_lighting = None
        if discard and self.selection.backend_key == (self._profile.modelCode, request.uid):
            presets = self._devices.capabilities.get("factory_lighting_slots", ())
            if request.all_slots or request.cfg_id in presets:
                self._lighting.clear()
        self.active_changed(result.slot)

    @Slot(str)
    def legacy_lighting_uncertain(self, uid):
        if self.selection.backend_key == (self._profile.modelCode, uid):
            self._profile.requireReload(self._profile.cfgId)

    def legacy_lighting_loaded(self, blob, uid, slot):
        if (self.selection.backend_key != (self._profile.modelCode, uid)
                or self._profile.reloadRequired or self._lighting.writing
                or self._lighting.dirty
                or self._profile.config is None or self._profile.config.cfg_id != slot):
            return  # a newer selection or an edit preserved across reconnect
        self._lighting.configLoaded(blob, uid, slot)

    @Slot(object)
    def capture_lighting(self, request):
        # The current-profile request covers both editors. Retain the reviewed
        # lighting revision alongside the profile's operation token.
        # An initial passive lighting response can land before this
        # combined read. No loaded draft existed at submission in that case.
        self._lighting_revision = self._lighting.revision if self._lighting.loaded else None

    def current_profile_loaded(self, request, config):
        # Accept the slot, mapping and lighting as one snapshot. A cancelled
        # read must not leave a second, independently delivered lighting reply.
        newer = (self._lighting.dirty if self._lighting_revision is None
                 else self._lighting_revision != self._lighting.revision)
        if self._profile.currentProfileLoaded(request, config, newer_lighting=newer,
                                              lighting_dirty=self._lighting.dirty):
            slot = config.slot
            self.active_changed(slot)
            if isinstance(config, EditorSnapshot):
                self._lighting.configLoaded(config.lighting.data, config.uid, config.lighting.slot)
            else:
                self.apex6_lighting_loaded(config.block(4), config.uid, slot)
                self._settings.setRecoveryRequired(False)
            self._device.status = f"Profile {slot + 1} read"
        elif self._profile.verifyRequired and not self._profile.refreshing:
            # A later Check again must not inherit a failed discard approval.
            self._lighting.cancelReload()
        self._profile.finishSelection(request)

    def apex6_lighting_loaded(self, blob, uid, slot):
        if (self.selection.backend_key != ("k6", uid) or self._profile.reloadRequired
                or (self._profile.cfgId >= 0 and slot != self._profile.cfgId)):
            return  # a read queued before a newer profile selection
        self._lighting.apex6ConfigLoaded(blob, uid, slot)

    @Slot(object, object)
    def switch_copy_finished(self, request, result):
        verified = result is not None and result.source_verified
        if not self._profile.finishSwitchCopy(request, source_verified=verified) or result is None:
            return
        if not verified or result.destination is not Destination.ACKNOWLEDGED or result.issues:
            source = "verified" if verified else "unconfirmed"
            self._device.error = (f"Switch slot {result.slot}: {result.destination.value}. "
                                  f"Running profile {source}. " + " ".join(result.issues)).rstrip()
            return
        note = f"; dropped: {', '.join(result.stripped)}" if result.stripped else ""
        self._device.status = f"Profile {request.cfg_id + 1} copied to Switch slot {result.slot}{note}"

    @Slot(object, object, bool)
    def profile_write_finished(self, request, result, reload_required):
        if not self._profile.finishWrite(request, result, reload_required=reload_required):
            return
        if result.committed is not None:
            self._lighting.legacyProfileSaved(result.committed)
        where = "saved to flash" if result.saved else "in memory only"
        self._device.status = (
            f"Profile {request.cfg_id + 1}: wrote {result.packets} packet(s), {where}")

    @Slot(object, object)
    def apex6_profile_written(self, request, observed):
        if not self._profile.apex6Written(request, observed):
            return
        if request.save:
            self._lighting.profileSaved(observed.slot)
        outcome = "save acknowledged" if request.save else "applied and verified"
        self._device.status = f"Profile {observed.slot + 1} {outcome}"

    @Slot(object, str)
    def apex6_lighting_written(self, result, uid):
        if self._lighting.confirmWritten(result.data, result.save_acknowledged, uid, result.slot):
            self._profile.apex6LightingWritten(result, uid)

    def lighting_written(self, packets, saved, blob, uid, slot, committed):
        if not self._lighting.confirmWritten(blob, saved, uid, slot):
            return
        if committed is not None:
            self._profile.legacyLightingSaved(committed)
        where = "saved to flash" if saved else "in memory only"
        self._device.status = f"Lighting: wrote {packets} packet(s), {where}"
