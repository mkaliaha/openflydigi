# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""View-agnostic state for the desktop app.

Nothing in here imports QtWidgets or QtQuick -- that is the check that the
extraction is real, and `tests/test_models.py` asserts it. The widgets and the
QML pages are both views onto these objects.
"""
from ..coordinators.gpa6 import Gpa6Controller
from ..coordinators.gpa6_live import Gpa6Live
from ..navigation import Navigation
from .gpa6_target import TargetFields
from .device import BATTERY_STEPS, DeviceModel
from .gpa6_buttons import Gpa6ButtonsModel
from .gpa6_analog import Gpa6AnalogModel
from .gpa6_macros import Gpa6MacrosModel
from .apex6_haptics import Apex6FeedbackModel, Apex6HapticsModel
from .gpa6_gyro import Gpa6GyroModel
from .gpa6_motion_mapping import Gpa6MotionMappingModel
from .devices import DevicesModel
from .vader5 import Vader5Model
from .dock import (DIRECTION_NAMES, MODE_NAMES, SWITCH_LABELS, SWITCHES,
                   DockColoursModel, DockModel)
from .xhaptics import XHapticsModel
from .dsmode import DsModeModel
from .games import (ALL_ROUTES, APPLIABLE_ROUTE, ROUTE_NAMES, TIER_LABELS,
                    GameFilterModel, GameListModel, game_name, route_detail,
                    route_name)
from .profile_catalog import ProfileCatalog
from .lighting import (CYCLE_MAX, CYCLE_MIN, EFFECT_NAMES, EFFECTS,
                       KEEP_CURRENT, ColourListModel, LightingEditor, LightingModel, from_hex,
                       invert_cycle, to_hex)
from .legacy_controls import (
    CURVE_PRESETS, DEFAULT_TARGET, KEY_CLUSTERS, MOTION_ENABLE_TYPES, MOTION_NO_KEY, MOTION_TARGETS,
    STICK_MAX, TARGETS, TURBO_MAX_HZ, TURBO_MODES, KeyMapModel, MotionModel, StickModel, StickSideModel,
    motion_keys,
)
from .legacy_feedback import (
    TRIGGER_MODES, EffectParamsModel, TriggerModel, TriggerSideModel, VibrationModel, VibrationSideModel,
)
from .profile_common import KEY_LABELS, key_label
from .profile_list import ProfileListModel
from .macros import (MACRO_DEFAULT_INTERVAL, MACRO_STEP_EVENTS,
                     MACRO_TYPES, RECORD_SECONDS, STEP_DELAY_MAX, MacroModel,
                     MacroStepsModel)
from .profile import TITLE_MAX_CHARS, ProfileModel
from .screen import FIT_MODES, MAX_FRAMES, ScreenModel
from .gpa6_settings import Gpa6SettingsModel
from .settings import (PRECISION_NAMES, PRECISION_WIRE, SENSITIVITY_NAMES,
                       SENSITIVITY_WIRE, SettingsModel)
from .setup import SetupChecksModel, SetupModel

__all__ = [
    "Navigation", "TargetFields",
    "XHapticsModel",
    "Gpa6ButtonsModel", "Gpa6AnalogModel", "Gpa6MacrosModel",
    "Apex6FeedbackModel", "Apex6HapticsModel", "Gpa6GyroModel", "Gpa6MotionMappingModel",
    "ALL_ROUTES", "APPLIABLE_ROUTE", "BATTERY_STEPS", "CURVE_PRESETS",
    "DIRECTION_NAMES", "MODE_NAMES", "SWITCHES", "SWITCH_LABELS",
    "CYCLE_MAX", "CYCLE_MIN", "FIT_MODES", "MAX_FRAMES", "STICK_MAX",
    "DEFAULT_TARGET", "EFFECTS", "EFFECT_NAMES", "KEEP_CURRENT", "KEY_CLUSTERS",
    "KEY_LABELS", "MACRO_DEFAULT_INTERVAL", "MACRO_STEP_EVENTS",
    "MACRO_TYPES", "MOTION_ENABLE_TYPES", "motion_keys",
    "MOTION_NO_KEY", "MOTION_TARGETS", "PRECISION_NAMES", "PRECISION_WIRE",
    "RECORD_SECONDS", "ROUTE_NAMES", "SENSITIVITY_NAMES", "SENSITIVITY_WIRE",
    "STEP_DELAY_MAX",
    "TARGETS",
    "TIER_LABELS", "TITLE_MAX_CHARS",
    "TRIGGER_MODES", "TURBO_MAX_HZ",
    "TURBO_MODES",
    "ColourListModel", "DeviceModel", "DevicesModel", "DockColoursModel",
    "DockModel", "DsModeModel", "EffectParamsModel", "GameFilterModel",
    "GameListModel", "KeyMapModel", "LightingEditor", "LightingModel", "MacroModel",
    "MacroStepsModel",
    "MotionModel", "ProfileCatalog", "ProfileListModel", "ProfileModel",
    "ScreenModel", "Gpa6Controller", "Gpa6Live", "Gpa6SettingsModel", "SettingsModel", "SetupChecksModel", "SetupModel",
    "StickModel", "StickSideModel", "TriggerModel", "TriggerSideModel",
    "VibrationModel", "VibrationSideModel", "Vader5Model",
    "from_hex", "game_name", "invert_cycle", "key_label", "route_detail",
    "route_name", "to_hex",
]
