# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One selected Vader 5 Pro GPA6 controller, always on its active slot."""
from __future__ import annotations

from ..coordinators.gpa6 import Gpa6Controller
from ..jobs.requests import VaderRequest

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.application import vader5_edit
from flydigi.domain.native import RestoreScope, Snapshot
from flydigi.domain.sessions import Recovery, Review
from flydigi.codecs.gpa6 import blocks
from .gpa6_analog import Gpa6AnalogModel
from .gpa6_buttons import Gpa6ButtonsModel
from .gpa6_gyro import Gpa6GyroModel
from .gpa6_macros import Gpa6MacrosModel
from .gpa6_motion_mapping import Gpa6MotionMappingModel
from .gpa6_layouts import VaderLayout
from .gpa6_profile import Gpa6Profile
from .gpa6_settings import Gpa6SettingsModel, SettingsView
from .lighting import LightingEditor, to_hex
from .vader5_library import VaderLibraryModel

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

SOURCES = VaderLayout.sources


@QmlElement
class Vader5Model(QObject):
    changed = Signal()
    requested = Signal(object)
    openRequested = Signal()
    targetChanged = Signal()
    profileReplacing = Signal()

    def __init__(self, devices):
        super().__init__(devices)
        self._devices = devices
        self.gpa6 = Gpa6Profile(self, VaderLayout, editable=lambda: self.editable)
        self._session = self.gpa6.session
        self._native = Gpa6Controller(self.gpa6, self)
        self._native.bind(lambda: self.available, self.changed, reload=self.reload)
        self.gpa6.edited.connect(self.changed)
        self.gpa6.feedback.connect(self._mapping_feedback)
        self.gpa6.conflict.connect(self._conflict)
        self.gpa6.lightingReplaced.connect(self._reset_lights)
        self._target = None
        self._foreground = False
        self._writing = None
        self._recording = False
        self._restore = None
        # Vibration sync is not verified on the restricted Vader receiver.
        self._lights = LightingEditor(self, allow_sync=False, editable=lambda: self.editable)
        self._lights.edited.connect(self._stage_light)
        self._lights.editRejected.connect(self._lighting_error)
        self.changed.connect(self._lights.invalidatePicker)
        self._message = self._restore_info = ""
        self._native_settings = Gpa6SettingsModel(
            self, self._settings_view, self._submit_setting, self._reject_setting)
        self.changed.connect(self._native_settings.sync)
        self._library = VaderLibraryModel(self)
        self._library.deviceRequested.connect(self._library_request)
        devices.relayTargetChanged.connect(self._selection)

    @Property(Gpa6Controller, constant=True)
    def native(self):
        return self._native

    @property
    def nativeReady(self):
        return self.editable

    @property
    def nativeConfig(self):
        return self.gpa6.nativeConfig

    def mappingFeatureConfig(self):
        return self.gpa6.mappingFeatureConfig()

    def _mapping_feedback(self, message):
        self._message = message

    @property
    def generation(self):
        return self._session.revision

    @property
    def _pending(self):
        return self._session.request

    @property
    def _checking(self):
        job = self._session.probe
        return job.token if job is not None else None

    @property
    def _baseline(self):
        # Create a disposable typed editor view. Only the immutable snapshot
        # can become the reviewed baseline of another worker submission.
        return self.gpa6.baseline

    def _selection(self):
        target = self._devices.vader5_target()
        foreground = target is not None and self._devices.currentVader5Gpa6
        switched = self.loaded and self._devices.pad != "uid:" + self._session.uid
        same = target == self._target and not switched
        if same and foreground == self._foreground:
            return
        # A dock visit hides the page without replacing the selected pad.
        # Keep a confirmed write and accept its verified result even while
        # hidden. Loss of the UUID or a node change still invalidates it.
        if not (same and self._pending and self._pending.mutates):
            self.cancelPending()
        self._target = target
        self._foreground = foreground
        self._restore = None
        self._restore_info = ""
        if switched or not self.reloadRequired:
            self._message = ""
        # A missing device can return at another node. Keep local edits only
        # for the same selected UUID. All writes still compare the live bytes.
        if not same:
            if switched or not self.loaded:
                self._session.select(target[1] if target else "")
            else:
                self._session.select(self._session.uid, retain=True)
        if switched:
            self.profileReplacing.emit()
            self.gpa6.replace(None, reset=True)
            self.changed.emit()
        else:
            if same and not self.writing:
                self._session.invalidate()
            self.changed.emit()
        # A receiver-to-cable change can move the same UUID to a different
        # node in one scan, without an intervening offline notification.
        self.targetChanged.emit()

    def cancelPending(self):
        self._cancel_check()
        if self._pending:
            # A disconnect can race the first mutation. Keep the editor
            # locked until the worker has finished with the old handle.
            request = self._pending
            if request.mutates:
                self._session.failed(dispatched=request.dispatched.is_set())
            request.cancelled.set()
            request.stop.set()
            self._session.finish(request)

    def shutdown(self):
        # aboutToQuit may bypass both UI guards. The worker signals done
        # directly, so this also works after the GUI event loop has stopped.
        if self._writing:
            self._writing.done.wait()
            if self._pending is self._writing:
                self._session.finish(self._writing)
            self._writing = None
        self.cancelPending()

    @Property(int, notify=changed)
    def revision(self):
        """Bind file dialogs and confirmations to the view that opened them."""
        return self.generation

    @Property(bool, notify=changed)
    def available(self):
        return self._foreground

    @Property(bool, notify=changed)
    def writing(self):
        return self._writing is not None

    @Property(bool, notify=changed)
    def busy(self):
        return self._pending is not None

    @Property(bool, notify=changed)
    def loaded(self):
        return self._session.baseline is not None

    @Property(int, notify=changed)
    def slot(self):
        return self._session.slot + 1 if self.loaded and not self.reloadRequired else 0

    @Property(bool, notify=changed)
    def reloadRequired(self):
        return bool(self._session.recovery)

    @Property(bool, notify=changed)
    def verifyRequired(self):
        return self._session.recovery in (Recovery.AWAY, Recovery.VERIFY, Recovery.CONFLICT)

    @Property(bool, notify=changed)
    def canReload(self):
        return self.available and not self.busy and not self.writing and self._restore is None

    @Property(str, notify=changed)
    def message(self):
        if not self._message and self.gpa6.macros.recorded_draft:
            return self.gpa6.macros.validation or "Review the recorded draft and choose Update macro."
        return self._message

    @Property(str, notify=changed)
    def restoreInfo(self):
        return self._restore_info

    @Property(bool, notify=changed)
    def restoreProfileOnly(self):
        return self._restore is not None and self._restore.package.scope is RestoreScope.VADER_PROFILE

    @Property(bool, notify=changed)
    def profileDirty(self):
        return self.gpa6.profileDirty

    @Property(bool, notify=changed)
    def lightingDirty(self):
        return self.gpa6.lightingDirty

    @Property(bool, notify=changed)
    def dirty(self):
        return self.profileDirty or self.lightingDirty

    @Property(bool, notify=changed)
    def editable(self):
        return self.canReload and self.loaded and not self.reloadRequired

    @property
    def library(self):
        return self._library

    @Slot(str, str)
    def _library_request(self, action, value):
        if self.editable and (action == "library-backup" or (action == "library-preview" and not self.dirty)):
            self._submit(action, filename=value)

    @Property(str, notify=changed)
    def liveAction(self):
        return self._pending.action if self.busy and self._pending.action in ("record", "vibration") else ""

    @Property(bool, notify=changed)
    def recording(self):
        return self.liveAction == "record" and self._recording

    @Slot(object)
    def recordingReady(self, request):
        if request is self._pending and self.liveAction == "record" and not request.stop.is_set():
            self._recording = True
            self.changed.emit()

    @Slot(int, str)
    def startLive(self, revision, kind):
        if revision != self.revision or not self.editable:
            return
        if kind == "record" and self.gpa6.macros.canAdd:
            try:
                layer, macro_id = self.gpa6.macros.recordingTarget()
            except ValueError as exc:
                self._message = str(exc)
                self.changed.emit()
                return
            self._submit(kind, layer=layer, macro_id=macro_id)
        elif kind == "vibration":
            self._submit(kind)

    @Slot()
    def stopLive(self):
        if self.liveAction:
            self._pending.stop.set()

    def _submit(self, action, *, candidate=None, **options):
        if not self.available or self.busy or (self.reloadRequired and action != "read"):
            return
        self._cancel_check()
        self._message = ""
        self._recording = False
        self._session.invalidate()
        request = VaderRequest(action, *self._target, baseline=self._session.baseline,
                               candidate=candidate, **options)
        submitted = request.preview.plan.wanted if request.preview is not None else request.candidate
        self._session.submit(request, submitted)
        if request.mutates:
            self._writing = request
        self.requested.emit(request)
        self.changed.emit()

    @Slot(int, int)
    def switchSlot(self, revision, slot):
        self.native.switch(slot - 1, revision)

    def queueSwitch(self, baseline, slot):
        self._submit("switch", slot=slot)

    @Slot(int)
    def reload(self, revision):
        if revision == self.revision and self.canReload:
            self._submit("read")

    @Slot()
    def refreshOnConnect(self):
        """Check retained drafts against the new handle without discarding them."""
        if not self.canReload:
            return
        if self._session.recovery != Recovery.RELOAD:
            # Only a deliberate reload can clear an unconfirmed mutation,
            # even if it had no associated draft (a slot switch or Save).
            self._submit("read", preserve_edits=self.loaded)

    def _cancel_check(self):
        if self._checking:
            self._checking.cancelled.set()
            self._session.finish(self._checking)

    def revalidate(self, *, slot_only=False):
        """Check the same receiver without interrupting editing or dialogs."""
        recovery = self._session.recovery
        if not self.available or self.busy or recovery == Recovery.RELOAD:
            return
        if slot_only and recovery == Recovery.CONFLICT:
            return  # A known conflict waits for a rescan or deliberate recheck.
        if recovery == Recovery.VERIFY or (not slot_only and self.verifyRequired):
            self.refreshOnConnect()
            return
        if not self.loaded:
            if not slot_only:
                self.refreshOnConnect()
            return
        if self._checking:
            if slot_only or self._checking.action == "verify":
                return
            self._cancel_check()
        request = VaderRequest("poll" if slot_only else "verify", *self._target,
                               baseline=self._session.baseline)
        self._session.submit(request, background=True)
        self.requested.emit(request)

    def _away(self, message=""):
        self._message = message or "The active profile changed. Return to the edited profile to recheck your draft."
        self._restore = None
        self._restore_info = ""
        self.changed.emit()

    def nativeAway(self):
        self._away(self._message)

    def queueVerification(self):
        self._restore = None
        self._restore_info = ""
        # Cancel gestures before disabling the loader at the start of I/O.
        self.profileReplacing.emit()
        self.refreshOnConnect()

    @Slot(int, QUrl, bool)
    def chooseFile(self, revision, url, restore):
        if revision != self.revision or not self.canReload or self.reloadRequired:
            return
        if not url.toLocalFile():
            self._message = "Choose a local JSON file."
            self.changed.emit()
        elif not restore:
            self._submit("backup", filename=url.toLocalFile())
        elif self.loaded and not self.dirty:
            self._submit("preview", filename=url.toLocalFile())

    @Slot()
    def cancelRestore(self):
        if self._restore and not self.busy:
            self._restore = None
            self._restore_info = ""
            self._session.invalidate()
            self.changed.emit()

    @Slot(int, bool)
    def writeProfile(self, revision, save):
        self.native.write(lighting=False, save=save, revision=revision)

    @Slot(int, bool)
    def writeLighting(self, revision, save):
        self.native.write(lighting=True, save=save, revision=revision)

    def queueEdit(self, edit):
        self._submit("lighting" if edit.lighting else "profile", candidate=edit.candidate, save=edit.save)

    @Slot(int)
    def restore(self, revision):
        if revision == self.revision and self._restore and not self.dirty:
            self._submit("restore", preview=self._restore)

    @Slot(object, object, str, bool)
    def finished(self, request, result, message, reload_required=False):
        action = request.action
        if request is self._writing:
            self._writing = None
            if request is not self._pending:
                # The worker may have lost the pad while staging A4. Only
                # now is it safe to tell whether it attempted a mutation.
                if self.loaded and request.uid == self._session.uid:
                    self._session.failed(dispatched=request.dispatched.is_set())
                self.changed.emit()
                self.refreshOnConnect()
                return
        checking = request is self._checking
        job = self._session.finish(request)
        if job is None:
            return
        if checking and action == "poll" and not reload_required and result is not None:
            self.native.status(result)
            return
        if (checking and not reload_required
                and (result is None or result.same_baseline(self._session.baseline))):
            return  # Unchanged background reads must not invalidate open dialogs.
        self._message = message
        if isinstance(result, Snapshot):
            if result.uid != self._session.uid:
                result, reload_required = None, True
                self._message = "Controller changed. Verify the selected profile before continuing."
        if self.loaded and (reload_required or (action == "read" and result is None)):
            # Failed verification never lowers a lock from a previous write.
            self._session.failed(dispatched=request.dispatched.is_set(), conflict=request.mutates,
                                 verification=request.preserve_edits)
            self._session.invalidate()
            self._restore = None
            self._restore_info = ""
        if action == "library-backup":
            self._library.refresh()
        if result is not None and (request.preserve_edits or action in ("verify", "backup", "library-backup")):
            self.native.read(result, preserve=True, verification=request.preserve_edits)
            return
        elif action == "record" and result is not None:
            if not self.gpa6.macros.recorded(request.layer, request.macro_id, result):
                self._message = f"Recording rejected. {self.gpa6.macros.error}"
        elif result is not None and action in ("preview", "library-preview"):
            self._restore = result
            source = result.package.contents.source()
            label = result.package.contents.name if self.restoreProfileOnly else request.filename
            self._restore_info = (f"{label}\nCaptured {source['captured_at']} "
                                  f"from profile {source['slot'] + 1} on {source['uid']}.")
            for issue in result.issues:
                self._restore_info += "\n" + issue.message
            self._message = ""
            if self.restoreProfileOnly:
                self.openRequested.emit()
        elif action == "restore" and result is None:
            # Even a pre-dispatch failure retires this single-use preview.
            self._restore = None
            self._restore_info = ""
        elif result is not None and action in ("profile", "lighting", "setting"):
            # The worker result is a complete readback. A7 must never
            # install a staged lighting palette alongside a mapping edit.
            domains = {"profile": (5, 6), "lighting": (4,), "setting": (1,)}
            self.native.written(result, submitted=job.candidate, written=domains[action])
            return
        elif result is not None and action in ("restore", "read", "switch"):
            destination = {"switch": request.slot, "restore": self._session.slot}.get(action)
            self.native.read(result, revision=job.revision, destination=destination)
            return
        self.changed.emit()

    def _conflict(self):
        self._session.failed(conflict=True)
        self._session.invalidate()
        self._message = (self._message + " The controller settings or active profile changed. "
                         "Your edits have been kept.").strip()

    def nativeConflict(self):
        self._restore = None
        self._restore_info = ""
        self._conflict()
        self.changed.emit()

    def nativeRead(self, observed, decision):
        if decision == Review.REPLACE:
            self._restore = None
            self._restore_info = ""
        if decision != Review.MERGE:
            self.changed.emit()

    @Property(str, notify=changed)
    def mappingIssue(self):
        return self.gpa6.mappingIssue

    @Property(Gpa6ButtonsModel, constant=True)
    def buttons(self):
        return self.gpa6.buttons

    @Property(Gpa6MacrosModel, constant=True)
    def macros(self):
        return self.gpa6.macros

    @Property(Gpa6AnalogModel, constant=True)
    def sticks(self):
        return self.gpa6.sticks

    @Property(Gpa6AnalogModel, constant=True)
    def triggers(self):
        return self.gpa6.triggers

    @Property(Gpa6GyroModel, constant=True)
    def gyro(self):
        return self.gpa6.gyro

    @Property(Gpa6MotionMappingModel, constant=True)
    def tilt(self):
        return self.gpa6.tilt

    @Property(Gpa6MotionMappingModel, constant=True)
    def mouse(self):
        return self.gpa6.mouse

    @Property("QVariantMap", notify=changed)
    def settings(self):
        return self.nativeConfig.settings() if self.loaded else {}

    @Property(Gpa6SettingsModel, constant=True)
    def nativeSettings(self):
        return self._native_settings

    def _settings_view(self):
        baseline = self._session.baseline
        if baseline is None:
            return SettingsView()
        # A local profile draft never supplies the reviewed RAM 1 baseline.
        fields = blocks.global_config(baseline.block(1), baseline.source()["format_versions"][0])
        fields.pop("display_name")
        change = self._pending.setting if self._pending else None
        return SettingsView(baseline.uid, self.editable, fields,
                            {change.name: change.value} if change else {})

    def _submit_setting(self, change):
        self._submit("setting", setting=change)

    def _reject_setting(self, message):
        self._message = message
        self.changed.emit()

    @Slot(str, "QVariant")
    def writeSetting(self, name, value):
        self.nativeSettings.write(name, value)

    @Property("QVariantMap", notify=changed)
    def vibration(self):
        if not self.loaded:
            return {}
        result = {key: self.nativeConfig.vibration(key) for key in ("grips", "left", "right")}
        for side in ("left", "right"):
            curve = result[side]["curve"]
            result[side]["strengthZero"] = not any(y for _, y in (curve["start"], *curve["points"], curve["end"]))
        return result

    @Slot(str, str, "QVariant")
    def setVibration(self, target, key, value):
        if not self.editable:
            return
        try:
            if key == "level":
                candidate = vader5_edit.adjust_strength(self.nativeConfig, self._baseline, target, value)
            else:
                candidate = vader5_edit.edited(self.nativeConfig, {"vibration": {target: {key: value}}})
                vader5_edit.keep_original_layout(candidate, self._baseline)
            if target in ("left", "right") and key == "enabled" and value:
                # Undoing Off before Apply must retain the original binding.
                prior = self._baseline.motors.trigger(target)
                if prior["mode"] == 2:
                    candidate.motors.set_trigger(target, 2, prior["params"])
        except ValueError as exc:
            self._message = str(exc)
            self.changed.emit()
            return
        self.gpa6.nativeConfig = candidate
        self._message = ""
        self.gpa6.refresh()
        self.gpa6.markChanged()

    def _reset_lights(self):
        self._lights.replaceNative(self.nativeConfig.lighting if self.nativeConfig else None)

    def _stage_light(self, blob):
        self.nativeConfig.lighting = blob
        self._message = ""
        self.gpa6.markChanged()

    def _lighting_error(self, message):
        self._message = message
        self.changed.emit()

    @Property(LightingEditor, constant=True)
    def nativeLighting(self):
        return self._lights

    @Property("QStringList", constant=True)
    def lightModes(self):
        return self._lights.effectNames

    @Property("QVariantMap", notify=changed)
    def light(self):
        if not self.loaded:
            return {}
        light = self._lights
        return dict(mode=light.effect, brightness=light.brightness, speed=light.speed,
                    colours=[to_hex(c) for c in light.colours.colours()])

    @Slot(str, int)
    def setLight(self, key, value):
        if key == "mode":
            self._lights.effect = value
        elif key == "brightness":
            self._lights.brightness = value
        elif key == "speed":
            self._lights.speed = value

    @Slot(int, int, str)
    def setColour(self, revision, index, colour):
        if revision == self.revision:
            self._lights.setColour(self._lights.paletteRevision, index, colour)
