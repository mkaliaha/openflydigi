# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One selected Vader 5 Pro GPA6 controller, always on its active slot."""
from __future__ import annotations

from copy import deepcopy
from ..jobs.requests import VaderRequest

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.application import vader5_edit
from flydigi.domain import vader5
from flydigi.domain.native import RestoreScope, Snapshot
from flydigi.domain.sessions import EditSession, Observation, Recovery, Review
from flydigi.codecs.gpa6 import actions, migration, rules
from flydigi.application.settings import SettingChange
from flydigi.domain.settings import validate_global
from flydigi.codecs.gpa6.lighting import LightingConfig
from .apex6_analog import Apex6AnalogModel
from .apex6_buttons import Apex6ButtonsModel
from .apex6_gyro import Apex6GyroModel
from .apex6_macros import Apex6MacrosModel
from .apex6_motion_mapping import Apex6MotionMappingModel
from .apex6_target import BUTTON_LABELS
from .lighting import LIGHT_EFFECTS, from_hex, to_hex
from .vader5_library import VaderLibraryModel

QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1

SOURCES = {k: BUTTON_LABELS[k] for k in actions.BUTTONS}
SOURCES.update(m5="M5", m6="M6")


@QmlElement
class Vader5Model(QObject):
    allowNativeDisable = False
    changed = Signal()
    requested = Signal(object)
    openRequested = Signal()
    targetChanged = Signal()
    profileReplacing = Signal()

    def __init__(self, devices):
        super().__init__(devices)
        self._devices = devices
        self._session = EditSession()
        self._target = None
        self._foreground = False
        self._writing = None
        self._recording = False
        self._restore = self.nativeConfig = None
        self._lights = {}
        self._message = self._restore_info = ""
        self._mapping_issue = ""
        self._library = VaderLibraryModel(self)
        self._library.deviceRequested.connect(self._library_request)
        # These are independent views over the common XMUL codec. The Apex
        # profile, its hardware adapter and its actuator model never participate.
        self._buttons = Apex6ButtonsModel(self, sources=SOURCES)
        self._macros = Apex6MacrosModel(self, check_mapping=self._checked_mapping)
        self._sticks = Apex6AnalogModel(self, "stick")
        self._triggers = Apex6AnalogModel(self, "trigger")
        self._gyro = Apex6GyroModel(self, sources=SOURCES)
        self._tilt = Apex6MotionMappingModel(self, "tilt_stick", sources=SOURCES)
        self._mouse = Apex6MotionMappingModel(self, "stick_mouse", sources=SOURCES)
        devices.relayTargetChanged.connect(self._selection)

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
        return vader5.Config.thaw(self._session.baseline) if self.loaded else None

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
            self._replace(None)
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
        if not self._message and self._macros.recorded_draft:
            return self._macros.validation or "Review the recorded draft and choose Update macro."
        return self._message

    @Property(str, notify=changed)
    def restoreInfo(self):
        return self._restore_info

    @Property(bool, notify=changed)
    def restoreProfileOnly(self):
        return self._restore is not None and self._restore.package.scope is RestoreScope.VADER_PROFILE

    @Property(bool, notify=changed)
    def profileDirty(self):
        return self.loaded and (self._session.child_dirty
                                or not self._session.dirty_domains.isdisjoint((5, 6)))

    @Property(bool, notify=changed)
    def lightingDirty(self):
        return 4 in self._session.dirty_domains

    @Property(bool, notify=changed)
    def dirty(self):
        return self.profileDirty or self.lightingDirty

    @Property(bool, notify=changed)
    def editable(self):
        return self.canReload and self.loaded and not self.reloadRequired

    @Property(VaderLibraryModel, constant=True)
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
        if kind == "record" and self._macros.canAdd:
            try:
                layer, macro_id = self._macros.recordingTarget()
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
                               candidate=candidate.freeze() if candidate else None, **options)
        submitted = request.preview.plan.wanted if request.preview is not None else request.candidate
        self._session.submit(request, submitted)
        if request.mutates:
            self._writing = request
        self.requested.emit(request)
        self.changed.emit()

    @Slot(int, int)
    def switchSlot(self, revision, slot):
        if revision == self.revision and self.editable and slot in range(1, 5) and slot != self.slot:
            self._submit("switch", slot=slot - 1)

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

    def _observe_native(self, state):
        observation = self._session.observe_native(
            state, mapping_crc=rules.from_info(self._session.baseline.source()).verify_mapping_crc)
        if observation == Observation.AWAY:
            self._away()
        elif observation == Observation.READ:
            # Retire dialogs based on the old slot before starting a guarded
            # foreground read. This request rechecks identity on its own handle.
            self._restore = None
            self._restore_info = ""
            # Cancel gestures while the editor still has focus. Starting
            # the read disables the loader before the new profile arrives.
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
        if revision != self.revision or not self.editable or self._macros.draftDirty or self.mappingIssue:
            return
        if save or self.profileDirty:
            candidate = self.nativeConfig.copy()
            candidate.lighting = self._baseline.lighting
            self._submit("profile", candidate=candidate, save=save)

    @Slot(int, bool)
    def writeLighting(self, revision, save):
        if revision == self.revision and self.editable and (save or self.lightingDirty):
            candidate = self._baseline.copy()
            candidate.lighting = self.nativeConfig.lighting
            self._submit("lighting", candidate=candidate, save=save)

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
            self._observe_native(result)
            return
        if (checking and not reload_required
                and (result is None or result.same_baseline(self._session.baseline))):
            return  # Unchanged background reads must not invalidate open dialogs.
        self._message = message
        if isinstance(result, Snapshot):
            if result.uid != self._session.uid:
                result, reload_required = None, True
                self._message = "Controller changed. Verify the selected profile before continuing."
            else:
                result = vader5.Config.thaw(result)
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
            if self._verified_read(result, preserve=request.preserve_edits):
                return
        elif action == "record" and result is not None:
            if not self._macros.recorded(request.layer, request.macro_id, result):
                self._message = f"Recording rejected. {self._macros.error}"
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
            if result.cfg_id != self._session.slot:
                self._conflict()
            else:
                domains = {"profile": (5, 6), "lighting": (4,), "setting": (1,)}
                self._merge(result.freeze(), submitted=job.candidate, written=domains[action])
                return
        elif result is not None and action in ("restore", "read", "switch"):
            if (job.revision != self.generation
                    or (action == "switch" and result.cfg_id != request.slot)
                    or (action == "restore" and result.cfg_id != self._session.slot)):
                self._restore = None
                self._restore_info = ""
                self._conflict()
            else:
                self._replace(result)
                return
        self.changed.emit()

    def _conflict(self):
        self._session.failed(conflict=True)
        self._session.invalidate()
        self._message = (self._message + " The controller settings or active profile changed. "
                         "Your edits have been kept.").strip()

    def _verified_read(self, result, *, preserve):
        """A1 never reaches here unless a complete read was also obtained."""
        observed = result.freeze()
        review = self._session.review_external(observed, verification=preserve)
        if review == Review.AWAY:
            self._away(self._message)
            return True
        if review == Review.CONFLICT:
            self._conflict()
        elif review == Review.REPLACE:
            self._replace(result)
            return True
        elif review == Review.MERGE:
            self._merge(observed)
            return True
        return False

    def _merge(self, observed, *, submitted=None, written=()):
        merge = self._session.verified_native(observed, submitted=submitted, written=written)
        self.nativeConfig = vader5.Config.thaw(merge.draft)
        if merge.conflicting:
            self._conflict()
        if 5 in merge.replaced:
            self._discard_motion_drafts()
        if 4 in merge.replaced:
            self._reset_lights()
        self._refresh()

    def _replace(self, config):
        self.profileReplacing.emit()
        self._discard_motion_drafts()
        self._mapping_issue = ""
        if config is not None:
            self._session.opened(config.freeze(), config.cfg_id, config.cfg_id)
            self._session.active = config.cfg_id
        self._restore = None
        self._restore_info = ""
        self.nativeConfig = config.copy() if config else None
        self._reset_lights()
        self._refresh(reset=True)

    def _discard_motion_drafts(self):
        self._tilt.discardDraft()
        self._mouse.discardDraft()

    def _refresh(self, *, reset=False):
        self._session.invalidate()
        for editor in (self._buttons, self._macros, self._sticks, self._triggers):
            if reset:
                editor.clear()
            else:
                editor.refresh()
        for editor in (self._gyro, self._mouse, self._tilt):
            editor.refresh()
        self.markChanged()

    def markChanged(self):
        # A macro draft belongs to this editor until committed or discarded.
        self._session.edited(self.nativeConfig.freeze() if self.nativeConfig else None,
                             child_dirty=self.loaded and self._macros.draftDirty)
        self.changed.emit()

    @property
    def mappingFeaturesAvailable(self):
        return self.loaded

    def mappingFeatureConfig(self):
        config = self.nativeConfig.copy()
        config.upgrade_mapping()
        return config.mapping

    @Property(str, notify=changed)
    def mappingIssue(self):
        return self._mapping_issue

    def _checked_mapping(self, mapping):
        candidate = self.nativeConfig.copy()
        candidate.mapping = mapping
        # A profile with several incompatible sections must be repairable one
        # side/layer at a time. Never send or export an edited old layout.
        conflicts = migration.zone_migration_conflicts(self.nativeConfig.mapping)
        if conflicts:
            remaining = migration.zone_migration_conflicts(mapping)
            if remaining and remaining < conflicts:
                locations = sorted({f"{side} {control} ({'Shift ' + str(layer) if layer else 'base'})"
                                    for control, side, layer, _ in remaining})
                advice = ("Clear the zones or reset the response curve for "
                          if all(reason == "curve" for *_, reason in remaining) else "Clear the zones for ")
                return candidate, advice + ", ".join(locations) + " before applying."
        candidate.upgrade_mapping()
        try:
            vader5.validate(candidate)
        except vader5.MappingRefused as exc:
            # A factory layout can have several overrides that won't load
            # together on 1.10. Permit progress one edit at a time, locally.
            # This includes Update macro. Device writes still need a valid map.
            if not conflicts and not exc.is_partial_repair(self.mappingFeatureConfig()):
                raise
            if exc.shortcut_buttons:
                return candidate, ("Before applying, open Buttons and reset or remap "
                                   + ", ".join(exc.shortcut_buttons) + " on the base layer.")
            return candidate, str(exc)
        vader5_edit.keep_original_layout(candidate, self._baseline)
        return candidate, ""

    def setNativeMapping(self, mapping):
        if not self.editable or mapping.blob == self.nativeConfig.mapping.blob:
            return
        try:
            self.nativeConfig, self._mapping_issue = self._checked_mapping(mapping)
        except ValueError as exc:
            self._message = str(exc)
            self._refresh()
            return
        self._message = ""
        self._refresh()

    @Property(Apex6ButtonsModel, constant=True)
    def buttons(self):
        return self._buttons

    @Property(Apex6MacrosModel, constant=True)
    def macros(self):
        return self._macros

    @Property(Apex6AnalogModel, constant=True)
    def sticks(self):
        return self._sticks

    @Property(Apex6AnalogModel, constant=True)
    def triggers(self):
        return self._triggers

    @Property(Apex6GyroModel, constant=True)
    def gyro(self):
        return self._gyro

    @Property(Apex6MotionMappingModel, constant=True)
    def tilt(self):
        return self._tilt

    @Property(Apex6MotionMappingModel, constant=True)
    def mouse(self):
        return self._mouse

    @Property("QVariantMap", notify=changed)
    def settings(self):
        return self.nativeConfig.settings() if self.loaded else {}

    @Slot(str, "QVariant")
    def writeSetting(self, name, value):
        if not self.editable:
            return
        try:
            validate_global(name, value)
        except ValueError as exc:
            self._message = str(exc)
            self.changed.emit()
            return
        if self._baseline.settings()[name] != value:
            self._submit("setting", setting=SettingChange(self._target[1], name, value))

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
        self.nativeConfig = candidate
        self._message = ""
        self._refresh()

    def _reset_lights(self):
        self._lights.clear()
        if self.nativeConfig:
            self._light = LightingConfig(self.nativeConfig.lighting)
            self._lights[self._light.mode] = self._light

    def _stage_light(self, light):
        # Only the active mode goes on the wire. Retain the other drafts
        # until lighting is applied or the profile is explicitly replaced.
        try:
            self.nativeConfig.lighting = vader5_edit.edited(self._baseline, {"lighting": light.base()}).lighting
        except ValueError as exc:
            self._message = str(exc)
            self.changed.emit()
            return
        self._light = self._lights[light.mode] = light
        self._message = ""
        self._refresh()

    @Property("QStringList", constant=True)
    def lightModes(self):
        return LIGHT_EFFECTS

    @Property("QVariantMap", notify=changed)
    def light(self):
        if not self.loaded:
            return {}
        light = self._light
        return dict(mode=light.mode, brightness=light.brightness, speed=light.speed,
                    colours=[to_hex(c) for c in light.colours])

    @Slot(str, int)
    def setLight(self, key, value):
        if not self.editable or key not in ("mode", "brightness", "speed"):
            return
        light = deepcopy(self._lights.get(value, self._light) if key == "mode" else self._light)
        setattr(light, key, value)
        if light.mode == 1:
            light.colours = light.colours[:1]
        self._stage_light(light)

    @Slot(int, int, str)
    def setColour(self, revision, index, colour):
        if not self.editable or revision != self.revision:
            return
        light = deepcopy(self._light)
        if light.mode not in (1, 2, 3) or index not in range(len(light.colours) + 1):
            return
        if not colour:
            if len(light.colours) <= 1 or index == len(light.colours):
                return
            del light.colours[index]
        elif index == len(light.colours):
            if light.mode == 1 or index == 8:
                return
            light.colours.append(from_hex(colour))
        else:
            light.colours[index] = from_hex(colour)
        self._stage_light(light)
