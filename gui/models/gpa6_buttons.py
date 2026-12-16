# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""GPA6 button/Shift editor; each edit replaces only one mapping entry."""
from copy import deepcopy

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.codecs.gpa6 import actions, targets, blocks, playback, wire

from .mapping_editor import MappingEditor
from .gpa6_target import TargetFields, BUTTON_LABELS, TARGET_LABELS

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

# The GPA6 button table has no Home or LT/RT sources. C/Z are retained by the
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
        package = self._profile.gpa6Config
        return package.mapping if package is not None else None

    def _read(self):
        config = self._config()
        if config is None:
            return dict(layers=[], overrides={}, macros=[], timing={})
        key = (self._profile.generation, self._layer)
        if key != self._cache_generation:
            layers = config.layer_ids()
            try:
                macros = config.macros(layer=self._layer) if self._layer in layers else []
            except wire.ProtocolError:
                macros = []  # Opaque macro bodies do not block button editing.
            self._cache = dict(
                layers=layers,
                overrides=config.button_overrides(layer=self._layer) if self._layer in layers else {},
                macros=macros,
                timing=blocks.mapping_header(config.blob))
            self._cache_generation = key
        return self._cache

    def _activators(self):
        return self._read()["overrides"].get(self._sources[self._source])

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
        self._profile.setGpa6Mapping(candidate)

    def refresh(self):
        self._cache_generation = -1
        self._action = max(0, min(self._action, len(self._activators() or []) - 1))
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

    @Property(str, notify=changed)
    def overrideSummary(self):
        overrides = self._read()["overrides"]
        names = [self._labels[key] for key in self._sources if key in overrides]
        if not names:
            return ""
        count = "1 override" if len(names) == 1 else f"{len(names)} overrides"
        return count + " · " + ", ".join(names)

    @Property("QStringList", notify=changed)
    def sourceLabels(self):
        overrides = self._read()["overrides"]
        return [self._source_label(self._labels[key], overrides.get(key)) for key in self._sources]

    def _source_label(self, label, entries):
        if entries is None:
            return label
        if not entries:
            return f"{label} → No actions"
        if not all(self._editable(entry) for entry in entries):
            return f"{label} → Unsupported action"
        if len(entries) > 1:
            return f"{label} → {len(entries)} actions"
        entry = entries[0]
        if entry["type"] != "simple":
            label += " · " + ACTIVATOR_LABELS[actions.ACTIVATORS.index(entry["type"])]
        return f"{label} → {self._target_label(entry['target'])}"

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
        current = self._activators()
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
        return "\n".join(playback.button_playback_warnings(self._activators(), layer=self._layer,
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
        return self.layerExists and all(self._editable(a) for a in self._activators() or [])

    def _target_label(self, target):
        name = target["type"]
        if name == "btn_gamepad":
            return self._targets.buttonLabel(target["id"])
        if name == "turbo_gamepad":
            return "Turbo " + self._targets.buttonLabel(target["button_id"])
        if name in ("layer_hold", "layer_toggle"):
            return f"{TARGET_LABELS[name]} {target['layer_id']}"
        if name == "macro":
            return f"Macro {target['macro_id']}"
        if name in targets.CATALOG:
            return TARGET_LABELS.get(name, name)
        return "Unknown target " + target.get("hex", "")

    @Property("QStringList", notify=changed)
    def actionNames(self):
        result = []
        for i, entry in enumerate(self._activators() or []):
            kind = entry["type"]
            label = ACTIVATOR_LABELS[actions.ACTIVATORS.index(kind)] if kind in actions.ACTIVATORS else f"Unknown press {kind}"
            result.append(f"{i + 1}. {label} → {self._target_label(entry['target'])}")
        return result

    @Property(int, notify=changed)
    def action(self):
        return self._action

    @action.setter
    def action(self, value):
        if value in range(len(self._activators() or [])):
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
        entries = self._activators() or []
        return entries[self._action] if self._action in range(len(entries)) else None

    def _set_entries(self, entries):
        self._edit(lambda c: self._targets.policy.set_activators(
            c, self._sources[self._source], entries, layer=self._layer))

    @Slot()
    def addAction(self):
        entries = deepcopy(self._activators() or [])
        if not self.editable or len(entries) >= 5:
            return
        entries.append({"type": "simple", "target": {"type": "btn_gamepad", "id": "a"}})
        self._set_entries(entries)
        # Select only a row that survived the whole-profile validation.
        self.action = len(entries) - 1

    @Slot()
    def removeAction(self):
        if self.editable and self.target_entry() is not None:
            entries = self._targets.policy.without_activator(
                self._activators(), self._action, v110=self._profile.mappingFeaturesAvailable)
            self._set_entries(entries)

    @Slot()
    def resetButton(self):
        if self.layerExists and self._activators() is not None:
            self._set_entries(None)

    def change_target_entry(self, **changes):
        if self.editable and self.target_entry() is not None:
            entries = deepcopy(self._activators())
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
