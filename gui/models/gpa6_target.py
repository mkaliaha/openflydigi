# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared GPA6 output fields for button actions, analog zones and macro steps."""
from copy import deepcopy

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

from flydigi.application.gpa6_draft import edit_policy
from flydigi.codecs.gpa6 import targets

from . import gpa6_keyboard as keyboard
from .mapping_editor import MappingEditor, TargetEditor

QML_IMPORT_NAME = "OpenFlydigi"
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
        return edit_policy(self._profile.gpa6Config)

    @property
    def playbackLimits(self):
        return self.policy.rules.measured

    def buttonLabel(self, value):
        return self._profile.buttonLabels.get(value, str(value))

    def targetLabel(self, target):
        name = target["type"]
        if name == "btn_keyboard":
            return "Keyboard · " + keyboard.combination(target["key_id"], target["modifier"])
        if name == "btn_gamepad":
            return self.buttonLabel(target["id"])
        if name == "turbo_gamepad":
            return "Turbo " + self.buttonLabel(target["button_id"])
        if name in ("layer_hold", "layer_toggle"):
            return f"{TARGET_LABELS[name]} {target['layer_id']}"
        if name == "macro":
            return f"Macro {target['macro_id']}"
        if name in targets.CATALOG:
            return TARGET_LABELS.get(name, name)
        return "Unknown target " + target.get("hex", "")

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
        try:
            target = self.policy.new_target(name, entry, layer=self._editor.layer,
                                            context=self._editor.target_context())
        except ValueError as exc:
            self._editor.reject_target(str(exc))
            return
        self._editor.change_target_entry(target=target)

    def field(self, index):
        entry = self._editor.target_entry()
        fields = self.policy.target_fields(entry["target"], v110=self._v110) if entry else ()
        if index not in range(len(fields)):
            return dict(visible=False, label="", minimum=0, maximum=0, value=0, step=1,
                        choices=[], selected=-1, storedLabel="", warning="")
        name, low, high = fields[index]
        value = entry["target"][name]
        choices = self._choices(name)
        values = [v for v, _ in choices]
        scale = 10 if name == "turbo_interval_10ms" else 1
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

    def _keyboard_target(self):
        entry = self._editor.target_entry()
        if entry and entry["target"]["type"] == "btn_keyboard":
            return entry["target"]
        return None

    @Property(str, notify=fieldsChanged)
    def keyboardKey(self):
        target = self._keyboard_target()
        return keyboard.key_name(target["key_id"]) if target else ""

    @Property("QVariantList", constant=True)
    def modifierOptions(self):
        return [dict(name=m.name, mask=m.mask) for m in keyboard.MODIFIERS]

    @Slot(str, result="QVariantList")
    def keyboardChoices(self, search):
        query = search.strip().casefold()
        if self._keyboard_target() is None:
            return []
        spec = self.field(0)
        matches = [dict(usage=usage, name=name) for usage, name in keyboard.NAMES.items()
                   if spec["minimum"] <= usage <= spec["maximum"] and query in name.casefold()]
        # A single letter should select that key, even if it occurs in "No key".
        return sorted(matches, key=lambda item: (item["name"].casefold() != query,
                                                 not item["name"].casefold().startswith(query)))

    @Slot(int, int, bool, result="QVariantMap")
    def captureKey(self, key, scan, keypad):
        return keyboard.capture_key(key, scan, keypad)

    @Slot(int, int)
    def setKeyboard(self, usage, mask):
        previous = self._keyboard_target()
        if previous is None or not self._editor.editable:
            return
        # Validate the pair together. Clearing a modifier before changing
        # usage 0 or 255 can otherwise create an invalid intermediate edit.
        target = dict(type="btn_keyboard", key_id=usage, modifier=mask)
        for field, low, high in self.policy.target_fields(target, v110=self._v110):
            if not low <= target[field] <= high:
                self._editor.reject_target(f"{FIELD_LABELS[field]} must be in {low}–{high}.")
                return
        if target != previous:
            self._editor.change_target_entry(target=target)

    def _choices(self, field):
        context = self._editor.target_context()
        values = self.policy.target_choices(field, context, v110=self._v110)
        if field in ("id", "button_id"):
            return [(key, self.buttonLabel(key)) for key in values]
        if field == "layer_id":
            return [(i, "Base" if i == 0 else f"Shift {i}") for i in values]
        if field == "macro_id":
            names = {m["macro_id"]: m["name"] for m in context["macros"]}
            return [(i, f"{i} · {names[i]}" if names[i] else f"Macro {i}") for i in values]
        return [(key, str(key)) for key in values]

    @Slot(int, int)
    def setField(self, index, value):
        entry = self._editor.target_entry()
        if not self._editor.editable or entry is None:
            return
        target = deepcopy(entry["target"])
        fields = self.policy.target_fields(target, v110=self._v110)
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
