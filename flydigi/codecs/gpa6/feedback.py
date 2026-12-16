# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Ordered GPA6 feedback edits across XMUL and persistent trigger records."""
import math

from .motors import MotorConfig, SIDES
from .profile import MappingConfig
from .rules import Triggers
from .wire import ProtocolError

GRIP_LEVELS = (0, 51, 102, 153, 204, 255)
HAPTIC_GRIP_LEVELS = (0, 128, 166, 204, 230, 255)
BIND_PARAMS = bytes((0, 64, 6))
# Vendor scene IDs, fixed gain, default travel and looping frequency intervals.
SCENES = {
    "machine-gun": (0, 29, 2, (80, 45, 0)),
    "rifle": (1, 32, 2, (102, 58, 0)),
    "submachine-gun": (2, 40, 2, (66, 37, 0)),
    "light-machine-gun": (3, 27, 2, (43, 7, 0)),
    "pistol": (4, 28, 1, ()), "shotgun": (5, 28, 1, ()),
    "sniper-rifle": (6, 32, 3, ()), "sword": (7, 36, 2, ()),
    "blade": (8, 40, 2, ()), "dagger": (9, 40, 1, ()),
    "axe": (10, 40, 2, ()), "club": (11, 36, 2, ()),
}


def scene_params(name, *, travel=None, frequency=None):
    if name not in SCENES:
        raise ValueError("unknown trigger scene")
    scene_id, gain, default_travel, intervals = SCENES[name]
    travel = default_travel if travel is None else _level(travel, 3)
    if frequency is not None:
        _level(frequency, 3)
        if not intervals:
            raise ValueError("this scene does not support frequency adjustment")
    start = (50, 80, 178)[travel - 1]
    end = 255 if intervals else start + 10
    interval = intervals[(3 if frequency is None else frequency) - 1] if intervals else 0
    return bytes((scene_id, start, end, bool(intervals), interval, gain, 64, 64, scene_id, 255))


def _level(value, maximum=5):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"strength/adjustment level must be an integer in 1..{maximum}")
    return value


def _round(value):
    # JavaScript Math.round for the nonnegative curve values used by the UI.
    return math.floor(value + .5)


def _display_level(curve):
    return max(1, min(5, _round(curve["end"][1] * 5 / 255)))


def _normalize_curve(curve):
    """Recover the vendor's base curve before applying a strength level."""
    start, end, points = curve["start"], curve["end"], curve["points"]
    if not any(y for _, y in (start, end, *points)):
        xs = [x for x, _ in points]
        ys = [77, 217] if xs == [64, 192] else [255, 255] if xs == [60, 200] else [y for _, y in points]
        return {"start": start, "end": (end[0], 255), "points": list(zip(xs, ys))}
    scale = max(1 / 255, end[1] / 255)
    def point(p):
        return p[0], max(0, min(255, _round(p[1] / scale)))
    return {"start": point(start), "end": point(end), "points": [point(p) for p in points]}


def set_trigger_level(mapping, side, level):
    """Adjust the shared XMUL vibration curve without changing motor mode."""
    _level(level)
    curve = _normalize_curve(mapping.vibration_curve("trigger", side)["curve"])

    def point(p):
        return p[0], max(0, min(255, _round(p[1] * level / 5)))

    mapping._set_vibration_curve("trigger", side,
        start=point(curve["start"]), end=point(curve["end"]),
        points=[point(p) for p in curve["points"]])


