# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native button/Shift editor; each edit replaces only one mapping entry."""
from copy import deepcopy

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.codecs.gpa6 import actions, targets, blocks, playback, wire

from .mapping_editor import MappingEditor
from .gpa6_target import TargetFields, BUTTON_LABELS, TARGET_LABELS

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

# The native button table has no Home or LT/RT sources. C/Z are retained by the
# codec but are not physical Apex buttons. They remain available as targets in 1.8/1.9.
SOURCES = [key for key in actions.BUTTONS if key not in ("c", "z")]
ACTIVATOR_LABELS = ["While held", "Single press", "Long press", "Double press",
                    "On press", "On release", "Toggle"]


@QmlElement
class Gpa6ButtonsModel(QObject):
    changed = Signal()

    def __init__(self, profile: MappingEditor, *, sources=None):
        super().__init__(profile)
        self._profile = profile
        self._sources = list(sources) if sources is not None else SOURCES
        self._labels = sources if sources is not None else BUTTON_LABELS
        self._targets = TargetFields(self, profile)
        self.changed.connect(self._targets.fieldsChanged)
        self._layer = 0
        self._source = 0
        self._action = 0
        self._error = ""
        self._cache_generation = -1
        self._cache = {}

    def _config(self):
        package = self._profile.nativeConfig
        return package.mapping if package is not None else None

    def _read(self):
        config = self._config()
        if config is None:
            return dict(layers=[], activators=None, macros=[], timing={})
        key = (self._profile.generation, self._layer, self._source)
        if key != self._cache_generation:
            layers = config.layer_ids()
            try:
                macros = config.macros(layer=self._layer) if self._layer in layers else []
            except wire.ProtocolError:
                macros = []  # Opaque macro bodies do not block button editing.
            self._cache = dict(
                layers=layers,
                activators=config.activators(self._sources[self._source], layer=self._layer)
                    if self._layer in layers else None,
                macros=macros,
                timing=blocks.mapping_header(config.blob))
            self._cache_generation = key
        return self._cache

    def _edit(self, operation):
        config = self._config()
        if config is None:
            return
        try:
            candidate = config.copy()
            operation(candidate)
        except (ValueError, KeyError, wire.ProtocolError) as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        self._profile.setNativeMapping(candidate)

    def refresh(self):
        self._cache_generation = -1
        self._action = max(0, min(self._action, len(self._read()["activators"] or []) - 1))
        self._error = ""
        self.changed.emit()

    def clear(self):
        self._layer = self._source = self._action = 0
        self.refresh()

    @Property(str, notify=changed)
    def error(self):
        return self._error

    @Property("QStringList", notify=changed)
    def layerNames(self):
        return [("Base" if i == 0 else f"Shift {i}") +
                ("" if i in self._read()["layers"] else " (not created)") for i in range(4)]

    @Property(int, notify=changed)
    def layer(self):
        return self._layer

    @layer.setter
    def layer(self, value):
        if value in range(4):
            self._layer, self._action, self._error = value, 0, ""
            self.changed.emit()

    @Property(bool, notify=changed)
    def layerExists(self):
        return self._layer in self._read()["layers"]

    @Slot()
    def createLayer(self):
        self._edit(lambda c: c.ensure_layer(self._layer))

    @Property("QStringList", constant=True)
    def sourceNames(self):
        return [self._labels[key] for key in self._sources]

    @Property(int, notify=changed)
    def source(self):
        return self._source

    @source.setter
    def source(self, value):
        if value in range(len(self._sources)):
            self._source, self._action, self._error = value, 0, ""
            self.changed.emit()

    @Property(str, notify=changed)
    def bindingState(self):
        current = self._read()["activators"]
        if not self.layerExists:
            return "Create this layer before adding mappings."
        if current is None:
            return "No override in this layer."
        if not current:
            return "Empty override: this button has no actions in this layer."
        return f"{len(current)} of 5 actions used."

    @Property(str, notify=changed)
    def playbackWarning(self):
        if not self._targets.playbackLimits:
            return ""
        current = self._read()
        return "\n".join(playback.button_playback_warnings(current["activators"], layer=self._layer,
                                                              macros=current["macros"], rules=self._targets.policy.rules))

    def _editable(self, entry):
        if entry["type"] not in actions.ACTIVATORS:
            return False
        try:
            actions.encode_target(entry["target"])
            return True
        except ValueError:
            return False

    @Property(bool, notify=changed)
    def editable(self):
        return self.layerExists and all(self._editable(a) for a in self._read()["activators"] or [])

    @Property("QStringList", notify=changed)
    def actionNames(self):
        result = []
        for i, entry in enumerate(self._read()["activators"] or []):
            kind = entry["type"]
            label = ACTIVATOR_LABELS[actions.ACTIVATORS.index(kind)] if kind in actions.ACTIVATORS else f"Unknown press {kind}"
            target = entry["target"]
            name = target["type"]
            if name == "btn_gamepad":
                name = self._targets.buttonLabel(target["id"])
            elif name in targets.CATALOG:
                name = TARGET_LABELS.get(name, name)
            else:
                name = "Unknown target " + target.get("hex", "")
            result.append(f"{i + 1}. {label} → {name}")
        return result

    @Property(int, notify=changed)
    def action(self):
        return self._action

    @action.setter
    def action(self, value):
        if value in range(len(self._read()["activators"] or [])):
            self._action = value
            self.changed.emit()

    @Property(TargetFields, constant=True)
    def targetFields(self):
        return self._targets

    def reject_target(self, message):
        self._error = message
        self.changed.emit()

    def target_context(self):
        return self._read()

    def target_entry(self):
        entries = self._read()["activators"] or []
        return entries[self._action] if self._action in range(len(entries)) else None

    def _set_entries(self, entries):
        self._edit(lambda c: self._targets.policy.set_activators(
            c, self._sources[self._source], entries, layer=self._layer))

    @Slot()
    def addAction(self):
        entries = deepcopy(self._read()["activators"] or [])
        if not self.editable or len(entries) >= 5:
            return
        entries.append({"type": "simple", "target": {"type": "btn_gamepad", "id": "a"}})
        self._set_entries(entries)
        # Select only a row that survived the whole-profile validation.
        self.action = len(entries) - 1

    @Slot()
    def removeAction(self):
        if self.editable and self.target_entry() is not None:
            entries = deepcopy(self._read()["activators"])
            del entries[self._action]
            # A zero-action override prevents the entire 1.10 profile from loading.
            self._set_entries(entries if entries or not self._profile.mappingFeaturesAvailable else None)

    @Slot()
    def resetButton(self):
        if self.layerExists and self._read()["activators"] is not None:
            self._set_entries(None)

    def change_target_entry(self, **changes):
        if self.editable and self.target_entry() is not None:
            entries = deepcopy(self._read()["activators"])
            entries[self._action].update(changes)
            self._set_entries(entries)

    @Property("QStringList", constant=True)
    def activatorNames(self):
        return ACTIVATOR_LABELS

    @Property(int, notify=changed)
    def activator(self):
        entry = self.target_entry()
        kind = entry["type"] if entry else None
        return actions.ACTIVATORS.index(kind) if kind in actions.ACTIVATORS else -1

    @activator.setter
    def activator(self, value):
        if value in range(len(actions.ACTIVATORS)):
            self.change_target_entry(type=actions.ACTIVATORS[value])

    @Property("QStringList", notify=changed)
    def targetNames(self):
        return self._targets.targetNames

    @Property(int, notify=changed)
    def target(self):
        return self._targets.target

    @target.setter
    def target(self, value):
        self._targets.target = value

    @Property("QVariantList", notify=changed)
    def fields(self):
        return self._targets.fields

    @Slot(int, result="QVariantMap")
    def field(self, index):
        return self._targets.field(index)

    @Slot(int, int)
    def setField(self, index, value):
        self._targets.setField(index, value)

    @Property(int, notify=changed)
    def longPress(self):
        return self._read()["timing"].get("long_press_ms", 1)

    @longPress.setter
    def longPress(self, value):
        if not self.fixedLongPress:
            self._set_timing(long_ms=value)

    @Property(int, notify=changed)
    def fixedLongPress(self):
        return self._targets.policy.rules.long_press_ms or 0

    @Property(int, notify=changed)
    def doublePress(self):
        return self._read()["timing"].get("double_press_ms", 1)

    @doublePress.setter
    def doublePress(self, value):
        self._set_timing(double_ms=value)

    def _set_timing(self, **values):
        def update(config):
            self._targets.policy.set_timing(config, **values)
        self._edit(update)
