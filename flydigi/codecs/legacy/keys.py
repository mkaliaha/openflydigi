# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Physical button vocabulary, remap targets and legacy Turbo modes."""


# Sentinels stored in the key table's target byte.
TARGET_IDENTITY = 255      # key does what it says on the shell
TARGET_MACRO = 32          # key runs a macro
TARGET_KEYBOARD = 254      # key sends keyboard/mouse, or is multi-function

# Turbo modes (the key table's second byte).
TURBO_OFF = 0
TURBO_WHILE_HELD = 1
TURBO_TOGGLE = 2

# ControllerKey ids. The key table is indexed by these, and a table entry's
# target byte is one of these too.
KEY_NAMES = {
    0: "up", 1: "right", 2: "down", 3: "left",
    4: "a", 5: "b", 6: "select", 7: "x", 8: "y", 9: "start",
    10: "lb", 11: "rb", 12: "lt", 13: "rt", 14: "thl", 15: "thr",
    16: "c", 17: "z",
    18: "m1", 19: "m2", 20: "m3", 21: "m4", 22: "m5", 23: "m6",
    24: "menu", 25: "turbo", 27: "home", 28: "back",
}
KEY_IDS = {name: key_id for key_id, name in KEY_NAMES.items()}

# Remappable buttons on an Apex 5, in the order a UI should present them. The
# key table has 32 slots but most are unpopulated on this model.
#
# `GenerateControllerApex5` (FlydigiControllerFactory.cs:525) is what decides
# it. That is the device capability list, and it enumerates the keys the pad
# *has*: no C and no Z -- those are Vader parts, declared only by the
# Vader3/4/5 factories -- and it does carry M5 and M6.
#
# The renderer's k5 file
# (asar/.vite/renderer/main_window/assets/device_config_k5-*.js) is *not* a
# second capability list, whatever it looks like. It is a UI layout table --
# id, name, position, size, rotation and a `clickable` flag -- that draws the
# interactive controller picture, one absolutely-positioned div per entry.
# `clickable` decides whether that rectangle reacts to a click at all: it is
# false for Fn (24), Turbo (25) and Home (27), so Space Station's image offers
# no way to select those three, and true for JsLeft (240) and JsRight (241),
# where a click opens the joystick tab rather than a remap. It says what their
# interface does, and nothing about what the firmware accepts -- see Home.
#
# Fn (SDK Menu, id 24) switches profiles. Turbo (id 25) toggles rapid fire
# and starts onboard remap or macro recording with an extra button.
# Rebinding the shortcut buttons themselves is untested, so we omit both.
#
# Home *is* listed, because an inert rectangle in their app is not the firmware
# refusing anything -- measured on a wired Apex 5, both directions:
#
#   m1 -> home   pressing M1 fired the Guide button
#   home -> a    pressing Home sent A, with no Guide event reaching the pad's
#                evdev node at all
#
# So the firmware honours Home as a remap source and as a target. It is worth
# offering for a pad whose Home button has failed, which is the one case Space
# Station's UI leaves no way out of.
#
# JsLeft and JsRight are the stick bodies, not the Thl/Thr clicks at ids 14 and
# 15, which are ordinary keys here. What their tab configures -- `JoystickMapType
# {Joystick=0, Keyboard=1, Mouse=2, DPad=3}` -- never reaches the pad: the parser
# hardcodes `MapType = Joystick` when reading a blob, no command factory in the
# SDK carries a keyboard key id, and Space Station converts a stick to keyboard
# or mouse on the host (KeyboardMouseInjectRunner). All the pad ever stores is
# 127 in a stick's centre byte, meaning "not acting as a stick", which is why
# that value is a sentinel above rather than a dead zone.
APEX5_KEYS = [
    "a", "b", "x", "y",
    "up", "down", "left", "right",
    "lb", "rb", "lt", "rt",
    "thl", "thr",
    "select", "start", "home",
    "m1", "m2", "m3", "m4",
    "m5", "m6",
]

# A Vader's keys are an Apex 5's plus the two it has and this pad does not: C
# and Z, which the Vader3/4/5 factories declare and `GenerateControllerApex5`
# does not. They go after Rb because that is where they sit in the SDK's own
# declaration order, which is what a UI should follow.
#
# **The order is presentation only.** A key's place in the blob comes from
# `KEY_IDS[name]` -- C is 16 and Z is 17, in the key table all along, since the
# table has 32 slots and most models leave most of them unpopulated. So adding
# two names to a list moves no offsets and cannot disturb an Apex 5.
VADER5_KEYS = (APEX5_KEYS[:APEX5_KEYS.index("rb") + 1] + ["c", "z"]
               + APEX5_KEYS[APEX5_KEYS.index("rb") + 1:])

# Which physical keys a model has, by DeviceCode. Only `k5` is a pad this
# project drives; `f5` is here for the same reason `identity.CAPABILITIES`
# carries it, and because a key list keyed by model is the only thing that
# makes "reset every key to default" mean what it says on a pad that is not
# this one.
MODEL_KEYS = {"k5": APEX5_KEYS, "f5": VADER5_KEYS}

# What a key may be remapped *to*. Deliberately smaller than the key list: the
# extra buttons -- the M1-M4 paddles on the back and the M5/M6 shoulder pair,
# and a Vader's C and Z -- have no XInput equivalent, so a host cannot receive
# them. They are sources: you map a paddle onto a real button, which is what the
# pad ships doing. Offering them as targets would let someone map A to something
# nothing can see, which reads as "A stopped working".
EXTRA_KEYS = ["m1", "m2", "m3", "m4", "m5", "m6", "c", "z"]
XINPUT_TARGETS = [key for key in APEX5_KEYS if key not in EXTRA_KEYS]


def keys_for(code):
    """The physical keys of a model, by DeviceCode.

    Falls back to the Apex 5 list when no model has yet been selected. Device
    operations require a verified model before applying an edit.
    """
    return MODEL_KEYS.get(code, APEX5_KEYS)


def targets_for(code):
    """What a key on this model may be remapped to. See EXTRA_KEYS."""
    return [key for key in keys_for(code) if key not in EXTRA_KEYS]