class HapticConfig:
    """Editable view for CLI and future GUI, with ordered cross-domain edits."""

    def __init__(self, mapping_blob, motor_blob, *, haptic_grip=False, trigger_haptic=True,
                 triggers=None, cfg_id=None):
        self.mapping = MappingConfig(mapping_blob, cfg_id)
        self.motors = MotorConfig(motor_blob)
        self.haptic_grip = bool(haptic_grip)
        if triggers is None:
            triggers = Triggers.HAPTIC if trigger_haptic else Triggers.UNAVAILABLE
        self.triggers = triggers
        self.cfg_id = cfg_id
        self._steps = []

    @property
    def trigger_haptic(self):
        return self.triggers is Triggers.HAPTIC

    def copy(self):
        return HapticConfig(self.mapping.blob, self.motors.blob, haptic_grip=self.haptic_grip,
                            triggers=self.triggers, cfg_id=self.cfg_id)

    def vibration(self, target):
        if target == "grips":
            sides = {side: self.mapping.vibration_curve("grip", side) for side in SIDES}
            source = sides["left"] if sides["left"]["enabled"] else sides["right"]
            curve = source["curve"]
            levels = HAPTIC_GRIP_LEVELS if self.haptic_grip else GRIP_LEVELS
            level = (min(range(1, 6), key=lambda i: abs(levels[i] - curve["end"][1]))
                     if not curve["points"] else _display_level(curve))
            return {"enabled": any(s["enabled"] for s in sides.values()), "level": level,
                    "sides": sides, "haptic_grip": self.haptic_grip}
        if target not in SIDES:
            raise ValueError("vibration target must be grips/left/right")
        curve = self.mapping.vibration_curve("trigger", target)["curve"]
        motor = self.motors.trigger(target)
        return {"enabled": motor["mode"] == 2, "level": _display_level(curve),
                "curve": curve, "motor_mode": motor["mode"]}

    @property
    def steps(self):
        return tuple(self._steps)

    def _mapping_step(self, change):
        before = bytes(self.mapping.blob)
        change()
        after = bytes(self.mapping.blob)
        if before != after:
            self._steps.append((5, before, after, None))

    def _motor_step(self, side, mode, params=b""):
        if not self.trigger_haptic and not (self.triggers is Triggers.VIBRATION and mode in (0, 2)):
            raise ProtocolError("controller does not report trigger haptics")
        before = bytes(self.motors.blob)
        self.motors.set_trigger(side, mode, params)
        after = bytes(self.motors.blob)
        if before != after:
            self._steps.append((6, before, after, side))

    def set_vibration(self, target, *, enabled=None, level=None):
        """Vendor controls: paired grips, or one trigger's binding and strength.

        Trigger strength alone preserves its mode; enabling replaces a scene.
        Grip strength selection enables grips, matching the vendor slider.
        """
        if enabled is not None and type(enabled) is not bool:
            raise ValueError("enabled must be boolean")
        if level is not None:
            _level(level)
        current = self.vibration(target)
        if enabled is None and level is None:
            return
        if target == "grips":
            # A toggle on the vibration-only editor retains independent curves.
            # The vendor haptic control applies the displayed paired preset.
            curve = {}
            if level is not None or self.triggers is not Triggers.VIBRATION:
                levels = HAPTIC_GRIP_LEVELS if self.haptic_grip else GRIP_LEVELS
                amplitude = levels[current["level"] if level is None else level]
                curve = dict(start=(0, 0), end=(255, amplitude), points=[])
            if enabled is None:
                enabled = level is not None or current["enabled"]

            def change():
                for side in SIDES:
                    self.mapping._set_vibration_curve("grip", side, enabled=enabled, **curve)
            self._mapping_step(change)
            return
        if self.triggers is Triggers.UNAVAILABLE:
            raise ProtocolError("controller does not report trigger haptics")
        if enabled is True:
            if current["motor_mode"] == 1:
                if not self.trigger_haptic:
                    raise ProtocolError("cannot replace a scene on a vibration-only trigger")
                self._motor_step(target, 0)
            # Do not replace an existing rotary binding's original parameters.
            if current["motor_mode"] != 2 or self.trigger_haptic:
                self._motor_step(target, 2, BIND_PARAMS)
        elif enabled is False:
            self._motor_step(target, 0)
        if level is not None:
            self._mapping_step(lambda: set_trigger_level(self.mapping, target, level))

    def vibrations(self):
        return {target: self.vibration(target) for target in ("grips", *SIDES)}

    def describe(self):
        result = {"vibration": self.vibrations()}
        if self.trigger_haptic:
            result["trigger_scenes"] = {side: self.trigger_scene(side) for side in SIDES}
        return result

    def trigger_scene(self, side):
        entry = self.motors.trigger(side)
        mode, params = entry["mode"], entry["params"]
        result = {"mode": {0: "normal", 1: "custom", 2: "vibration"}.get(mode, "unknown"),
                  "scene": None, "travel": None, "frequency": None, "params_hex": params.hex()}
        if mode != 1:
            return result
        for name, (scene_id, gain, default_travel, intervals) in SCENES.items():
            if params[0] != scene_id or params[3] != bool(intervals) or params[8] != scene_id:
                continue
            result.update(mode="scene", scene=name)
            for travel, start in enumerate((50, 80, 178), 1):
                if params[1:3] == bytes((start, 255 if intervals else start + 10)):
                    result["travel"] = travel
            if intervals and params[4] in intervals:
                result["frequency"] = intervals.index(params[4]) + 1
            return result
        return result

    def set_trigger_scene(self, side, scene=None, *, travel=None, frequency=None):
        """Select a vendor scene or adjust its three-level settings.

        Selecting a scene disables conflicting vibration curves. Selecting
        normal from haptics resets the selected base-layer trigger curves/zones,
        as the web Pro page does. Adjustment preserves unrelated input settings.
        """
        sides = SIDES if side == "both" else (side,)
        if any(s not in SIDES for s in sides):
            raise ValueError("scene side must be left/right/both")
        if scene is None and travel is None and frequency is None:
            return
        if not self.trigger_haptic:
            raise ProtocolError("controller does not report trigger haptics")
        if scene == "normal":
            if travel is not None or frequency is not None:
                raise ValueError("normal mode has no scene travel/frequency settings")
            if not any(self.motors.trigger(s)["mode"] == 1 for s in sides):
                return
            for s in sides:
                self._motor_step(s, 0)
            def reset():
                for s in sides:
                    self.mapping.set_response_curve("trigger", s, start=(0, 0), end=(255, 255), points=[])
                    self.mapping.set_trigger_zones(s, [], layer=0)
            self._mapping_step(reset)
            return
        wanted = {}
        for s in sides:
            if scene is None:
                current = self.trigger_scene(s)
                if (current["scene"] is None or current["travel"] is None
                        or (SCENES[current["scene"]][3] and current["frequency"] is None)):
                    raise ValueError("current haptic settings cannot be adjusted; select a scene first")
                wanted[s] = scene_params(current["scene"],
                    travel=current["travel"] if travel is None else travel,
                    frequency=current["frequency"] if frequency is None else frequency)
            else:
                wanted[s] = scene_params(scene, travel=travel, frequency=frequency)
        if scene is not None and any(self.mapping.vibration_curve("trigger", s)["curve"]["end"][1] > 0 for s in sides):
            def disable_vibration():
                for s in sides:
                    self.mapping._set_vibration_curve("trigger", s, start=(0, 0), end=(255, 0), points=[])
            self._mapping_step(disable_vibration)
        for s, params in wanted.items():
            self._motor_step(s, 1, params)
