# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Synchronize the profile and lighting editors with verified device replies."""
from PySide6.QtCore import QObject, Signal, Slot

from flydigi.application.legacy_profiles import Destination, EditorBaseline
from flydigi.codecs import legacy
from flydigi.domain.devices import Feature, controller_features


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
        profile.gpa6Controller.bind_editors(settings, lighting)
        profile.gpa6Controller.bind(lambda: selection.ready and profile.activeController is not None and not devices.currentIsDock,
                            selection.readyChanged, devices.currentChanged,
                            available=profile.gpa6Available, rescan=devices.refresh)
        profile.gpa6Controller.snapshotChanged.connect(self.gpa6_snapshot)
        profile.gpa6Controller.notice.connect(self.gpa6_notice)
        profile.gpa6Controller.live.failed.connect(self.live_failed)
        for owner in (profile.gpa6Controller, vader5.gpa6Controller):
            owner.resetFinished.connect(self.refresh_after_reset)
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
        profile.cfgIdChanged.connect(self.guard_lighting)
        profile.writingChanged.connect(self.guard_lighting)
        profile.cfgIdChanged.connect(self.profile_loading)
        selection.reconnect.connect(self.reconnected)
        selection.resetEditors.connect(self.clear_pad_editors)
        selection.retired.connect(profile.cancelSelection)
        selection.retired.connect(lighting.cancelSelection)

    @property
    def writing(self):
        return self._profile.writing or self._profile.fileBusy or self._lighting.writing or self._vader5.writing

    @property
    def exclusive(self):
        # The Vader editor owns its pending requests until they settle.
        return self._vader5.busy

    @property
    def staged(self):
        # Only the legacy banks can lose RAM changes on a profile switch.
        if self._profile.activeController is not None:
            return False, False
        return self._profile.saveNeeded, self._lighting.saveNeeded

    def inactive_dirty(self, current):
        # The cached connection also holds the legacy editor. A dock visit
        # can leave either draft in memory with no foreground GPA6 page.
        if current is self._vader5.gpa6Controller:
            return self._profile.dirty or self._lighting.dirty
        return self._vader5.dirty

    def connect_worker(self, worker, library):
        for controller in (self._profile.gpa6Controller, self._vader5.gpa6Controller):
            controller.settings.connect_worker(worker)
            controller.live.connect_worker(worker)
            controller.requested.connect(worker.gpa6_job)
            controller.previewRequested.connect(worker.preview_backup)
            worker.backup_previewed.connect(controller.previewed)
            worker.gpa6_finished.connect(controller.finished)
        for collection in (library, self._vader5.library):
            collection.requested.connect(worker.profile_library)
            worker.library_finished.connect(collection.receive)
            worker.gpa6_finished.connect(collection.settled)
        self._profile.loadRequested.connect(worker.load_profile)
        self._profile.loadCurrentRequested.connect(worker.load_current_profile)
        self._worker = worker
        self._profile.writeRequested.connect(self.submit_legacy_profile)
        self._profile.resetRequested.connect(worker.reset_profile)
        self._profile.switchCopyRequested.connect(worker.copy_to_switch)
        self._lighting.writeRequested.connect(self.submit_legacy_lighting)
        worker.active_changed.connect(self.active_changed)
        worker.gpa6_status.connect(self.gpa6_status)
        worker.legacy_status.connect(self.legacy_status)
        worker.profile_loaded.connect(self._profile.profileLoaded)
        worker.current_profile_loaded.connect(self.current_profile_loaded)
        worker.profile_load_failed.connect(self._profile.loadFailed)
        worker.profile_reset_finished.connect(self.profile_reset_finished)
        worker.switch_copy_finished.connect(self.switch_copy_finished)
        worker.profile_write_finished.connect(self.profile_write_finished)
        worker.gpa6_reload_required.connect(self.gpa6_reload_required)
        worker.lighting_loaded.connect(self.legacy_lighting_loaded)
        worker.lighting_written.connect(self.lighting_written)
        worker.lighting_write_failed.connect(self._lighting.writeFailed)
        worker.legacy_lighting_uncertain.connect(self.legacy_lighting_uncertain)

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
        owner = self.selection.active_controller()
        if owner is not None:
            self.reload_profile(owner, owner.revision)
        elif self.selection.polling and not self.selection.ready:
            self.selection.poll_pad(explicit=True)
        elif self._profile.activeController is not None and not self.selection.ready:
            # A standalone view can bind its handle before the first info reply.
            self.refresh_device()
            self.requestSettings.emit()
        else:
            self.requestInfo.emit()
            self.read_the_rest(keep_edits=False)

    def reload_profile(self, owner, revision):
        """Refresh only telemetry supported by the selected handle on explicit Reload."""
        if owner.revision != revision or not owner.canReload:
            return
        if owner.connected and Feature.BACKGROUND_STATUS in controller_features(owner.driver, self._devices.capabilities):
            self.refresh_device()
        # Emitting Qt signals can change the selection, authority or draft.
        owner.reload(revision)

    def refresh_after_reset(self):
        owner = self.sender()
        self._devices.refresh()
        if owner.connected and Feature.BACKGROUND_STATUS in controller_features(owner.driver, self._devices.capabilities):
            self.refresh_device()

    def refresh_device(self):
        # A complete read already includes RAM 1. Only battery and
        # transport information need the separate cached-handle reports.
        self.requestInfo.emit()
        self.requestTransport.emit()

    def read_the_rest(self, keep_edits):
        """A reconnect verifies retained edits. Only Reload may replace them."""
        owner = self._profile.activeController
        if owner is not None:
            if keep_edits:
                owner.refresh()
                self.requestTransport.emit()
                self.requestSettings.emit()
            else:
                owner.reload(self._profile.generation)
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
        self._profile.clear(uid)
        self._profile.modelCode = code
        if self._profile.activeController is not None:
            self._lighting.clearProfile()
        else:
            self._lighting.clear()
        self._settings.bind(code, uid)
        self._screen.clearStatus()
        self._device.versionsReceived({})
        self._device.transportReceived({})

    def guard_lighting(self):
        profile = self._profile
        if profile.activeController is not None:
            return
        self._lighting.setProfileBlocked(profile.writing or profile.reloadRequired or profile.refreshing
                                         or (profile.loaded and profile.cfgId != profile.slots.active))

    def profile_loading(self):
        if self._profile.activeController is not None:
            return
        if self._profile.reloadRequired:
            self._lighting.setActive(-1)
            return
        slot = self._profile.cfgId
        if slot != self._lighting_profile:
            self._lighting.clear()
        self._lighting_profile = slot

    @Slot(str, int)
    def gpa6_reload_required(self, uid, slot):
        if self._profile.activeController is None or self.selection.backend_key != (self._profile.modelCode, uid):
            return
        if slot == -1:
            # Settings apply across profiles. An uncertain A0 revokes the
            # active editor even if a quick switch has changed its slot.
            self._settings.setRecoveryRequired(True)
            slot = self._profile.cfgId
        self._profile.requireReload(slot)

    def legacy_status(self, raw):
        # Passive observations must never start a selecting read. A Switch
        # bank can share a displayed number with an unrelated XInput slot.
        profile = self._profile
        if not self.selection.ready or profile.config is None or profile.reloadRequired:
            return
        slot = legacy.logical_slot(raw)
        if slot == profile.cfgId and profile.config.cfg_id != raw:
            profile.requireReload(slot)
        elif slot != profile.slots.active:
            self.active_changed(slot)

    def live_failed(self, message):
        self._device.error = message

    def gpa6_notice(self, message):
        if message:
            self._device.status = message

    def gpa6_snapshot(self, snapshot, decision):
        self._device.status = f"Profile {snapshot.slot + 1} read"

    def gpa6_status(self, state):
        # A connection info reply includes A1. Route it through the same
        # observation policy as a standalone GPA6 poll.
        owner = self._profile.activeController
        if self.selection.ready and owner is not None:
            if not owner.loaded:
                owner.refresh()
            else:
                owner.status(state)

    def active_changed(self, slot):
        if self.selection.ready and not self._profile.reloadRequired and self._profile.activeController is None:
            self._lighting.setActive(slot)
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
        if self._profile.currentProfileLoaded(request, config, newer_lighting=newer):
            self.active_changed(config.slot)
            self._lighting.configLoaded(config.lighting.data, config.uid, config.lighting.slot)
            self._device.status = f"Profile {config.slot + 1} read"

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

    def lighting_written(self, packets, saved, blob, uid, slot, committed):
        if not self._lighting.confirmWritten(blob, saved, uid, slot):
            return
        if committed is not None:
            self._profile.legacyLightingSaved(committed)
        where = "saved to flash" if saved else "in memory only"
        self._device.status = f"Lighting: wrote {packets} packet(s), {where}"
