# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared native output fields for button actions, analog zones and macro steps."""
from copy import deepcopy

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

from flydigi.codecs.gpa6 import actions, edits, rules, targets
from flydigi.domain import controls

from .mapping_editor import MappingEditor, TargetEditor

QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1

BUTTON_LABELS = {
    "a": "A", "b": "B", "x": "X", "y": "Y", "lb": "Left bumper",
    "rb": "Right bumper", "back": "Select", "start": "Start",
    "ls": "Left stick click", "rs": "Right stick click", "up": "Up",
    "down": "Down", "left": "Left", "right": "Right", "c": "C", "z": "Z",
    "m1": "M1", "m2": "M2", "m3": "M3", "m4": "M4", "m5": "LM", "m6": "RM",
    "none": "Disabled",
}
TARGET_LABELS = {
    "btn_gamepad": "Gamepad button", "btn_keyboard": "Keyboard key",
    "btn_mouse": "Mouse button", "btn_consumer": "Consumer key",
    "turbo_gamepad": "Turbo button", "layer_hold": "Hold Shift layer",
    "layer_toggle": "Toggle Shift layer", "macro": "Macro",
    "simulate_mouse_move": "Move mouse", "simulate_mouse_wheel": "Mouse wheel",
    "simulate_joystick_left": "Left stick", "simulate_joystick_right": "Right stick",
    "simulate_linear_left": "Left trigger", "simulate_linear_right": "Right trigger",
    "simulate_moto": "Vibration",
}
FIELD_LABELS = {
    "id": "Button", "button_id": "Button", "key_id": "Keyboard usage ID",
    "modifier": "Modifier mask", "mouse_id": "Mouse button ID",
    "consumer_id": "Consumer key ID", "turbo_interval_10ms": "Turbo interval (ms)",
    "layer_id": "Layer", "macro_id": "Macro", "delta_x": "Horizontal movement",
    "delta_y": "Vertical movement", "delta_wheel": "Wheel movement",
    "axis_x": "Horizontal position", "axis_y": "Vertical position",
    "linear_value": "Trigger position", "motor_value_left": "Left vibration",
    "motor_value_right": "Right vibration",
}


