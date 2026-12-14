# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared native output fields for button actions, analog zones and macro steps."""
from copy import deepcopy

from flydigi.codecs.gpa6 import actions, edits, playback, rules
from flydigi.domain import controls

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


class TargetFields:
    """Output editing shared by independent Qt models.

    Keep Qt signals/properties on the owning model: inherited notify signals
    in PySide's generated metaobjects are not safe on the supported Qt builds.
    """
    def __init__(self, editor, profile, *, zone=False):
        self._profile = profile
        self._editor = editor
        self._zone = zone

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
        if self._zone and self._v110:
            return [kind for kind in actions.TARGETS if kind not in ("layer_toggle", "layer_hold")]
        return list(actions.TARGETS)

    @property
    def _layer(self):
        return self._editor._layer

    @property
    def editable(self):
        return self._editor.editable

    @property
    def changed(self):
        return self._editor.changed

    @property
    def _error(self):
        return self._editor._error

    @_error.setter
    def _error(self, value):
        self._editor._error = value

    def _entry(self):
        return self._editor._entry()

    def _read(self):
        return self._editor._read()

    def _change_entry(self, **changes):
        self._editor._change_entry(**changes)

    @property
    def targetNames(self):
        return [TARGET_LABELS.get(t, t) for t in self._types]

    @property
    def target(self):
        entry = self._entry()
        name = entry["target"]["type"] if entry else None
        return self._types.index(name) if name in self._types else -1

    @target.setter
    def target(self, value):
        if value not in range(len(self._types)) or value == self.target:
            return
        name = self._types[value]
        entry = self._entry() or {}
        target = dict(type=name)
        for field, low, _ in actions.TARGETS[name][1]:
            target[field] = max(0, low)
        if name == "btn_keyboard" and self.playbackLimits:
            target["key_id"] = 4  # HID usage A, instead of an empty keystroke.
        if name in ("simulate_linear_left", "simulate_linear_right"):
            # Match the recorder's trigger Press. Zero cancels physical
            # pressure while a button or zone is active on both tested engines.
            if entry.get("event") != controls.MACRO_RELEASE:
                target["linear_value"] = 255
        if name in ("layer_hold", "layer_toggle"):
            layers = self._read()["layers"]
            if self.playbackLimits and (self._layer or not any(layers)):
                self._error = ("Add Shift actions to Base. They have no effect inside a Shift layer."
                               if self._layer else "Create a Shift layer first, then bind it from Base.")
                self.changed.emit()
                return
            target["layer_id"] = next((i for i in layers if i != self._layer), self._layer)
        if name == "macro":
            macros = self._read()["macros"]
            if not macros:
                self._error = "This layer has no macros to bind."
                self.changed.emit()
                return
            target["macro_id"] = macros[0]["macro_id"]
        # Only the paired Shift modes, stick sides and trigger sides share
        # all their fields. Keep their values, including an explicit zero.
        previous = entry.get("target", {})
        if previous.keys() == target.keys():
            target = dict(previous, type=name)
        self._change_entry(target=actions.decode_target(actions.encode_target(target)))

    def field(self, index):
        entry = self._entry()
        fields = actions.TARGETS.get(entry["target"]["type"], (0, ()))[1] if entry else ()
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
        return dict(visible=True, label=FIELD_LABELS[name], minimum=low * scale, maximum=high * scale,
                    value=value * scale if type(value) is int else 0, step=scale,
                    storedLabel=stored, warning=warning,
                    choices=[label for _, label in choices], selected=values.index(value) if value in values else -1)

    @property
    def fields(self):
        return [self.field(0), self.field(1)]

    def _choices(self, field):
        if field in ("id", "button_id"):
            outputs = actions.ONBOARD_OUTPUTS if self._v110 else tuple(actions.BUTTONS)
            if self.policy.rules.accepts_disabled_button and (not self._v110 or field == "id"):
                outputs = (*outputs, "none")
            return [(key, self.buttonLabel(key)) for key in outputs]
        if field == "consumer_id" and self.playbackLimits:
            return [(key, str(key)) for key in playback.CONSUMER_IDS]
        if field == "layer_id":
            return [(i, "Base" if i == 0 else f"Shift {i}") for i in self._read()["layers"]
                    if i or not self.playbackLimits]
        if field == "macro_id":
            return [(m["macro_id"], f"{m['macro_id']} · {m['name']}" if m["name"] else f"Macro {m['macro_id']}")
                    for m in self._read()["macros"]]
        return []

    def setField(self, index, value):
        entry = self._entry()
        if not self.editable or entry is None:
            return
        target = deepcopy(entry["target"])
        fields = actions.TARGETS[target["type"]][1]
        if index not in range(len(fields)):
            return
        field = fields[index][0]
        spec = self.field(index)
        if not spec["choices"] and not spec["minimum"] <= value <= spec["maximum"]:
            self._error = f"{spec['label']} must be in {spec['minimum']}–{spec['maximum']}."
            self.changed.emit()
            return
        if field == "turbo_interval_10ms":
            if value % 10:
                self._error = "Turbo intervals must be a multiple of 10 ms."
                self.changed.emit()
                return
            value //= 10
        choices = self._choices(field)
        if choices:
            if value not in range(len(choices)):
                return
            value = choices[value][0]
        target[field] = value
        self._change_entry(target=target)
