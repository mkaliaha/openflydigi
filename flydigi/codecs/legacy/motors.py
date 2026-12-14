# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Grip vibration, trigger motors and adaptive trigger fields."""
from .layout import OFF_FORCE_TRIGGER, OFF_GRIP_VIBRATION, OFF_TRIGGER_MOTOR, side_index


# The one effect that uses the block's rumble-binding half -- effects.py calls
# it MODE_VIBRATION. Named here rather than imported so this module stays a
# byte layout with no opinion about what the effects mean.
FORCE_TRIGGER_BIND_MODE = 5


# The trigger motor's strength byte holds the percentage Flydigi's own slider
# shows (`SaveTriggerVibrationConfig` assigns it straight across), unlike the
# amplitude pair beside it, which is that slider's percent scaled to 0..255.
TRIGGER_MOTOR_SCALE_MAX = 100


# Enable flags in this config are stored inverted: 0 means on, 0xFF means off.
ENABLED, DISABLED = 0, 0xFF


# -- grip vibration ---------------------------------------------------
#
# 9 bytes: a master switch, then per side (switch, min, max, scale). The
# switches are inverted -- 0 is on. min/max bound how hard the motor is
# allowed to run, so they are the intensity control; the pad clamps the
# game's rumble into that window.


def vibration(blob, side):
    """(enabled, min, max, scale) for one grip motor."""
    base = OFF_GRIP_VIBRATION + 1 + side_index(side) * 4
    return (blob[base] == ENABLED, blob[base + 1],
            blob[base + 2], blob[base + 3])


def set_vibration(blob, side, enabled=None, minimum=None, maximum=None,
                  scale=None):
    base = OFF_GRIP_VIBRATION + 1 + side_index(side) * 4
    if enabled is not None:
        blob[base] = ENABLED if enabled else DISABLED
    if minimum is not None:
        blob[base + 1] = max(0, min(255, minimum))
    if maximum is not None:
        blob[base + 2] = max(0, min(255, maximum))
    if scale is not None:
        blob[base + 3] = max(0, min(255, scale))
    # The pad reads these as a window, so keep min <= max rather than
    # letting a slider produce an inverted range.
    if blob[base + 1] > blob[base + 2]:
        blob[base + 1], blob[base + 2] = (
            blob[base + 2], blob[base + 1])


def vibration_enabled(blob):
    return blob[OFF_GRIP_VIBRATION] == ENABLED


def set_vibration_enabled(blob, value):
    blob[OFF_GRIP_VIBRATION] = ENABLED if value else DISABLED

# -- adaptive triggers, stored per profile ----------------------------
#
# 20 bytes per side, laid out as
#
#   [0]      effect mode          [4..8]  bind params
#   [1]      bind type            [9]     mixed border
#   [2]      bind filter          [10..19] effect params
#   [3]      bind scale
#
# This is the same effect vocabulary the live SetForceTrigger command uses
# -- the difference is that this copy lives in the pad, so it applies with
# no host process and no game integration. What each mode's parameters mean
# is in flydigi/effects.py; this pair only moves bytes.
#
# The bind half is the rumble-to-trigger binding, and only the Vibration
# effect uses it. It is kept across a mode change rather than cleared,
# which is what Flydigi's own writer does -- it re-emits the whole block
# from a record that held the old binding.


def trigger_effect(blob, side):
    """(mode, params) for one trigger's stored effect."""
    base = OFF_FORCE_TRIGGER + side_index(side) * 20
    return blob[base], list(blob[base + 10 : base + 20])


def trigger_bind(blob, side):
    """(filter, scale, params) -- the rumble binding half of the block."""
    base = OFF_FORCE_TRIGGER + side_index(side) * 20
    return (blob[base + 2], blob[base + 3],
            list(blob[base + 4 : base + 9]))