@QmlElement
@QmlUncreatable("Provided by a mapping editor")
class TargetFields(QObject):
    """One typed field model shared by buttons, zones and macro steps."""

    fieldsChanged = Signal()

    def __init__(self, editor: TargetEditor, profile: MappingEditor, *, zone=False, macro=False):
        super().__init__(editor)
        self._profile = profile
        self._editor = editor
        self._zone = zone
        self._macro = macro

    @property
    def _v110(self):
        return self._profile.mappingFeaturesAvailable

    @property
    def policy(self):
        package = self._profile.nativeConfig
        build = rules.from_info(package.source) if package is not None else rules.APEX
        return edits.EditPolicy(build, edits.Mode.DRAFT)

    @property
    def playbackLimits(self):
        return self.policy.rules.measured

    def buttonLabel(self, value):
        if value in ("m5", "m6") and self.policy.rules.loader is rules.Loader.VADER:
            return value.upper()
        return BUTTON_LABELS.get(value, str(value))

    @property
    def _types(self):
        return self.policy.target_types(zone=self._zone, macro=self._macro, v110=self._v110)

    @property
    def targetNames(self):
        return [TARGET_LABELS.get(t, t) for t in self._types]

    @property
    def target(self):
        entry = self._editor.target_entry()
        name = entry["target"]["type"] if entry else None
        return self._types.index(name) if name in self._types else -1

    @target.setter
    def target(self, value):
        if value not in range(len(self._types)) or value == self.target:
            return
        name = self._types[value]
        entry = self._editor.target_entry() or {}
        target = dict(type=name)
        for field, low, _ in targets.CATALOG[name].fields:
            target[field] = max(0, low)
        if name == "btn_keyboard" and self.playbackLimits:
            target["key_id"] = 4  # HID usage A, instead of an empty keystroke.
        if name in ("simulate_linear_left", "simulate_linear_right"):
            # Match the recorder's trigger Press. Zero cancels physical
            # pressure while a button or zone is active on both tested engines.
            if entry.get("event") != controls.MACRO_RELEASE:
                target["linear_value"] = 255
        if name in ("layer_hold", "layer_toggle"):
            layers = self._editor.target_context()["layers"]
            if self.playbackLimits and (self._editor.layer or not any(layers)):
                self._editor.reject_target(("Add Shift actions to Base. They have no effect inside a Shift layer."
                               if self._editor.layer else "Create a Shift layer first, then bind it from Base."))
                return
            target["layer_id"] = next((i for i in layers if i != self._editor.layer), self._editor.layer)
        if name == "macro":
            macros = self._editor.target_context()["macros"]
            if not macros:
                self._editor.reject_target("This layer has no macros to bind.")
                return
            target["macro_id"] = macros[0]["macro_id"]
        # Only the paired Shift modes, stick sides and trigger sides share
        # all their fields. Keep their values, including an explicit zero.
        previous = entry.get("target", {})
        if previous.keys() == target.keys():
            target = dict(previous, type=name)
        self._editor.change_target_entry(target=actions.decode_target(actions.encode_target(target)))

    def field(self, index):
        entry = self._editor.target_entry()
        spec = targets.CATALOG.get(entry["target"]["type"]) if entry else None
        fields = spec.fields if spec else ()
        if index not in range(len(fields)):
            return dict(visible=False, label="", minimum=0, maximum=0, value=0, step=1,
                        choices=[], selected=-1, storedLabel="", warning="")
        name, low, high = fields[index]
        value = entry["target"][name]
        choices = self._choices(name)
        values = [v for v, _ in choices]
        scale = 10 if name == "turbo_interval_10ms" else 1
        if name == "turbo_interval_10ms" and self._v110:
            high = actions.MAX_TURBO_110
        elif name == "key_id" and not entry["target"]["modifier"]:
            if self._v110:
                high = 254
            if self.playbackLimits:
                low = 1
        elif name == "modifier" and ((self._v110 and entry["target"]["key_id"] == 255)
                                     or (self.playbackLimits and entry["target"]["key_id"] == 0)):
            low = 1
        stored = warning = ""
        if choices and value not in values:
            stored = self.buttonLabel(value) if name in ("id", "button_id") else str(value)
            if name in ("id", "button_id"):
                warning = f"XMUL 1.10 cannot use {stored} as an output. Select another button."
        elif not choices and type(value) is int and not low <= value <= high:
            if name == "turbo_interval_10ms":
                warning = f"XMUL 1.10 requires a Turbo interval of {low * scale}–{high * scale} ms."
            elif name == "key_id" and value == 255:
                warning = "XMUL 1.10 requires a modifier for usage 255. Choose another key or set a modifier."
        return dict(visible=True, label=FIELD_LABELS.get(name, name), minimum=low * scale, maximum=high * scale,
                    value=value * scale if type(value) is int else 0, step=scale,
                    storedLabel=stored, warning=warning,
                    choices=[label for _, label in choices], selected=values.index(value) if value in values else -1)

    @Property("QVariantList", notify=fieldsChanged)
    def fields(self):
        return [self.field(0), self.field(1)]

    def _choices(self, field):
        if field in ("id", "button_id"):
            outputs = actions.ONBOARD_OUTPUTS if self._v110 else tuple(actions.BUTTONS)
            if self.policy.rules.accepts_disabled_button and (not self._v110 or field == "id"):
                outputs = (*outputs, "none")
            return [(key, self.buttonLabel(key)) for key in outputs]
        if field == "consumer_id" and self.playbackLimits:
            return [(key, str(key)) for key in targets.CONSUMER_IDS]
        if field == "layer_id":
            return [(i, "Base" if i == 0 else f"Shift {i}") for i in self._editor.target_context()["layers"]
                    if i or not self.playbackLimits]
        if field == "macro_id":
            return [(m["macro_id"], f"{m['macro_id']} · {m['name']}" if m["name"] else f"Macro {m['macro_id']}")
                    for m in self._editor.target_context()["macros"]]
        return []

    @Slot(int, int)
    def setField(self, index, value):
        entry = self._editor.target_entry()
        if not self._editor.editable or entry is None:
            return
        target = deepcopy(entry["target"])
        fields = targets.CATALOG[target["type"]].fields
        if index not in range(len(fields)):
            return
        field = fields[index][0]
        spec = self.field(index)
        if not spec["choices"] and not spec["minimum"] <= value <= spec["maximum"]:
            self._editor.reject_target(f"{spec['label']} must be in {spec['minimum']}–{spec['maximum']}.")
            return
        if field == "turbo_interval_10ms":
            if value % 10:
                self._editor.reject_target("Turbo intervals must be a multiple of 10 ms.")
                return
            value //= 10
        choices = self._choices(field)
        if choices:
            if value not in range(len(choices)):
                return
            value = choices[value][0]
        target[field] = value
        self._editor.change_target_entry(target=target)
