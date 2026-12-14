# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Vocabulary shared by the legacy and native profile formats."""
from typing import NamedTuple


class MacroLimits(NamedTuple):
    slots: int
    steps: int
    tick_ms: int
    interval_max: int


# MacroActionEvent. Hold is 5 and not 4 -- the enum skips a value, and guessing
# it from position would write an event the firmware does not know.
MACRO_RELEASE, MACRO_PRESS = 0, 1
MACRO_LEFT_STICK, MACRO_RIGHT_STICK, MACRO_HOLD = 2, 3, 5
MACRO_EVENTS = {
    MACRO_RELEASE: "release",
    MACRO_PRESS: "press",
    MACRO_HOLD: "hold",
    MACRO_LEFT_STICK: "left stick",
    MACRO_RIGHT_STICK: "right stick",
}


BANK_POINTS = 9

# JoystickSensitivityType. The last two are the enum's own names; Space Station
# labels them "Instant" and "Delay", which is what a UI should say.
CURVE_DEFAULT, CURVE_QUICK, CURVE_SLOW, CURVE_CUSTOM = 0, 1, 2, 3

# The interior breakpoints each preset stands for, from Space Station's own
# renderer. Custom is absent on purpose: picking it keeps whatever is there.
#
# Default's (63, 63) is the pad's value, not the app's -- their JavaScript
# hardcodes (64, 64) for every device that is not a k2. Both are the identity
# line, so the compiled bank is the same either way; 63 is used so a profile we
# reset matches a factory one byte for byte.
STICK_PRESETS = {
    CURVE_DEFAULT: ((63, 63), (127, 127)),
    CURVE_QUICK: ((64, 96), (127, 127)),      # Space Station labels it "Instant"
    CURVE_SLOW: ((64, 32), (127, 127)),       # ... and this one "Delay"
    CURVE_CUSTOM: None,
}


SIDE_LEFT, SIDE_RIGHT = 0, 1
SIDES = ("left", "right")


# MotionMapType: what the gyro drives. The pad does the mapping itself, which
# is the whole point of it -- gyro aim in any game, with nothing running on the
# host, where Linux otherwise has only Steam Input.
#
# `mouse` is a real value of theirs and is written like any other. It is not a
# pad feature: Space Station moves the host's pointer from the raw motion stream
# in its own KeyboardMouseInjectRunner, and the pad's copy is a note to that
# process, so a Linux host has nothing to act on it. That makes it something not
# to *offer* -- which the app does not -- rather than something to refuse here.
MOTION_OFF, MOTION_LEFT_STICK, MOTION_RIGHT_STICK, MOTION_MOUSE = 0, 1, 2, 3
MOTION_TARGETS = {
    MOTION_OFF: "off",
    MOTION_LEFT_STICK: "left stick",    # Space Station labels it "racing games"
    MOTION_RIGHT_STICK: "right stick",  # ... and this one "shooting games"
    MOTION_MOUSE: "mouse",
}
MOTION_TARGET_IDS = {name: value for value, name in MOTION_TARGETS.items()}

# MotionEnableType: what the enable key does. There is no "always on" -- the
# gyro is bound to a key either way, and a mapping with no key set is a mapping
# nothing can turn on.
MOTION_CLICK, MOTION_PRESS = 0, 1
MOTION_ENABLE_TYPES = {
    MOTION_CLICK: "click",   # a press turns it on, another turns it off
    MOTION_PRESS: "hold",    # on for as long as the key is held
}
MOTION_ENABLE_TYPE_IDS = {name: value for value, name in MOTION_ENABLE_TYPES.items()}
