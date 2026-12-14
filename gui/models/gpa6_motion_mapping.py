# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Firmware-gated accelerometer and mouse mapping editors."""
from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQml import QmlElement

from .mapping_editor import MappingEditor
from .gpa6_gyro import activation_keys, KEY_LABELS
from .profile_common import curve_nodes, move_coordinate, resize_midpoints

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
class Gpa6MotionMappingModel(QObject):
    changed = Signal()

    def __init__(self, profile: MappingEditor, feature, *, sources=None):
        super().__init__(profile)
        self._profile = profile
        self._keys = activation_keys(sources)
        self._labels = {**KEY_LABELS, **(sources or {})}
        self._feature = feature
        self._settings = {}
        self._error = ""
        self._removed = None

    def discardDraft(self):
        self._removed = None

    def refresh(self):
        package = self._profile.nativeConfig
        self._settings = package.mapping.mapping_features().get(self._feature, {}) if self.available else {}
        if self._settings:
            self.discardDraft()
        self._error = ""
        self.changed.emit()

    @Property(bool, notify=changed)
    def available(self):
        return self._profile.mappingFeaturesAvailable

    @Property(bool, constant=True)
    def tilt(self):
        return self._feature == "tilt_stick"

    @Property("QVariantMap", notify=changed)
    def settings(self):
        return self._settings

    @Property(str, notify=changed)
    def error(self):
        return self._error

    def _edit(self, changes):
        if not self.available:
            return
        try:
            candidate = self._profile.mappingFeatureConfig()
            candidate.set_motion_mapping(self._feature, changes, restore_from=self._removed)
        except ValueError as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        if changes is None:
            # Edits replace the mapping with a copy. Keep the prior record
            # available until the removal is applied or discarded.
            self._removed = self._profile.nativeConfig.mapping
        self._profile.setNativeMapping(candidate)

    @Property(bool, notify=changed)
    def active(self):
        return bool(self._settings)

    @active.setter
    def active(self, value):
        if self.active != value:
            self._edit({} if value else None)

    @Slot(str, str)
    def setChoice(self, name, value):
        if self.active:
            self._edit({name: value})

    @Slot(str, bool)
    def setFlag(self, name, value):
        if self.active:
            self._edit({name: value})

    @Property("QStringList", constant=True)
    def keyNames(self):
        return [self._labels[key] for key in self._keys]

    @Property("QVariantList", notify=changed)
    def keys(self):
        return [dict(index=self._keys.index(slot["button"]) if slot["button"] in self._keys else -1,
                     label=self._labels[slot["button"]], toggle=slot["activation"] == "toggle")
                for slot in self._settings.get("activation_slots", [])]

    @Slot(int, int, bool)
    def setKey(self, index, key, toggle):
        if not self.active or not self.tilt or key not in range(len(self._keys)):
            return
        slots = list(self._settings.get("activation_slots", []))
        if index not in range(2) or index > len(slots):
            return
        replacement = [dict(button=self._keys[key], activation="toggle" if toggle else "hold")] if key else []
        slots[index:index + 1] = replacement
        self._edit({"activation_slots": slots})

    @Slot(bool)
    def resetActivation(self, use_default):
        if self.active and self.tilt:
            self._edit({"activation_slots": None if use_default else []})

    @Property("QVariantList", notify=changed)
    def nodes(self):
        return curve_nodes(self._settings.get("curve"))

    @Slot(int, int, int)
    def setCoordinate(self, index, axis, value):
        if axis in (0, 1) and index in range(len(self.nodes)):
            self._edit({"curve": move_coordinate(self._settings["curve"], index, axis, value)})

    @Slot(int)
    def setMidpointCount(self, count):
        curve = self._settings.get("curve")
        if curve is not None and count in range(3) and count != len(curve["points"]):
            self._edit({"curve": {"points": resize_midpoints(curve, count)}})
