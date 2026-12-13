# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One selected Vader 5 Pro GPA6 controller, always on its active slot."""
from dataclasses import dataclass, field
from threading import Event

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi import gpa6_actions, gpa6_profile, vader5, vader5_backup as backup, vader5_edit
from ..apex6 import LightingConfig, LIGHT_EFFECTS
from .apex6_analog import Apex6AnalogModel
from .apex6_buttons import Apex6ButtonsModel
from .apex6_gyro import Apex6GyroModel
from .apex6_macros import Apex6MacrosModel
from .apex6_motion_mapping import Apex6MotionMappingModel
from .apex6_target import BUTTON_LABELS
from .lighting import from_hex, to_hex
from .vader5_library import VaderLibraryModel

QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1

SOURCES = {k: BUTTON_LABELS[k] for k in gpa6_actions.BUTTONS}
SOURCES.update(m5="M5", m6="M6")


@dataclass(frozen=True)
class VaderRequest:
    """A queued operation owns its copies and can never follow a new selection."""
    action: str
    path: str
    uid: str
    baseline: object = None
    candidate: object = None
    filename: str = ""
    slot: int = -1
    save: bool = False
    preserve_edits: bool = False
    layer: int = 0
    macro_id: int = -1
    stop: Event = field(default_factory=Event)
    cancelled: Event = field(default_factory=Event)