def set_trigger_effect(blob, side, mode, params=None, bind=None):
    """Store one trigger's effect.

    `params` of None leaves the parameter slots alone -- switching to an
    effect with no knobs should not throw away the numbers tuned for the
    one before it.
    """
    base = OFF_FORCE_TRIGGER + side_index(side) * 20
    mode = mode & 0xFF
    blob[base] = mode
    # Byte 1 is a bind type Flydigi writes as 2 for the Vibration effect
    # and 0 for every other, rather than as a setting of its own.
    blob[base + 1] = 2 if mode == FORCE_TRIGGER_BIND_MODE else 0
    if params is not None:
        values = list(params)[:10] + [0] * max(0, 10 - len(params))
        blob[base + 10 : base + 20] = bytes(
            max(0, min(255, int(v))) for v in values)
    if bind is not None:
        filt, scale, bind_params = bind
        blob[base + 2] = max(0, min(255, int(filt)))
        blob[base + 3] = max(0, min(255, int(scale)))
        values = list(bind_params)[:5] + [0] * max(0, 5 - len(bind_params))
        blob[base + 4 : base + 9] = bytes(
            max(0, min(255, int(v))) for v in values)


def trigger_motor(blob, side):
    """One trigger's own vibration motor, as a dict.

    **The Apex 5 does not have these motors, and this block does nothing
    on it.** `GenerateControllerApex5` sets seven capability flags and
    `IsSupportTriggerVibration` is not among them, while Vader 3, 4 and 5
    all set it; `ConvertTriggerConfigBean` reads this block only when that
    flag is on, so Space Station never touches it on an Apex 5. Trigger
    haptics on this pad come out of the force triggers instead -- the
    effect vocabulary in flydigi/effects.py, where `Sniper` vibrates
    unaided and `Vibration` follows the grips.

    Kept because the block is real, the layout is confirmed against
    Flydigi's writer, and a Vader would use it. Nothing in the app calls
    it: an editor for it would be an editor for hardware that is not here.

    The block holds two 7-byte gears per side -- `type, min, max, filter,
    min_start, scale, min_time` -- of which Flydigi's software writes four
    fields of the first (`SaveTriggerVibrationConfig`) and never touches
    the second. Those four are what this exposes:

        enabled    the master switch
        minimum    ) the amplitude window: grip rumble above `maximum` acts
        maximum    ) as `maximum` and below `minimum` acts as `minimum`
        scale      overall strength, stored 1..100 rather than 0..255
        block      rumble below this leaves the trigger still

    `enabled` is **shared**: it comes from the single byte at
    OFF_TRIGGER_MOTOR, not from this side's block, so both triggers report
    and set the same switch. A UI that draws one enable per trigger will
    show two switches over one byte and let someone ask for left-on/
    right-off, which the pad cannot do.

    The other four are stored per side. Space Station edits `scale` and
    `filter` as one number and writes it to both sides -- its own tooltip
    says "adjusting one trigger syncs the other" -- so whether this pad's
    firmware reads the right side's copy at all is untested.
    """
    base = OFF_TRIGGER_MOTOR + 1 + side_index(side) * 14
    return {
        "enabled": blob[OFF_TRIGGER_MOTOR] == ENABLED,
        "minimum": blob[base + 1],
        "maximum": blob[base + 2],
        "block": blob[base + 3],
        "scale": blob[base + 5],
    }


def set_trigger_motor(blob, side, enabled=None, minimum=None, maximum=None,
                      scale=None, block=None):
    base = OFF_TRIGGER_MOTOR + 1 + side_index(side) * 14
    if enabled is not None:
        blob[OFF_TRIGGER_MOTOR] = ENABLED if enabled else DISABLED
    if minimum is not None:
        blob[base + 1] = max(0, min(255, minimum))
    if maximum is not None:
        blob[base + 2] = max(0, min(255, maximum))
    if block is not None:
        blob[base + 3] = max(0, min(255, block))
    if scale is not None:
        # 1..100, not 0..255: Flydigi stores this one as the percentage
        # their slider shows, while min/max are the same slider's percent
        # scaled to a byte. Clamping it at 255 would offer a range that is
        # two and a half times what the field means.
        blob[base + 5] = max(0, min(TRIGGER_MOTOR_SCALE_MAX, scale))
    # The window is read as a pair, so keep it the right way round rather
    # than letting a slider produce an inverted one -- as set_vibration does.
    if blob[base + 1] > blob[base + 2]:
        blob[base + 1], blob[base + 2] = (
            blob[base + 2], blob[base + 1])
