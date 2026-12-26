# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Experimental adjustable trigger renderer for Apex 5, firmware 7.0.4.5.

One preset per side. The runtime can defer a Weapon refresh using the
reported travel. The scale below is a test condition, not calibration
read from a controller. See
docs/research/apex5-triggers.md for the model and wire references.
"""
from __future__ import annotations

from functools import lru_cache
from math import ceil

from . import ds5, effects, relay
from .domain.trigger_tuning import Adjustment, Tuning

Preset = tuple[int, bytes]
OFF: Preset = effects.MODE_NORMAL, bytes(5)
REFERENCE_SPAN = 10_000
BANDED_VIBRATION = (0x23, 0x27)  # Gallop and Machine
VIBRATION_REARM_GAP = 5
# Adjacent packed Weapon zones need a wider ramp to move the native reset
# toward rest while keeping the break. Codes 1..76 all give the same gain.
# The remaining codes reduce pre-break drive in the longer ramp. See the
# reference and fallback sweeps in docs/research/apex5-triggers.md.
ADJACENT_WEAPON_STRENGTH = (1, 1, 1, 77, 80, 83, 85, 91)


def _gate(position: float) -> int:
    return round(255 * position)


def _resist(start: float, level: float) -> Preset:
    if not level:
        return OFF
    return effects.MODE_RACE, bytes((_gate(start), max(1, round(255 * level)), 0, 0, 0))


def _vibrate(start: float, level: float, hz: int) -> Preset:
    if not hz or not level:
        return OFF
    # Pressure has no independent DS equivalent. K5 coerces a zero rate to 1.
    return effects.MODE_SNIPER, bytes((_gate(start), 1, max(1, round(255 * level)), hz, 0))


def _weapon(start: float, end: float, level: float, span: int, *, adjacent: bool = False,
            tuning: Adjustment | None = None) -> Preset:
    if not level:
        return OFF
    if tuning:
        end = min(1., max(0., end + tuning.end_offset / 255))
        start = min(end, max(0., start + tuning.start_offset / 255))
    # K5 uses the secondary sensor. Resistance begins above base + 120,
    # recoil above base + 500 + 0.4 * span * width / 255. Prefer the
    # requested break when the window is too short or too long.
    target = end * span
    base = max(0.0, target - 500 - 0.4 * span, min(start * span - 120, target - 500))
    # Leave at least one count for the strict crossing at full travel.
    max_stroke = (span + 300 - 500 - 1) * 255 // span
    stroke = min(max_stroke, round((base + 300) * 255 / span)) if base else 0
    if adjacent:
        # Native reset = base + 500. Aim two percentage points below
        # the nominal start to leave room for sensor scaling. For zones
        # 2–3 this gives stroke 41 and the width fit below gives 76.
        reset = (start - 0.02) * span
        # Constrain the adjusted ramp so its end remains reachable.
        reset = max(target - 0.4 * span, min(target, reset))
        stroke = max(0, min(max_stroke, round((reset - 200) * 255 / span)))
    actual = max(0, (stroke * span + 254) // 255 - 300)
    width = max(0, min(255, round((target - actual - 500) * 255 / (0.4 * span))))
    if actual + 500 + (span * width // 255) * 4 // 10 >= span:
        width -= 1
    # 1..76 all give the same ramp coefficient. Use that floor plus
    # the middle gain range. At 170 there is another large step in gain.
    if adjacent:
        strength = ADJACENT_WEAPON_STRENGTH[round(level * 8) - 1]
    else:
        strength = 1 if level <= 1 / 8 else 77 + round(92 * max(0.0, level * 8 - 2) / 6)
    return effects.MODE_RECOIL, bytes((stroke, width, strength, 0, 0))


def _gain(code: int) -> int:
    coefficient = 45 + 115 * code // 255
    if code < 77:
        return 45
    return coefficient * 3 // 4 if code < 170 else coefficient


# Scale the effective ramp, since many different strength bytes give the
# same result. Keep the original byte at 100% for exact preset comparison.
@lru_cache(maxsize=161)
def _gain_code(target: int) -> int:
    return min(range(1, 256), key=lambda code: abs(_gain(code) - target))


def weapon_limits(effect: ds5.TriggerEffect) -> tuple[int, int] | None:
    """Estimated reset and fully past-break positions on the reported 0..255 axis.

    The end zone is inclusive. Use its far edge to avoid deferring strength
    on the first pull in the band. A wired pad returned to ready at 53 for zone 2,
    two counts above the nominal boundary. Other zones are extrapolations.
    """
    if effect.type != 0x25 or len(effect.params) != 10:
        return None
    pair = ds5.trigger_zone_pair(effect.params, 2, 8)
    if not pair:
        return None
    start, end = pair
    return _gate(start / 10) + 2, ceil(255 * (end + 1) / 10)


def _packed_resistance(level: float) -> float:
    # Full-travel drive settles at a minimum of 50. Put 2/8 at code 96
    # (drive 60), then use the remaining range up to code 255.
    if level <= 2:
        return level * 48 / 255
    return (96 + (level - 2) * 159 / 6) / 255


def _packed_amplitude(level: float) -> float:
    # At full travel, reverse drive saturates just above code 24. Spread
    # the bottom three levels below that knee and retain the full range
    # for the other five during a partial pull.
    if level <= 3:
        return max(1, (level - 1) * 12) / 255
    return (24 + (level - 3) * 231 / 5) / 255


def _preset(kind: int, p: bytes, span: int, tuning: Adjustment | None) -> Preset | None:
    """Map a complete USB block. None preserves the previous command."""
    if len(p) != 10:
        return None
    if span <= 500:
        raise ValueError("Span too small for recoil")
    if kind in ds5.QUIET_TRIGGER_TYPES:
        return OFF
    if kind == 0x01:
        return _resist(p[0] / 255, max(1 / 8, p[1] / 255))
    if kind == 0x11:
        return _resist(p[0] / 255, p[1] / 10) if p[1] <= 10 else OFF
    if kind in (0x02, 0x12):
        start, end, strength = p[:3]
        if start > end:  # No velocity-dependent impulse in a static K5 preset.
            return OFF
        if kind == 0x12 and (start < 16 or end > start + 100 or strength > 10):
            return OFF
        return _weapon(start / 255, end / 255, strength / (10 if kind == 0x12 else 255), span, tuning=tuning)
    if kind == 0x06:
        return _vibrate(p[2] / 255, min(63, p[1]) / 63, p[0])

    if kind in (0x21, 0x26):
        mask = int.from_bytes(p[:2], "little")
        if not 0 < mask < 1024:
            return OFF
        first = (mask & -mask).bit_length() - 1
        levels = ds5.trigger_levels(p)[first:]
        # One constant tail. Preserve onset and average over the rest of
        # travel, including any holes. A uniform suffix keeps its shape.
        level = sum(levels) / len(levels)
        if kind == 0x21:
            return _resist(first / 10, _packed_resistance(level))
        return _vibrate(first / 10, _packed_amplitude(level), p[8])
    if kind in (0x22, 0x25):
        pair = ds5.trigger_zone_pair(p, 2 if kind == 0x25 else 0, 8)
        if not pair:
            return OFF
        # Bow draw shares the low bits. The snap has no separate K5 control.
        start, end = pair
        return _weapon(start / 10, end / 10, ((p[2] & 7) + 1) / 8, span,
                       adjacent=kind == 0x25 and end == start + 1, tuning=tuning)
    if kind in BANDED_VIBRATION:
        pair = ds5.trigger_zone_pair(p, 0, 9)
        if not pair:
            return OFF
        low, high = p[2] & 7, (p[2] >> 3) & 7
        if kind == 0x23:
            # Approximate two hoof beats per cycle with even spacing.
            if high >= low:
                return OFF
            return _vibrate(pair[0] / 10, 0.5, min(255, 2 * p[3]))
        # Machine starts at high. Average the cycle if a period is present.
        level = (low + high) / 14 if p[4] else high / 7
        return _vibrate(pair[0] / 10, level, p[3])
    return None


def _byte(value: int) -> int:
    return min(255, max(0, value))


def preset(kind: int, p: bytes, *, span: int = REFERENCE_SPAN, tuning: Tuning | None = None) -> Preset | None:
    adjust = tuning.get(kind) if tuning else None
    result = _preset(kind, p, span, adjust)
    if not adjust or not result or result == OFF:
        return result
    if not adjust.strength_percent:
        return OFF
    mode, params = result
    values = bytearray(params)
    if mode == effects.MODE_RECOIL:
        if adjust.strength_percent != 100:
            target = round(_gain(values[2]) * adjust.strength_percent / 100)
            values[2] = _gain_code(min(160, target))
    else:
        values[0] = _byte(values[0] + adjust.start_offset)
        index = 1 if mode == effects.MODE_RACE else 2
        values[index] = max(1, _byte(round(values[index] * adjust.strength_percent / 100)))
        if mode == effects.MODE_SNIPER:
            values[1] = adjust.pressure
            values[3] = max(1, _byte(round(values[3] * adjust.frequency_percent / 100)))
    return mode, bytes(values)


def release_limits(effect: ds5.TriggerEffect, tuning: Tuning) -> tuple[int, int] | None:
    """Return restore and withdrawal thresholds for a valid active preset."""
    if effect.type in BANDED_VIBRATION:
        # K5 handles the start. Keep the entire last requested zone active.
        pair = ds5.trigger_zone_pair(effect.params, 0, 9)
        if not pair or pair[1] == 9:
            return None
        cutoff = ds5.trigger_zone_start(pair[1] + 1)
        return cutoff - VIBRATION_REARM_GAP, cutoff

    adjust = tuning.get(effect.type)
    if not adjust or not adjust.release_after_break:
        return None
    if effect.type in (0x02, 0x12):
        end = effect.params[1]
    else:
        zone = int.from_bytes(effect.params[:2], "little").bit_length() - 1
        end = (255 * zone + 5) // 10
    end = _byte(end + adjust.end_offset)
    cutoff = _byte(end + adjust.release_margin)
    # Even a break clipped to full travel needs a reachable return edge.
    return min(cutoff - 1, _byte(end - adjust.rearm_gap)), cutoff


def translate(effect: ds5.TriggerEffect, *, tuning: Tuning | None = None) -> tuple[int, int, bytes] | None:
    result = preset(effect.type, bytes(effect.params), tuning=tuning)
    return (relay.SIDE_ID[effect.side], *result) if result is not None else None
