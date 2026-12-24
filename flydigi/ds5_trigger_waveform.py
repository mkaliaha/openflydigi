# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Render USB DualSense trigger commands on the Apex 6 trigger voice coils.

Wire fields follow Nielk1's DualSense TriggerEffectGenerator:
https://gist.github.com/Nielk1/6d54cc2c00d2201ccb8c2720ad7538db
Vibration uses the game's frequency. The 85 Hz resistance carrier and 95 Hz
break carrier follow the published Apex 6 design in PadForge's Flydigi Apex
Internals. The 40 ms decaying break is this relay's tactile approximation.
Simple vibration's effective amplitude and Machine's 100 ms period units
follow the early firmware measurements archived at
https://gist.github.com/lewy20041/27e0356a821f64ff9d9917fb06bcd345
The travel gates map wire positions proportionally to Apex input travel.
"""
from dataclasses import dataclass
import math

from . import gpa6, waveform

ACTIVE_TYPES = frozenset((0x01, 0x02, 0x06, 0x11, 0x12, 0x21,
                          0x22, 0x23, 0x25, 0x26, 0x27))
# Stop (00), withdraw (05), and the three factory/debug functions have
# no playable signal on a voice coil. Other IDs carry no recognized update.
QUIET_TYPES = frozenset((0x00, 0x05, 0xFC, 0xFD, 0xFE))
SUPPORTED_TYPES = ACTIVE_TYPES | QUIET_TYPES
_FEEDBACK_HZ = 85
_BREAK_HZ = 95
_BREAK_SECONDS = 0.040


def _motor_level(level):
    # Give weak cues more travel in the actuator's amplitude range while
    # retaining distinct levels all the way to full scale. Apply this to
    # the envelope, so the carrier itself keeps its shape and frequency.
    return level + 0.4 * level * (1.0 - level)


@dataclass(frozen=True)
class _Tone:
    start: int
    frequency: int
    levels: tuple


@dataclass(frozen=True)
class _Break:
    start: int
    end: int
    level: float
    draw: float = 0.0
    velocity: bool = False

    def released(self, travel):
        return not travel or travel < self.start


@dataclass(frozen=True)
class _Gallop:
    start: int
    end: int
    feet: tuple
    frequency: int

    def at(self, t):
        foot_phase = (t * self.frequency % 1) * 8
        if int(foot_phase) not in self.feet:
            return 0.0
        return math.sin(math.pi * (foot_phase % 1)) * math.sin(math.tau * _BREAK_HZ * t)


@dataclass(frozen=True)
class _Machine:
    start: int
    end: int
    first: int
    peak: int
    frequency: int
    period: float

    def at(self, t):
        # Traverse the requested 3-bit levels outward and back each period.
        # With no envelope period, hold the starting amplitude.
        fraction = 1 - abs(2 * (t / self.period % 1) - 1) if self.period else 0
        level = round(self.first + (self.peak - self.first) * fraction)
        return _motor_level(level / 7) * math.sin(math.tau * self.frequency * t)


def _zone_pair(p, lowest, highest):
    mask = int.from_bytes(p[:2], "little")
    zones = [i for i in range(lowest, highest + 1) if mask & (1 << i)]
    if len(zones) == 2 and mask == (1 << zones[0]) | (1 << zones[1]):
        return zones
    return None


def _zone_start(zone):
    return (zone * 256 + 9) // 10


def _decode(kind, p):
    if kind == 0x01 and len(p) >= 2:
        # Simple Feedback retains a small force even at zero on early pads.
        return _Tone(p[0], _FEEDBACK_HZ, (max(1 / 8, p[1] / 255),) * 10)
    if kind == 0x02 and len(p) >= 3:
        if p[:3] == b"\0\0\0":
            # reWASD's Pulse preset has no encoded level. Give it one light
            # break when the finger first moves away from rest.
            return _Break(0, 0, 1 / 8)
        if p[0] > p[1]:
            # Reversed endpoints give an impulse at the end position whose
            # strength depends on pull speed, independently of p[2].
            return _Break(p[1], p[1], 1.0, velocity=True)
        return _Break(p[0], p[1], p[2] / 255)
    if kind == 0x06 and len(p) >= 3:
        return _Tone(p[2], p[0], (min(63, p[1]) / 63,) * 10)
    if kind == 0x11 and len(p) >= 2 and p[1] <= 10:
        return _Tone(p[0], _FEEDBACK_HZ, (p[1] / 10,) * 10)
    if (kind == 0x12 and len(p) >= 3 and p[0] >= 16
            and p[0] <= p[1] <= p[0] + 100 and p[2] <= 10):
        return _Break(p[0], p[1], p[2] / 10)
    if kind in (0x22, 0x25) and len(p) >= 3:
        zones = _zone_pair(p, 2 if kind == 0x25 else 0, 8)
        if zones:
            start, end = map(_zone_start, zones)
            level = ((p[2] & 7) + 1) / 8
            if kind == 0x22:
                snap = (((p[2] >> 3) & 7) + 1) / 8
                return _Break(start, end, snap, draw=level)
            return _Break(start, end, level)
    if kind in (0x23, 0x27) and len(p) >= (4 if kind == 0x23 else 5) and p[3]:
        zones = _zone_pair(p, 0, 9)
        if zones:
            low, high = p[2] & 7, (p[2] >> 3) & 7
            if kind == 0x27:
                return _Machine(*zones, high, low, p[3], p[4] / 10)
            if high < low:
                return _Gallop(*zones, (high, low), p[3])
    if (kind == 0x21 and len(p) >= 6) or (kind == 0x26 and len(p) >= 9):
        mask = int.from_bytes(p[:2], "little")
        packed = int.from_bytes(p[2:6], "little")
        levels = tuple((1 + ((packed >> (3 * i)) & 7)) / 8 if mask & (1 << i)
                       else 0.0 for i in range(10))
        return _Tone(0, p[8] if kind == 0x26 else _FEEDBACK_HZ, levels)
    return None


def preset(command):
    """Approximate a DualSense envelope with one GPA6 mode 4 scene."""
    if command is None:
        return None
    effect = _decode(command.type, command.params)
    # A scene has one threshold and one level. Keep the threshold above
    # the firmware's ten-count release hysteresis, even for full-range cues.
    if isinstance(effect, _Break):
        strength = round(96 * effect.level)
        return bytes((1, strength, 1, max(32, effect.end))) if strength else None
    if isinstance(effect, _Tone):
        if not any(effect.levels):
            return None
        first = next(i for i, level in enumerate(effect.levels) if level)
        start = max(effect.start, _zone_start(first))
        scale = 192 if command.type in (0x06, 0x26) else 255
        strength = round(scale * max(effect.levels))
    elif isinstance(effect, (_Gallop, _Machine)):
        start = _zone_start(effect.start)
        strength = 192 if isinstance(effect, _Gallop) else round(
            192 * (max(effect.first, effect.peak) if effect.period else effect.first) / 7)
    else:
        return None
    if strength and effect.frequency:
        return bytes((0, strength, effect.frequency, max(32, start)))
    return None


def _tone(level, frequency, elapsed):
    if not level or not frequency:
        return ()
    level = _motor_level(level)
    phase = (elapsed * frequency) % 1
    step = frequency / waveform.RATE
    return tuple(level * math.sin(math.tau * (phase + i * step))
                 for i in range(waveform.SAMPLES))


def lowest_travel(previous, sample):
    """Keep the earliest (travel, time) pair at the lowest observed position."""
    if previous is None:
        return sample
    if sample is None:
        return previous
    return min(previous, sample)


class _Side:
    def __init__(self):
        self.raw = None
        self.effect = None
        self.previous_travel = None
        self.previous_time = None
        self.low = None
        self.fired = None
        self.burst_start = None
        self.burst_level = 0.0
        self.started = None

    def render(self, command, travel, now):
        if command is None or command.type in SUPPORTED_TYPES:
            raw = (command.type, bytes(command.params)) if command is not None else None
            if raw != self.raw:
                self.raw = raw
                effect = _decode(*raw) if raw is not None else None
                if effect != self.effect:
                    self.effect = effect
                    # Off silences the burst. Reapplying the same break
                    # still requires a real release, even if Off got a tick.
                    if effect is not None and effect != self.fired:
                        self.fired = None
                    self.burst_start = None
                    self.started = None

        low, self.low = self.low, None
        if self.fired and self.fired.released(min(travel, low[0]) if low else travel):
            self.fired = None
            self.burst_start = None
        previous, self.previous_travel = self.previous_travel, travel
        previous_time, self.previous_time = self.previous_time, now
        effect = self.effect
        if self.started is None:
            self.started = now
        elapsed = now - self.started
        if isinstance(effect, _Break):
            # Only a dip below the last rendered position changes the
            # velocity reference. An unrelated input repeats this axis.
            if (low is not None and effect.released(low[0])
                    and (previous is None or low[0] < previous)):
                previous, previous_time = low
            return self._render_break(effect, travel, previous, now, previous_time, elapsed)
        if not travel:
            self.started = None
            return ()
        zone = travel * 10 // 256
        if isinstance(effect, _Tone) and travel >= effect.start:
            return _tone(effect.levels[zone], effect.frequency, elapsed)
        if isinstance(effect, (_Gallop, _Machine)) and effect.start <= zone <= effect.end:
            return tuple(effect.at(elapsed + i / waveform.RATE) for i in range(waveform.SAMPLES))
        self.started = None
        return ()

    def _render_break(self, effect, travel, previous, now, previous_time, elapsed):
        if effect.released(travel):
            return ()
        # A zero endpoint is crossed on the first positive input. Repeated
        # reports above the endpoint cannot create another pull.
        threshold = max(1, effect.end)
        if not self.fired and previous is not None and previous < threshold <= travel:
            self.fired = effect
            self.burst_start = now
            self.burst_level = effect.level
            if effect.velocity:
                # Normalize a full stroke in 100 ms as the strongest impulse.
                dt = max(1 / waveform.RATE, now - previous_time)
                self.burst_level *= min(1.0, (travel - previous) / (2550 * dt))
            self.burst_level = _motor_level(self.burst_level)
        if self.burst_start is None:
            if not self.fired and effect.draw and effect.start < travel < effect.end:
                fraction = (travel - effect.start) / (effect.end - effect.start)
                return _tone(effect.draw * fraction, _FEEDBACK_HZ, elapsed)
            return ()
        age = now - self.burst_start
        if age >= _BREAK_SECONDS:
            return ()
        samples = []
        for i in range(waveform.SAMPLES):
            t = age + i / waveform.RATE
            level = self.burst_level * max(0.0, 1 - t / _BREAK_SECONDS)
            samples.append(level * math.sin(math.tau * _BREAK_HZ * t))
        return tuple(samples)


class TriggerWaveforms:
    """Render one 8 ms block from latched per-side effects and physical travel.

    `now` is monotonic time in seconds. Return (samples, selector) where the
    selector is 0 for left, 1 for right or 2 for both. Empty samples disable
    the trigger channel. Use a fresh renderer when the pad reconnects.
    """

    def __init__(self):
        self.sides = (_Side(), _Side())

    def observe_releases(self, lows):
        """Retain the lowest travel per side across worker steps until render."""
        for side, low in zip(self.sides, lows):
            side.low = lowest_travel(side.low, low)

    def render(self, effects, travel, now):
        samples = [side.render(effects.get(i), travel[i], now)
                   for i, side in enumerate(self.sides)]
        encoded = [tuple(gpa6.quantize(v) for v in block) for block in samples]
        peaks = [max((abs(v - 128) for v in block), default=0) for block in encoded]
        if max(peaks) <= 1:
            return (), 0
        if encoded[0] == encoded[1]:
            return samples[0], 2
        if min(peaks) <= 1:
            side = int(peaks[1] > peaks[0])
            return samples[side], side
        # Both held triggers reproduce the same column. Sum opposing
        # samples and use the remaining headroom for same-sign samples.
        return tuple(a + b - math.copysign(a * b, a) if a * b > 0 else a + b
                     for a, b in zip(*samples)), 2
