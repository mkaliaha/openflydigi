# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Native response and per-layer zones, sharing the profile transaction."""
from copy import deepcopy

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi.codecs.gpa6 import actions, targets, layout, migration, playback, wire
from flydigi.domain import controls
from .mapping_editor import MappingEditor
from .gpa6_target import TargetFields, TARGET_LABELS
from .profile_common import curve_nodes, move_coordinate, resize_midpoints

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

DIRECTION_LABELS = ["Up", "Down", "Left", "Right", "Up left", "Up right", "Down left", "Down right"]


@QmlElement
class Gpa6AnalogModel(QObject):
    changed = Signal()

    def __init__(self, profile: MappingEditor, control):
        super().__init__(profile)
        self._profile = profile
        self._targets = TargetFields(self, profile, zone=True)
        self.changed.connect(self._targets.fieldsChanged)
        self._error = ""
        self._control = control
        self._side = self._layer = self._zone = 0
        self._cache_key = None
        self._cache = {}

    def _config(self):
        package = self._profile.nativeConfig
        return package.mapping if package is not None else None

    def _read(self):
        config = self._config()
        if config is None:
            return dict(layers=[], macros=[], zones=[], response=None, issue="", angle=None)
        key = (self._profile.generation, self._side, self._layer)
        if key != self._cache_key:
            layers = config.layer_ids()
            result = dict(layers=layers, macros=[], zones=[], response=None, issue="", angle=None)
            side = controls.SIDES[self._side]
            try:
                response = config.stick(side) if self.isStick else config.trigger_curve(side)
                curve = response["curve"]
                nodes = [curve["start"], *curve["points"], curve["end"]]
                if any(a[0] > b[0] for a, b in zip(nodes, nodes[1:])):
                    raise wire.ProtocolError("Stored curve inputs are out of order")
                result["response"] = response
            except wire.ProtocolError as exc:
                result["issue"] = str(exc)
            if self._layer in layers:
                options = config.mapping_features().get("zone_suspend", {}).get(self._layer, {}) if self.zoneOutputAvailable else {}
                result["suspend"] = options.get(f"{self._control}_{side}")
                if self.isStick:
                    zones = config.stick_zones(side, layer=self._layer)
                    if zones is not None:
                        result.update(zones=zones["zones"], angle=zones["angle_mode"])
                else:
                    result["zones"] = config.trigger_zones(side, layer=self._layer)
                try:
                    result["macros"] = config.macros(layer=self._layer)
                except wire.ProtocolError:
                    pass  # Opaque macros do not block response or zone reads.
            self._cache, self._cache_key = result, key
        return self._cache

    def _edit(self, operation):
        config = self._config()
        if config is None:
            return
        try:
            # On protocol 110, author new zones and curves in the writable
            # layout. Keep the old layout only to repair existing conflicts.
            if self.zoneOutputAvailable and not migration.zone_migration_conflicts(config):
                candidate = self._profile.mappingFeatureConfig()
            else:
                candidate = config.copy()
            before = bytes(candidate.blob)
            self._targets.policy.apply_analog(candidate, operation, previous=config)
            if candidate.blob == before:
                self.refresh()
                return
        except (ValueError, KeyError, wire.ProtocolError) as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        self._profile.setNativeMapping(candidate)

    def refresh(self):
        self._cache_key = None
        self._zone = max(0, min(self._zone, len(self._read()["zones"]) - 1))
        self._error = ""
        self.changed.emit()

    def clear(self):
        self._side = self._layer = self._zone = 0
        self.refresh()

    @Property(bool, constant=True)
    def isStick(self):
        return self._control == "stick"

    @Property(bool, notify=changed)
    def playbackLimits(self):
        return self._targets.playbackLimits

    def _curve(self):
        response = self._read()["response"]
        return response["curve"] if response else None

    @Property(int, notify=changed)
    def minimumStart(self):
        if self.isStick or not self.playbackLimits:
            return 0
        _, _, highest_stop = playback.trigger_zone_limits(self._curve(), rules=self._targets.policy.rules)
        return 0 if self.stop <= highest_stop else 6

    @Property(str, notify=changed)
    def zoneWarning(self):
        zone = self.target_entry()
        if zone and self.playbackLimits:
            return (playback.zone_playback_warning(self._control, zone, self._read()["angle"],
                                                        curve=self._curve(), rules=self._targets.policy.rules)
                    or playback.target_playback_warning(zone["target"]))
        return ""

    def _trigger_range(self, repair=None):
        """Find a reachable range above or below rest, preserving the output."""
        curve, build = self._curve(), self._targets.policy.rules
        minimum, maximum, stop = playback.trigger_zone_limits(curve, rules=build)

        def reachable(start, end, *, recommend=False):
            # Prefer repeatable full pulls for a suggested range. A partial
            # pull can still be intentional when the user sets the endpoints.
            return start < end and not playback.zone_playback_warning(
                "trigger", dict(start=start, stop=end), curve=curve, rules=build, advice=recommend)

        above = minimum, maximum, 255
        below = 6, stop - 1, stop
        ranges = (above, below)
        if repair and reachable(repair["start"], repair["stop"]):
            # A zone cannot straddle the resting output. Offer a single
            # move to the opposite side when both sides are reachable.
            ranges = (above,) if repair["stop"] <= stop else (below,)

        # Try the usual starting point first for Add. A step can miss that
        # range but reach a wider one. Repair only needs a shortcut when
        # neither endpoint can be corrected on its own.
        for low, high, end in ranges:
            if low > high:
                continue
            start = low if repair else max(low, min(64, high))
            if not reachable(start, end, recommend=True):
                if start == low or not reachable(low, end, recommend=True):
                    continue
                start = low
            if repair and (reachable(start, repair["stop"]) or reachable(repair["start"], end)):
                return 0, 0
            return start, end
        return 0, 0

    def _repair_range(self):
        zone = self.target_entry()
        if self.isStick or not self.playbackLimits or not zone:
            return 0, 0
        return self._trigger_range(repair=zone)

    @Property(int, notify=changed)
    def repairStart(self):
        return self._repair_range()[0]

    @Property(int, notify=changed)
    def repairStop(self):
        return self._repair_range()[1]

    @Slot()
    def repairRange(self):
        start, stop = self._repair_range()
        if start:
            self.change_target_entry(start=start, stop=stop)

    @Property(bool, notify=changed)
    def zoneOutputAvailable(self):
        return self._profile.mappingFeaturesAvailable

    @Property(int, notify=changed)
    def zoneOutput(self):
        return (None, False, True).index(self._read().get("suspend"))

    @zoneOutput.setter
    def zoneOutput(self, index):
        if not self.zoneOutputAvailable or not self.layerExists or index not in range(3) or index == self.zoneOutput:
            return
        try:
            candidate = self._profile.mappingFeatureConfig()
            candidate.set_zone_suspend(self._control, controls.SIDES[self._side], (None, False, True)[index], layer=self._layer)
        except ValueError as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        self._profile.setNativeMapping(candidate)

    @Property(int, notify=changed)
    def side(self):
        return self._side

    @side.setter
    def side(self, value):
        if value in (0, 1):
            self._side, self._zone = value, 0
            self.refresh()

    @Property(str, notify=changed)
    def responseIssue(self):
        return self._read()["issue"]

    @Property(bool, notify=changed)
    def responseEditable(self):
        return self._read()["response"] is not None

    @Property("QVariantList", notify=changed)
    def nodes(self):
        response = self._read()["response"]
        return curve_nodes(response["curve"] if response else None)

    @Slot(int, int, int)
    def setCoordinate(self, index, axis, value):
        if not self.responseEditable or axis not in (0, 1) or index not in range(len(self.nodes)):
            return
        curve = move_coordinate(self._read()["response"]["curve"], index, axis, value)
        self._edit(lambda c: c.set_response_curve(self._control, controls.SIDES[self._side], **curve))

    @Property(int, notify=changed)
    def midpointCount(self):
        return max(0, len(self.nodes) - 2)

    @midpointCount.setter
    def midpointCount(self, value):
        if not self.responseEditable or value not in range(3) or value == self.midpointCount:
            return
        points = resize_midpoints(self._read()["response"]["curve"], value)
        self._edit(lambda c: c.set_response_curve(self._control, controls.SIDES[self._side], points=points))

    @Property("QStringList", constant=True)
    def presetNames(self):
        return ["Default", "Instant", "Delay", "Custom"] if self.isStick else ["Default", "Custom"]

    @Property(int, notify=changed)
    def preset(self):
        response = self._read()["response"]
        kind = response["type"] if response else 0
        return kind if self.isStick else int(kind != controls.CURVE_DEFAULT)

    @preset.setter
    def preset(self, value):
        if not self.responseEditable or value not in range(len(self.presetNames)):
            return
        if value == len(self.presetNames) - 1:
            # Custom describes edits, not a separate stored mode. Put the
            # picker back on the detected preset without rewriting any bytes.
            self.changed.emit()
            return
        if self.isStick:
            self._edit(lambda c: c.set_stick(controls.SIDES[self._side], curve_type=value))
        else:
            self._edit(lambda c: c.set_response_curve("trigger", controls.SIDES[self._side],
                       start=(0, 0), end=(255, 255), points=[]))

    def _flag(self, name):
        return bool((self._read()["response"] or {}).get(name, False))

    def _set_flag(self, name, value):
        if self.isStick and self.responseEditable:
            self._edit(lambda c: c.set_stick(controls.SIDES[self._side], **{name: value}))

    @Property(bool, notify=changed)
    def circular(self):
        return self._flag("circular")

    @circular.setter
    def circular(self, value):
        self._set_flag("circular", value)

    @Property(bool, notify=changed)
    def invertX(self):
        return self._flag("invert_x")

    @invertX.setter
    def invertX(self, value):
        self._set_flag("invert_x", value)

    @Property(bool, notify=changed)
    def invertY(self):
        return self._flag("invert_y")

    @invertY.setter
    def invertY(self, value):
        self._set_flag("invert_y", value)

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
            self._layer, self._zone = value, 0
            self.refresh()

    @Property(bool, notify=changed)
    def layerExists(self):
        return self._layer in self._read()["layers"]

    @Slot()
    def createLayer(self):
        self._edit(lambda c: c.ensure_layer(self._layer))

    @Property(int, constant=True)
    def maximumZones(self):
        return 8 if self.isStick else 4

    @Property("QStringList", notify=changed)
    def zoneNames(self):
        result = []
        for i, zone in enumerate(self._read()["zones"]):
            target = zone["target"]
            kind = target["type"]
            label = (self._targets.buttonLabel(target["id"]) if kind == "btn_gamepad" else
                     TARGET_LABELS.get(kind, kind) if kind in targets.CATALOG else
                     "Unknown target " + target.get("hex", ""))
            direction = zone.get("dir")
            prefix = (DIRECTION_LABELS[layout.DIRECTIONS.index(direction)]
                      if direction in layout.DIRECTIONS else f"Unknown direction {direction}") if self.isStick else "Travel"
            result.append(f"{i + 1}. {prefix} {zone['start']}–{zone['stop']} → {label}")
        return result

    @Property(int, notify=changed)
    def zone(self):
        return self._zone

    @zone.setter
    def zone(self, value):
        if value in range(len(self._read()["zones"])):
            self._zone = value
            self._error = ""
            self.changed.emit()

    @Property(bool, notify=changed)
    def editable(self):
        if not self.layerExists:
            return False
        for zone in self._read()["zones"]:
            if zone["start"] > zone["stop"] or (self.isStick and zone["dir"] not in layout.DIRECTIONS):
                return False
            try:
                actions.encode_target(zone["target"])
            except ValueError:
                return False
        return True

    @Property(TargetFields, constant=True)
    def targetFields(self):
        return self._targets

    def reject_target(self, message):
        self._error = message
        self.changed.emit()

    def target_context(self):
        return self._read()

    def target_entry(self):
        zones = self._read()["zones"]
        return zones[self._zone] if self._zone in range(len(zones)) else None

    def _set_zones(self, zones):
        self._edit(lambda c: getattr(c, "set_" + self._control + "_zones")(
            controls.SIDES[self._side], zones, layer=self._layer))

    def change_target_entry(self, **changes):
        if self.editable and self.target_entry() is not None:
            zones = deepcopy(self._read()["zones"])
            zones[self._zone].update(changes)
            self._set_zones(zones)

    @Slot()
    def addZone(self):
        if self.editable and len(self._read()["zones"]) < self.maximumZones:
            zones = deepcopy(self._read()["zones"])
            entry = dict(start=64, stop=255, target={"type": "btn_gamepad", "id": "a"})
            if self.isStick:
                entry["dir"] = "up"
            elif self.playbackLimits:
                start, stop = self._trigger_range()
                if start:
                    entry.update(start=start, stop=stop)
            zones.append(entry)
            self._set_zones(zones)
            self.zone = len(zones) - 1

    @Slot()
    def removeZone(self):
        if self.editable and self.target_entry() is not None:
            zones = deepcopy(self._read()["zones"])
            del zones[self._zone]
            self._set_zones(zones)

    @Slot()
    def clearZones(self):
        if self.layerExists:
            self._set_zones([])

    @Property(int, notify=changed)
    def start(self):
        return (self.target_entry() or {}).get("start", 0)

    @start.setter
    def start(self, value):
        self.change_target_entry(start=value)

    @Property(int, notify=changed)
    def stop(self):
        return (self.target_entry() or {}).get("stop", 255)

    @stop.setter
    def stop(self, value):
        self.change_target_entry(stop=value)

    @Property("QStringList", notify=changed)
    def directionNames(self):
        # Preserve the label of an existing dormant diagonal until repaired.
        if self.playbackLimits and self._read()["angle"] != "8way" and self.direction < 4:
            return DIRECTION_LABELS[:4]
        return DIRECTION_LABELS

    @Property(int, notify=changed)
    def direction(self):
        value = (self.target_entry() or {}).get("dir")
        return layout.DIRECTIONS.index(value) if value in layout.DIRECTIONS else -1

    @direction.setter
    def direction(self, value):
        if self.isStick and value in range(len(layout.DIRECTIONS)):
            self.change_target_entry(dir=layout.DIRECTIONS[value])

    @Property("QStringList", constant=True)
    def angleNames(self):
        return ["4 directions", "8 directions", "4 directions with overlap"]

    @Property(int, notify=changed)
    def angle(self):
        value = self._read()["angle"]
        return layout.ANGLE_MODES.index(value) if value is not None else -1

    @angle.setter
    def angle(self, value):
        if self.isStick and self.angle >= 0 and value in range(3):
            self._edit(lambda c: c.set_stick_zones(controls.SIDES[self._side], layer=self._layer,
                       angle_mode=layout.ANGLE_MODES[value]))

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

    @Property(str, notify=changed)
    def error(self):
        return self._error
