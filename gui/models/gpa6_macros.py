# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""GPA6 macro definitions, with a draft for editing whole valid timelines."""
from copy import deepcopy

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.codecs.gpa6 import actions, targets, blocks, macros, playback, wire
from .mapping_editor import MappingEditor
from .gpa6_target import TargetFields, TARGET_LABELS, FIELD_LABELS

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

MODE_NAMES = ["Once on press", "Loop while held · stop immediately",
              "Loop while held · finish the sequence", "Hold outputs while pressed"]


@QmlElement
class Gpa6MacrosModel(QObject):
    changed = Signal()

    def __init__(self, profile: MappingEditor, *, check_mapping=None):
        super().__init__(profile)
        self._profile = profile
        self._targets = TargetFields(self, profile, macro=True)
        self.changed.connect(self._targets.fieldsChanged)
        self._check_mapping = check_mapping
        self._layer = 0
        self._id = -1
        self._preferred_id = None
        self._step = 0
        self._draft = self._baseline = None
        self._recorded = False
        self._error = self._validation = ""
        self._cache_key = None
        self._cache = {}

    def _config(self):
        package = self._profile.gpa6Config
        return package.mapping if package is not None else None

    def _read(self):
        key = (self._profile.generation, self._layer)
        if key != self._cache_key:
            config = self._config()
            result = dict(layers=[], macros=[], issue="", names=False)
            if config is not None:
                try:
                    result["layers"] = config.layer_ids()
                    result["names"] = blocks.mapping_header(config.blob)["version"] in ("1.9", "1.10")
                    if self._layer in result["layers"]:
                        result["macros"] = config.macros(layer=self._layer)
                except (ValueError, wire.ProtocolError) as exc:
                    result["issue"] = str(exc)
            self._cache, self._cache_key = result, key
        return self._cache

    def _selected(self):
        return next((m for m in self._read()["macros"] if m["macro_id"] == self._id), None)

    def _sync(self):
        entries = self._read()["macros"]
        if any(m["macro_id"] == self._preferred_id for m in entries):
            self._preferred_id = None
        if self._selected() is None:
            self._id = entries[0]["macro_id"] if entries else -1
        self._baseline = deepcopy(self._selected())
        self._draft = deepcopy(self._baseline)
        self._step = max(0, min(self._step, self.stepCount - 1))

    def refresh(self):
        self._cache_key = None
        if not self.draftDirty:
            self._sync()
        self._notify()

    def clear(self):
        self._layer, self._id, self._step = 0, -1, 0
        self._preferred_id = None
        self._draft = self._baseline = None
        self._error = ""
        self.refresh()

    def _candidate(self):
        config = self._config()
        if config is None or self._draft is None:
            raise ValueError("Select a macro first.")
        if self._read()["issue"]:
            raise ValueError(self._read()["issue"])
        if self._selected() != self._baseline:
            raise ValueError("This definition changed. Discard the draft and reopen it before editing.")
        changes = {k: v for k, v in self._draft.items()
                   if k != "macro_id" and (self._baseline is None or v != self._baseline[k])}
        if "type" in changes:
            changes["macro_type"] = changes.pop("type")
        if "name" in changes:
            changes["name"] = changes["name"] or ""
        # A factory layout may predate names even when the writable profile
        # supports them. Prepare that layout on a copy only for a named draft.
        candidate = (self._profile.mappingFeatureConfig()
                     if changes.get("name") and not self._read()["names"] else config.copy())
        self._targets.policy.set_macro(candidate, self._id, layer=self._layer, **changes)
        # A model-specific migration can fail even on a valid timeline.
        # Keep the draft intact until the whole candidate passes preflight.
        if self._check_mapping and candidate.blob != config.blob:
            self._check_mapping(candidate)
        return candidate

    def _notify(self):
        self._validation = ""
        if self.draftDirty:
            try:
                self._candidate()
            except (ValueError, KeyError, wire.ProtocolError) as exc:
                self._validation = str(exc)
        self.changed.emit()

    def _changed_draft(self):
        self._error = ""
        self._notify()
        self._profile.markChanged()

    def _may_leave(self):
        if self.draftDirty:
            self._error = "Update this macro or discard its draft before selecting another definition or layer."
            self.changed.emit()
            return False
        return True

    def _edit(self, operation, *, select_id=None):
        config = self._config()
        if config is None or not self._may_leave():
            return
        try:
            candidate = config.copy()
            operation(candidate)
        except (ValueError, KeyError, wire.ProtocolError) as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        self._error = ""
        self._profile.setGpa6Mapping(candidate)
        if select_id is not None:
            # The parent can refuse an otherwise valid definition during
            # migration. In that case keep both the current macro and step.
            self.current = next((i for i, item in enumerate(self._read()["macros"])
                                 if item["macro_id"] == select_id), -1)

    @Property(str, notify=changed)
    def error(self):
        return self._error

    @Property(str, notify=changed)
    def readIssue(self):
        return self._read()["issue"]

    @Property(str, notify=changed)
    def validation(self):
        return self._validation

    @Property(str, notify=changed)
    def playbackWarning(self):
        return self._playback_warning(self._draft)

    def _playback_warning(self, macro):
        if macro is None or not self._targets.playbackLimits:
            return ""
        warnings = playback.macro_playback_warnings(macro["steps"], mode=macro["type"])
        if self.layerExists:
            warnings.extend(playback.macro_binding_warnings(self._config(), macro, layer=self._layer,
                                                            rules=self._targets.policy.rules))
        return "\n".join(warnings)

    @Property(bool, notify=changed)
    def draftDirty(self):
        return self._draft != self._baseline

    @property
    def recorded_draft(self):
        return self.newDraft and self._recorded

    @Property(bool, notify=changed)
    def newDraft(self):
        return self._draft is not None and self._baseline is None

    @Property(bool, notify=changed)
    def recordingFull(self):
        return self.recorded_draft and self.stepCount == macros.LIMITS.steps

    @Property(bool, notify=changed)
    def canCommit(self):
        return self.draftDirty and not self._validation

    @Slot()
    def commit(self):
        if not self.draftDirty:
            return
        try:
            candidate = self._candidate()
        except (ValueError, KeyError, wire.ProtocolError) as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        # A step edited back to its original key may use an equivalent
        # target dictionary. A byte-identical update won't refresh the profile.
        if candidate.blob == self._config().blob:
            self.discard()
            return
        self._draft = self._baseline = None
        self._error = ""
        self._profile.setGpa6Mapping(candidate)

    @Slot()
    def discard(self):
        self._sync()
        self._changed_draft()

    @Property("QStringList", notify=changed)
    def layerNames(self):
        return [("Base" if i == 0 else f"Shift {i}") +
                ("" if i in self._read()["layers"] else " (not created)") for i in range(4)]

    @Property(int, notify=changed)
    def layer(self):
        return self._layer

    @layer.setter
    def layer(self, value):
        if value in range(4) and value != self._layer and self._may_leave():
            self._layer, self._id, self._step, self._error = value, -1, 0, ""
            self._preferred_id = None
            self.refresh()

    @Property(bool, notify=changed)
    def layerExists(self):
        return self._layer in self._read()["layers"]

    @Slot()
    def createLayer(self):
        self._edit(lambda c: c.ensure_layer(self._layer))

    @Property("QStringList", notify=changed)
    def macroNames(self):
        names = [f"{m['macro_id']} · {m['name'] or 'Unnamed macro'}" for m in self._read()["macros"]]
        if self.newDraft:
            names.append(f"{self._id} · " + ("Recorded draft" if self._recorded else "New macro"))
        return names

    @Property("QVariantList", notify=changed)
    def macroRows(self):
        """Show the whole layer without selecting each definition in turn."""
        entries = list(self._read()["macros"])
        if self.newDraft:
            entries.append(self._draft)
        rows = []
        for entry in entries:
            pending = self.draftDirty and entry["macro_id"] == self._id
            macro = self._draft if pending else entry
            steps = macro["steps"]
            duration = sum(s["delay"] for s in steps)
            editable = self._supported(entry)
            mode = MODE_NAMES[macros.MODES.index(macro["type"])] if editable else "Read-only steps"
            count = "1 step" if len(steps) == 1 else f"{len(steps)} steps"
            rows.append(dict(macroId=entry["macro_id"], name=macro["name"] or "Unnamed macro",
                             summary=f"{mode} · {count} · {duration} ms", editable=editable,
                             pending=pending, warning=self._playback_warning(macro)))
        return rows

    @Property(int, notify=changed)
    def current(self):
        if self.newDraft:
            return len(self._read()["macros"])
        return next((i for i, m in enumerate(self._read()["macros"]) if m["macro_id"] == self._id), -1)

    @current.setter
    def current(self, value):
        entries = self._read()["macros"]
        if value in range(len(entries)) and value != self.current and self._may_leave():
            self._id, self._step, self._error = entries[value]["macro_id"], 0, ""
            self._sync()
            self._notify()

    @Property(int, notify=changed)
    def macroId(self):
        return self._id

    @Property(int, notify=changed)
    def nextId(self):
        used = {m["macro_id"] for m in self._read()["macros"]}
        return next((i for i in range(256) if i not in used), -1)

    @Property(int, notify=changed)
    def newId(self):
        """Track the next free ID until the user chooses one for this layer."""
        return self.nextId if self._preferred_id is None else self._preferred_id

    @newId.setter
    def newId(self, value):
        if value in range(256) and value != self.newId:
            self._preferred_id = value
            self.changed.emit()

    @Property(bool, notify=changed)
    def canAdd(self):
        return (self.layerExists and not self.readIssue and not self.draftDirty
                and len(self._read()["macros"]) < macros.LIMITS.slots)

    def recordingTarget(self):
        """Freeze the ID shown in the shared editor before opening the gamepad."""
        if not self.canAdd:
            raise ValueError("Choose a layer with room for a new macro.")
        if any(m["macro_id"] == self.newId for m in self._read()["macros"]):
            raise ValueError("That macro ID is already used in this layer. Choose a free ID before recording.")
        return self.layer, self.newId

    def recorded(self, layer, macro_id, steps):
        """Open a validated capture as an unbound draft in its original layer."""
        if steps is None:
            return False
        return self._start_draft(layer, macro_id, steps, recorded=True)

    def _insert(self, config, macro_id, **kwargs):
        if config.macro(macro_id, layer=self._layer) is not None:
            raise ValueError("That macro ID is already used in this layer.")
        self._targets.policy.set_macro(config, macro_id, layer=self._layer, **kwargs)

    def _start_draft(self, layer, macro_id, steps, *, recorded):
        try:
            if not steps:
                raise ValueError("Nothing was recorded from the selected controller.")
            if self._layer != layer or not self.canAdd:
                raise ValueError("The macro layer or draft changed during recording.")
            config = self._config().copy()
            self._insert(config, macro_id, steps=steps)
            # Keep the current row on a refused addition. A recording must
            # stay available for correction after capture.
            if not recorded and self._check_mapping:
                self._check_mapping(config)
            draft = config.macro(macro_id, layer=layer)
        except (ValueError, KeyError, wire.ProtocolError) as exc:
            self._error = str(exc)
            self.changed.emit()
            return False
        self._id, self._step = macro_id, 0
        self._baseline, self._draft = None, draft
        self._recorded = recorded
        self._changed_draft()
        return True

    @staticmethod
    def _tap():
        return [dict(delay=0, event=1, key="a"), dict(delay=50, event=0, key="a")]

    @Slot(int, result=bool)
    def beginCreate(self, macro_id):
        """Keep the starter tap out of the profile until Update macro."""
        if not self.canAdd:
            return False
        return self._start_draft(self._layer, macro_id, self._tap(), recorded=False)

    @Slot(int)
    def create(self, macro_id):
        if self.canAdd:
            self._edit(lambda c: self._insert(c, macro_id, steps=self._tap()), select_id=macro_id)

    @Slot(int)
    def duplicate(self, macro_id):
        if not self.canAdd or self._draft is None or not self.editable:
            return
        self._edit(lambda c: self._insert(c, macro_id, copy_of=self._id), select_id=macro_id)

    @Slot()
    def remove(self):
        if self._selected() is not None:
            self._edit(lambda c: c.clear_macro(self._id, layer=self._layer))

    @Property(bool, notify=changed)
    def namesSupported(self):
        return self._read()["names"] or (self.newDraft and self._profile.mappingFeaturesAvailable)

    @Property(str, notify=changed)
    def name(self):
        return (self._draft["name"] or "") if self._draft else ""

    @name.setter
    def name(self, value):
        if self._draft is not None and self.namesSupported and value != self.name:
            self._draft["name"] = value or None
            self._changed_draft()

    @Property("QStringList", constant=True)
    def modeNames(self):
        return MODE_NAMES

    @Property(int, notify=changed)
    def mode(self):
        value = self._draft["type"] if self._draft else None
        return macros.MODES.index(value) if value in macros.MODES else -1

    @mode.setter
    def mode(self, value):
        if self.editable and value in range(len(macros.MODES)):
            self._draft["type"] = macros.MODES[value]
            self._changed_draft()

    @Property(int, notify=changed)
    def interval(self):
        return self._draft["interval"] if self._draft else 0

    @interval.setter
    def interval(self, value):
        if self._draft is not None:
            self._draft["interval"] = value
            self._changed_draft()

    @Property(bool, notify=changed)
    def editable(self):
        # Check support, not timeline balance: an intermediate draft can have
        # unmatched presses while its partner step is being edited.
        return self.newDraft or (self._baseline is not None and self._supported(self._baseline))

    @staticmethod
    def _supported(macro):
        if macro["type"] not in macros.MODES:
            return False
        try:
            for step in macro["steps"]:
                target = actions.decode_target(actions.encode_target(macros.step_target(step)))
                if target["type"] not in macros.TARGET_TYPES:
                    return False
                macros.integer(step["delay"], 65535, "delay")
            return len(macro["steps"]) <= macros.LIMITS.steps
        except ValueError:
            return False

    @Property(str, notify=changed)
    def storedMode(self):
        return str(self._draft["type"]) if self._draft else ""

    @Property("QVariantList", notify=changed)
    def stepRows(self):
        result = []
        for step in self._draft["steps"] if self._draft else []:
            event = {1: "Press", 0: "Release"}.get(step["event"], str(step["event"]))
            if "key" in step or step["target"]["type"] == "btn_gamepad":
                key = step["key"] if "key" in step else step["target"]["id"]
                target = self._targets.buttonLabel(macros.KEY_ALIASES.get(key, key))
            elif step["target"]["type"] == "btn_keyboard":
                target = self._targets.targetLabel(step["target"])
            else:
                value = step["target"]
                kind = value["type"]
                label = (TARGET_LABELS.get(kind, kind)
                         if kind in targets.CATALOG else "Unknown output")
                fields = ", ".join(f"{FIELD_LABELS.get(k, k)}: {self._targets.buttonLabel(v)}"
                                   for k, v in value.items() if k != "type")
                target = f"{label} ({fields})"
            result.append(dict(delay=step["delay"], event=event, target=target))
        return result

    @Property("QStringList", notify=changed)
    def stepNames(self):
        return [f"{i}. +{s['delay']} ms · {s['event']} · {s['target']}"
                for i, s in enumerate(self.stepRows, 1)]

    @Property(int, notify=changed)
    def stepCount(self):
        return len(self._draft["steps"]) if self._draft else 0

    @Property(int, notify=changed)
    def duration(self):
        return sum(s["delay"] for s in self._draft["steps"]) if self._draft else 0

    @Property(int, notify=changed)
    def step(self):
        return self._step

    @step.setter
    def step(self, value):
        if value in range(self.stepCount):
            self._step = value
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
        if self._draft is None or self._step not in range(self.stepCount):
            return None
        step = self._draft["steps"][self._step]
        target = step.get("target")
        if target is None:
            target = actions.decode_target(actions.encode_target(
                macros.KEY_ALIASES.get(step["key"], step["key"])))
        return dict(step, target=target)

    def change_target_entry(self, **changes):
        if not self.editable or self.target_entry() is None:
            return
        step = self._draft["steps"][self._step]
        if "target" in changes:
            step.pop("key", None)
        step.update(changes)
        self._changed_draft()

    @Property(int, notify=changed)
    def delay(self):
        entry = self.target_entry()
        return entry["delay"] if entry else 0

    @delay.setter
    def delay(self, value):
        self.change_target_entry(delay=value)

    @Property(int, notify=changed)
    def stepEvent(self):
        entry = self.target_entry()
        return {1: 0, 0: 1}.get(entry["event"], -1) if entry else -1

    @stepEvent.setter
    def stepEvent(self, value):
        if value in (0, 1):
            self.change_target_entry(event=1 - value)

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

    @Slot(int, int)
    def setField(self, index, value):
        self._targets.setField(index, value)

    @Slot()
    def addStep(self):
        if self.editable and self.stepCount < macros.LIMITS.steps:
            self._draft["steps"].append(dict(delay=0, event=1, key="a"))
            self._step = self.stepCount - 1
            self._changed_draft()

    @Slot()
    def removeStep(self):
        if self.editable and self._step in range(self.stepCount):
            del self._draft["steps"][self._step]
            self._step = max(0, min(self._step, self.stepCount - 1))
            self._changed_draft()

    @Slot(int)
    def moveStep(self, delta):
        other = self._step + delta
        if self.editable and delta in (-1, 1) and other in range(self.stepCount):
            steps = self._draft["steps"]
            steps[self._step], steps[other] = steps[other], steps[self._step]
            self._step = other
            self._changed_draft()