@QmlElement
class Vader5Model(QObject):
    allowNativeDisable = False
    changed = Signal()
    requested = Signal(object)
    openRequested = Signal()
    targetChanged = Signal()

    def __init__(self, devices):
        super().__init__(devices)
        self._devices = devices
        self._target = self._pending = None
        self._baseline = self._restore = self.nativeConfig = None
        self._message = self._restore_info = ""
        self._mapping_issue = ""
        self._profile_only = False
        self._reload_required = False
        self._library = VaderLibraryModel(self)
        self._library.deviceRequested.connect(self._library_request)
        self.generation = 0
        # These are independent views over the common XMUL codec. The Apex
        # profile, its hardware adapter and its actuator model never participate.
        self._buttons = Apex6ButtonsModel(self, sources=SOURCES)
        self._macros = Apex6MacrosModel(self, check_mapping=self._checked_mapping)
        self._sticks = Apex6AnalogModel(self, "stick", prepare_mapping=self._analog_mapping)
        self._triggers = Apex6AnalogModel(self, "trigger", prepare_mapping=self._analog_mapping)
        self._gyro = Apex6GyroModel(self, labels=SOURCES)
        self._tilt = Apex6MotionMappingModel(self, "tilt_stick", labels=SOURCES)
        self._mouse = Apex6MotionMappingModel(self, "stick_mouse", labels=SOURCES)
        devices.relayTargetChanged.connect(self._selection)

    def _selection(self):
        target = self._devices.vader5_target()
        switched = self.loaded and self._devices.pad != "uid:" + self._baseline.source["uid"]
        if target == self._target and not switched:
            return
        self.cancelPending()
        self._target = target
        self._restore = None
        self._restore_info = ""
        if switched or not self.reloadRequired:
            self._message = ""
        # A missing device can return at another node. Keep local edits only
        # for the same selected UUID. All writes still compare the live bytes.
        if switched:
            self._replace(None)
        else:
            self.generation += 1
            self.changed.emit()
        # A receiver-to-cable change can move the same UUID to a different
        # node in one scan, without an intervening offline notification.
        self.targetChanged.emit()

    def cancelPending(self):
        if self._pending:
            # A disconnection can hide a reply after transmission. Never
            # revive the old slot as current on a same-UUID reconnect.
            if self._pending.action == "switch" or self._pending.candidate is not None:
                self._reload_required = True
            self._pending.cancelled.set()
            self._pending.stop.set()
            self._pending = None

    @Property(int, notify=changed)
    def revision(self):
        """Bind file dialogs and confirmations to the view that opened them."""
        return self.generation

    @Property(bool, notify=changed)
    def available(self):
        return self._target is not None

    @Property(bool, notify=changed)
    def busy(self):
        return self._pending is not None

    @Property(bool, notify=changed)
    def loaded(self):
        return self._baseline is not None

    @Property(int, notify=changed)
    def slot(self):
        return self._baseline.cfg_id + 1 if self.loaded and not self.reloadRequired else 0

    @Property(bool, notify=changed)
    def reloadRequired(self):
        return self._reload_required

    @Property(bool, notify=changed)
    def canReload(self):
        return self.available and not self.busy and self._restore is None

    @Property(str, notify=changed)
    def message(self):
        return self._message

    @Property(str, notify=changed)
    def restoreInfo(self):
        return self._restore_info

    @Property(bool, notify=changed)
    def restoreProfileOnly(self):
        return self._restore is not None and self._profile_only

    @Property(bool, notify=changed)
    def profileDirty(self):
        return self.loaded and (self._macros.draftDirty
            or self.nativeConfig.mapping.blob != self._baseline.mapping.blob
            or self.nativeConfig.motors.blob != self._baseline.motors.blob)

    @Property(bool, notify=changed)
    def lightingDirty(self):
        return self.loaded and self.nativeConfig.lighting != self._baseline.lighting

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

    @Slot(int, str)
    def startLive(self, revision, kind):
        if revision != self.revision or not self.editable:
            return
        if kind == "record" and self._macros.canAdd:
            self._submit(kind, layer=self._macros.layer, macro_id=self._macros.nextId)
        elif kind == "vibration":
            self._submit(kind)

    @Slot()
    def stopLive(self):
        if self.liveAction:
            self._pending.stop.set()

    def _submit(self, action, *, candidate=None, **options):
        if not self.available or self.busy or (self.reloadRequired and action != "read"):
            return
        self._message = ""
        self.generation += 1
        self._pending = VaderRequest(action, *self._target,
                                     baseline=self._baseline.copy() if self.loaded else None,
                                     candidate=candidate.copy() if candidate else None, **options)
        self.requested.emit(self._pending)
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
        dirty = self.dirty
        if not (dirty and self.reloadRequired):
            self._submit("read", preserve_edits=dirty)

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
            self.generation += 1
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
            self._submit("restore", candidate=self._restore)

    @Slot(object, object, str, bool)
    def finished(self, request, result, message, reload_required=False):
        if request is not self._pending:
            return
        self._pending = None
        self._message = message
        action = request.action
        if self.loaded and (reload_required or (action == "read" and result is None)):
            # Keep all drafts until a successful, confirmed reload. A failed
            # restore must also leave its preview so Reload remains reachable.
            self._reload_required = True
            self._restore = None
            self._restore_info = ""
        if action == "library-backup":
            self._library.refresh()
        elif action == "record" and result is not None:
            if self._macros.recorded(request.layer, request.macro_id, result):
                self._message = self._macros.validation or "Review the recorded draft and choose Update macro."
            else:
                self._message = f"Recording rejected. {self._macros.error}"
        elif result is not None and action in ("preview", "library-preview"):
            self._profile_only = action == "library-preview"
            self._restore = result
            self._restore_info = message if self._profile_only else (
                f"{request.filename}\nCaptured {result.source['captured_at']} "
                f"from profile {result.cfg_id + 1} on {result.source['uid']}.")
            for warning in vader5.inspect_mapping(result.mapping.blob).get("playback_warnings", ()):
                self._restore_info += "\n" + warning
            self._message = ""
            if self._profile_only:
                self.openRequested.emit()
        elif result is not None and action in ("profile", "lighting", "setting"):
            # A7 only saves RAM. A staged draft in another editor must
            # neither be sent with this change nor disappear on read-back.
            self._baseline = result
            if action == "profile":
                lighting = self.nativeConfig.lighting
                self.nativeConfig = result.copy()
                self.nativeConfig.lighting = lighting
            elif action == "lighting":
                self.nativeConfig.lighting = result.lighting
            else:
                self.nativeConfig.global_data[:] = result.global_data
            self._refresh()
            return
        elif result is not None and action == "read" and request.preserve_edits:
            if not result.matches_snapshot(request.baseline):
                self._reload_required = True
                self._message = "The controller settings or active profile changed. Your edits have been kept."
        elif result is not None and action in ("restore", "read", "switch"):
            self._replace(result)
            return
        self.changed.emit()

    def _replace(self, config):
        self._mapping_issue = ""
        self._reload_required = False
        self._baseline = config
        self._restore = None
        self._restore_info = ""
        self.nativeConfig = config.copy() if config else None
        self._refresh(reset=True)

    def _refresh(self, *, reset=False):
        self.generation += 1
        for editor in (self._buttons, self._macros, self._sticks, self._triggers):
            if reset:
                editor.clear()
            else:
                editor.refresh()
        for editor in (self._gyro, self._mouse, self._tilt):
            editor.refresh()
        self.changed.emit()

    def markChanged(self):
        # A macro draft belongs to this editor until committed or discarded.
        self.generation += 1
        self.changed.emit()

    @property
    def mappingFeaturesAvailable(self):
        return self.loaded

    def mappingFeatureConfig(self):
        config = self.nativeConfig.copy()
        config.upgrade_mapping()
        return config.mapping

    def _analog_mapping(self):
        # New zones use the 1.10 coordinate system. Edit the old layout
        # only when an existing section must be repaired to convert it.
        if gpa6_profile.zone_migration_conflicts(self.nativeConfig.mapping):
            return self.nativeConfig.mapping.copy()
        return self.mappingFeatureConfig()

    @Property(str, notify=changed)
    def mappingIssue(self):
        return self._mapping_issue

    def _checked_mapping(self, mapping, *, staging=False):
        candidate = self.nativeConfig.copy()
        candidate.mapping = mapping
        # A profile with several incompatible sections must be repairable one
        # side/layer at a time. Never send or export an edited old layout.
        conflicts = gpa6_profile.zone_migration_conflicts(self.nativeConfig.mapping) if staging else set()
        if conflicts:
            remaining = gpa6_profile.zone_migration_conflicts(mapping)
            if remaining and remaining < conflicts:
                locations = sorted({f"{side} {control} ({'Shift ' + str(layer) if layer else 'base'})"
                                    for control, side, layer, _ in remaining})
                advice = ("Clear the zones or reset the response curve for "
                          if all(reason == "curve" for *_, reason in remaining) else "Clear the zones for ")
                return candidate, advice + ", ".join(locations) + " before applying."
        candidate.upgrade_mapping()
        try:
            backup.validate(candidate)
        except backup.MappingRefused as exc:
            # A factory layout can have several overrides that won't load
            # together on 1.10. Permit progress one edit at a time, locally.
            # Macro commits and all device writes still require a valid map.
            if not staging or (not conflicts and not exc.is_partial_repair(self.mappingFeatureConfig())):
                raise
            if exc.shortcut_buttons:
                return candidate, ("Before applying, open Buttons and reset or remap "
                                   + ", ".join(exc.shortcut_buttons) + " on the base layer.")
            return candidate, str(exc)
        return candidate, ""

    def setNativeMapping(self, mapping):
        if not self.editable or mapping.blob == self.nativeConfig.mapping.blob:
            return
        try:
            self.nativeConfig, self._mapping_issue = self._checked_mapping(mapping, staging=True)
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

    def _edit(self, changes):
        if not self.editable:
            return
        try:
            if "lighting" in changes:
                # Lighting remains independent during a partial mapping repair.
                self.nativeConfig.lighting = vader5_edit.edited(self._baseline, changes).lighting
            else:
                self.nativeConfig = vader5_edit.edited(self.nativeConfig, changes)
        except ValueError as exc:
            self._message = str(exc)
            self.changed.emit()
            return
        self._message = ""
        self._refresh()

    @Property("QVariantMap", notify=changed)
    def settings(self):
        return self.nativeConfig.settings() if self.loaded else {}

    @Slot(str, "QVariant")
    def writeSetting(self, name, value):
        if not self.editable:
            return
        candidate = self._baseline.copy()
        try:
            candidate.set_setting(name, value)
        except ValueError as exc:
            self._message = str(exc)
            self.changed.emit()
            return
        if candidate.global_data != self._baseline.global_data:
            self._submit("setting", candidate=candidate)

    @Property("QVariantMap", notify=changed)
    def vibration(self):
        if not self.loaded:
            return {}
        return {key: self.nativeConfig.vibration(key) for key in ("grips", "left", "right")}

    @Slot(str, str, "QVariant")
    def setVibration(self, target, key, value):
        self._edit({"vibration": {target: {key: value}}})

    @Property("QStringList", constant=True)
    def lightModes(self):
        return LIGHT_EFFECTS

    @Property("QVariantMap", notify=changed)
    def light(self):
        if not self.loaded:
            return {}
        light = LightingConfig(self.nativeConfig.lighting)
        return dict(mode=light.mode, brightness=light.brightness, speed=light.speed,
                    colours=[to_hex(c) for c in light.colours])

    @Slot(str, int)
    def setLight(self, key, value):
        if not self.editable or key not in ("mode", "brightness", "speed"):
            return
        light = LightingConfig(self.nativeConfig.lighting)
        setattr(light, key, value)
        self._edit({"lighting": light.base()})

    @Slot(int, int, str)
    def setColour(self, revision, index, colour):
        if not self.editable or revision != self.revision:
            return
        light = LightingConfig(self.nativeConfig.lighting)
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
        self._edit({"lighting": light.base()})
