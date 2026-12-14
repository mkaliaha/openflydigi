# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""View-agnostic state for the desktop app.

Nothing in here imports QtWidgets or QtQuick -- that is the check that the
extraction is real, and `tests/test_models.py` asserts it. The widgets and the
QML pages are both views onto these objects.
"""
from ..navigation import Navigation
from .apex6_target import TargetFields
from .device import BATTERY_STEPS, DeviceModel
from .apex6_buttons import Apex6ButtonsModel
from .apex6_analog import Apex6AnalogModel
from .apex6_macros import Apex6MacrosModel
from .apex6_haptics import Apex6FeedbackModel, Apex6HapticsModel
from .apex6_gyro import Apex6GyroModel
from .apex6_motion_mapping import Apex6MotionMappingModel
from .devices import DevicesModel
from .vader5 import Vader5Model
from .vader5_library import VaderLibraryModel
from .dock import (DIRECTION_NAMES, MODE_NAMES, SWITCH_LABELS, SWITCHES,
                   DockColoursModel, DockModel)
from .xhaptics import XHapticsModel
from .dsmode import DsModeModel
from .games import (ALL_ROUTES, APPLIABLE_ROUTE, ROUTE_NAMES, TIER_LABELS,
                    GameFilterModel, GameListModel, game_name, route_detail,
                    route_name)
from .library import ProfileLibraryModel
from .lighting import (CYCLE_MAX, CYCLE_MIN, EFFECT_NAMES, EFFECTS,
                       KEEP_CURRENT, ColourListModel, LightingModel, from_hex,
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
from .settings import (PRECISION_NAMES, PRECISION_WIRE, SENSITIVITY_NAMES,
                       SENSITIVITY_WIRE, SettingsModel)
from .setup import SetupChecksModel, SetupModel

__all__ = [
    "Navigation", "TargetFields",
    "XHapticsModel",
    "Apex6ButtonsModel", "Apex6AnalogModel", "Apex6MacrosModel",
    "Apex6FeedbackModel", "Apex6HapticsModel", "Apex6GyroModel", "Apex6MotionMappingModel",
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
    "GameListModel", "KeyMapModel", "LightingModel", "MacroModel",
    "MacroStepsModel",
    "MotionModel", "ProfileLibraryModel", "ProfileListModel", "ProfileModel",
    "ScreenModel", "SettingsModel", "SetupChecksModel", "SetupModel",
    "StickModel", "StickSideModel", "TriggerModel", "TriggerSideModel",
    "VibrationModel", "VibrationSideModel", "Vader5Model", "VaderLibraryModel",
    "from_hex", "game_name", "invert_cycle", "key_label", "route_detail",
    "route_name", "to_hex",
]
