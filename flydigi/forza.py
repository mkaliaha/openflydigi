# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Forza "Data Out" telemetry -> Apex 5 trigger effects.

Native reimplementation of Flydigi's ForzaDualSense.exe. Instead of the original
chain (game -> UDP 5300 -> mod -> DSX UDP 7878 -> Space Station -> HID) this goes
game -> UDP 5300 -> here -> HID, dropping two hops.

The rule config format is Flydigi's own (configs/forza.json), so their tuning is
reused verbatim.

Enable in game: HUD and Gameplay -> Data Out -> ON, IP 127.0.0.1, port 5300.
"""
from __future__ import annotations

import math
from pathlib import Path
import socket
import struct
from time import monotonic

from . import effects
from .codecs import game_rules
from .storage import files


FORZA_DATA_OUT_PORT = 5300
TELEMETRY_TIMEOUT = 0.5

# Packet length -> offset applied to post-sled fields. Anything else is ignored.
BUFFER_OFFSETS = {311: 0, 324: 12}

_U8, _U16, _U32, _F32, _I8 = "u8", "u16", "u32", "f32", "i8"

# DataPacket field name -> (kind, offset, shifted_by_buffer_offset).
# Names match Flydigi's DataPacket fields because config keys reference those.
FIELDS = {
    "IsRaceOn": (_F32, 0, False),
    "TimestampMS": (_U32, 4, False),
    "EngineMaxRpm": (_F32, 8, False),
    "EngineIdleRpm": (_F32, 12, False),
    "CurrentEngineRpm": (_F32, 16, False),
    "AccelerationX": (_F32, 20, False),
    "AccelerationY": (_F32, 24, False),
    "AccelerationZ": (_F32, 28, False),
    "VelocityX": (_F32, 32, False),
    "VelocityY": (_F32, 36, False),
    "VelocityZ": (_F32, 40, False),
    "AngularVelocityX": (_F32, 44, False),
    "AngularVelocityY": (_F32, 48, False),
    "AngularVelocityZ": (_F32, 52, False),
    "Yaw": (_F32, 56, False),
    "Pitch": (_F32, 60, False),
    "Roll": (_F32, 64, False),
    "NormalizedSuspensionTravelFrontLeft": (_F32, 68, False),
    "NormalizedSuspensionTravelFrontRight": (_F32, 72, False),
    "NormalizedSuspensionTravelRearLeft": (_F32, 76, False),
    "NormalizedSuspensionTravelRearRight": (_F32, 80, False),
    "TireSlipRatioFrontLeft": (_F32, 84, False),
    "TireSlipRatioFrontRight": (_F32, 88, False),
    "TireSlipRatioRearLeft": (_F32, 92, False),
    "TireSlipRatioRearRight": (_F32, 96, False),
    "WheelRotationSpeedFrontLeft": (_F32, 100, False),
    "WheelRotationSpeedFrontRight": (_F32, 104, False),
    "WheelRotationSpeedRearLeft": (_F32, 108, False),
    "WheelRotationSpeedRearRight": (_F32, 112, False),
    "WheelOnRumbleStripFrontLeft": (_F32, 116, False),
    "WheelOnRumbleStripFrontRight": (_F32, 120, False),
    "WheelOnRumbleStripRearLeft": (_F32, 124, False),
    "WheelOnRumbleStripRearRight": (_F32, 128, False),
    "WheelInPuddleDepthFrontLeft": (_F32, 132, False),
    "WheelInPuddleDepthFrontRight": (_F32, 136, False),
    "WheelInPuddleDepthRearLeft": (_F32, 140, False),
    "WheelInPuddleDepthRearRight": (_F32, 144, False),
    "SurfaceRumbleFrontLeft": (_F32, 148, False),
    "SurfaceRumbleFrontRight": (_F32, 152, False),
    "SurfaceRumbleRearLeft": (_F32, 156, False),
    "SurfaceRumbleRearRight": (_F32, 160, False),
    "TireSlipAngleFrontLeft": (_F32, 164, False),
    "TireSlipAngleFrontRight": (_F32, 168, False),
    "TireSlipAngleRearLeft": (_F32, 172, False),
    "TireSlipAngleRearRight": (_F32, 176, False),
    "TireCombinedSlipFrontLeft": (_F32, 180, False),
    "TireCombinedSlipFrontRight": (_F32, 184, False),
    "TireCombinedSlipRearLeft": (_F32, 188, False),
    "TireCombinedSlipRearRight": (_F32, 192, False),
    "SuspensionTravelMetersFrontLeft": (_F32, 196, False),
    "SuspensionTravelMetersFrontRight": (_F32, 200, False),
    "SuspensionTravelMetersRearLeft": (_F32, 204, False),
    "SuspensionTravelMetersRearRight": (_F32, 208, False),
    # Flydigi reads these five as single bytes. Kept identical so behaviour
    # matches theirs; none are referenced by any shipped rule config.
    "CarOrdinal": (_U8, 212, False),
    "CarClass": (_U8, 216, False),
    "CarPerformanceIndex": (_U8, 220, False),
    "DrivetrainType": (_U8, 224, False),
    "NumCylinders": (_U8, 228, False),
    "PositionX": (_F32, 232, True),
    "PositionY": (_F32, 236, True),
    "PositionZ": (_F32, 240, True),
    "Speed": (_F32, 244, True),
    "Power": (_F32, 248, True),
    "Torque": (_F32, 252, True),
    "TireTempFl": (_F32, 256, True),
    "TireTempFr": (_F32, 260, True),
    "TireTempRl": (_F32, 264, True),
    "TireTempRr": (_F32, 268, True),
    "Boost": (_F32, 272, True),
    "Fuel": (_F32, 276, True),
    "Distance": (_F32, 280, True),
    "BestLapTime": (_F32, 284, True),
    "LastLapTime": (_F32, 288, True),
    "CurrentLapTime": (_F32, 292, True),
    "CurrentRaceTime": (_F32, 296, True),
    "Lap": (_U16, 300, True),
    "RacePosition": (_U8, 302, True),
    "Accelerator": (_U8, 303, True),
    "Brake": (_U8, 304, True),
    "Clutch": (_U8, 305, True),
    "Handbrake": (_U8, 306, True),
    "Gear": (_U8, 307, True),
    "Steer": (_I8, 308, True),
    "NormalDrivingLine": (_U8, 309, True),
    "NormalAiBrakeDifference": (_U8, 310, True),
}

_READERS = {
    _U8: (1, "<B"),
    _I8: (1, "<b"),
    _U16: (2, "<H"),
    _U32: (4, "<I"),
    _F32: (4, "<f"),
}

SIDE_BY_NAME = {"left": 1, "right": 2}


def parse(buf):
    """Decode a Forza Data Out datagram. Returns None for unknown formats."""
    shift = BUFFER_OFFSETS.get(len(buf))
    if shift is None:
        return None
    out = {}
    for name, (kind, offset, shifted) in FIELDS.items():
        size, fmt = _READERS[kind]
        pos = offset + (shift if shifted else 0)
        if pos + size > len(buf):
            continue
        (value,) = struct.unpack_from(fmt, buf, pos)
        out[name] = value
    out["IsRaceOn"] = out.get("IsRaceOn", 0.0) > 0.0
    return out


def _condition(action: dict) -> str:
    mode = action.get("condition", "and")
    if not isinstance(mode, str) or mode.lower() not in ("and", "or"):
        raise ValueError("invalid Forza condition")
    return mode.lower()


def _operand(op: object, value: object, *, boolean: bool) -> float | bool:
    if boolean:
        text = str(value).strip().lower()
        if op not in ("=", "!=") or text not in ("true", "false"):
            raise ValueError("invalid Forza boolean comparison")
        return text == "true"
    if (not isinstance(op, str) or op not in game_rules.COMPARISONS
            or not isinstance(value, (int, float, str)) or isinstance(value, bool)):
        raise ValueError("invalid Forza numeric comparison")
    try:
        number = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError("invalid Forza number") from exc
    if not math.isfinite(number):
        raise ValueError("invalid Forza number")
    return number


def _compare(value, op, expected):
    """Mirror ConfigHelper.CheckValue, including its float equality tolerance."""
    if value is None:
        return False
    try:
        number = _operand(op, expected, boolean=isinstance(value, bool))
    except ValueError:
        return False
    if isinstance(value, float):
        # Flydigi uses a tolerance of 1.0 for float equality. Replicated so the
        # shipped rule configs behave the same as they do on Windows.
        if op == "=":
            return abs(value - number) < 1.0
        if op == "!=":
            return abs(value - number) > 1.0
    return game_rules.COMPARISONS[op](value, number)


def _match(action, packet, last):
    """Evaluate an action's filters.

    Folds left to right with no operator precedence, exactly as ConfigHelper does.
    """
    result = False
    condition = _condition(action)
    for i, filt in enumerate(action.get("filters") or []):
        key = filt.get("key")
        value = packet.get(key)
        if filt.get("changed"):
            # Flydigi seeds lastPacket with a zero-filled DataPacket rather than
            # null, so on the first datagram "changed" compares against 0 and is
            # false for idle fields. Treating it as "everything changed" would
            # fire every changed-filter at once and, with first-match-wins, latch
            # the wrong effect.
            previous = 0 if last is None else last.get(key, 0)
            ok = value is not None and previous != value
        else:
            ok = _compare(value, filt.get("op"), filt.get("value"))
        if i == 0:
            result = ok
        elif condition == "and":
            result = result and ok
        elif condition == "or":
            result = result or ok
        else:
            result = False
    return result


class Engine:
    """Evaluates the rule config and emits trigger effects.

    Effects persist in controller state, so an effect is only sent when it
    differs from what that side is already set to.
    """

    def __init__(self, config, controller, verbose=False):
        self.actions = config.get("actions") or []
        self.ctrl = controller
        self.verbose = verbose
        self.last_packet = None
        self.expires_at = None
        self.applied = {}       # side -> (mode, params tuple)
        self.pending = None     # one delayed (due, side, mode, params, name)

    def _emit(self, side, mode, params, label):
        key = (mode, tuple(params))
        if self.applied.get(side) == key:
            return False
        self.ctrl.send(effects.common_effect_payload(side, mode, params), wait=0.0)
        self.applied[side] = key
        if self.verbose:
            name = "left" if side == 1 else "right"
            print(f"  [{name}] mode={mode} params={list(params)}  ({label})", flush=True)
        return True

    def _pause(self, reason):
        if self.expires_at is None:
            return
        self.expires_at = None
        self.pending = None
        self.last_packet = None
        self.applied.clear()
        result = effects.reset_triggers(self.ctrl)
        if self.verbose or not result.confirmed:
            print(f"[forza] {reason} — trigger reset acknowledgements: {result.summary()}", flush=True)

    def feed(self, packet):
        """Menu packets stop playback before any delayed effect can fire."""
        if not packet["IsRaceOn"]:
            self._pause("menu")
            return
        now = monotonic()
        self.flush_pending(now)
        self.expires_at = now + TELEMETRY_TIMEOUT
        for action in self.actions:
            if not _match(action, packet, self.last_packet):
                continue
            trigger = action.get("trigger") or {}
            side = SIDE_BY_NAME.get((trigger.get("side") or "").lower())
            if side:
                self._emit(side, trigger.get("mode", 0),
                           trigger.get("params") or [], action.get("name", "?"))
            duration = action.get("duration") or 0
            after = action.get("afterTrigger")
            if duration and after and not self.pending:
                after_side = SIDE_BY_NAME.get((after.get("side") or "").lower())
                if after_side:
                    self.pending = (
                        now + float(duration), after_side,
                        after.get("mode", 0), after.get("params") or [],
                        (action.get("name", "?") + " (after)"),
                    )
            break  # first match wins, as in TryParseData
        self.last_packet = packet

    def flush_pending(self, now=None):
        """Expiry takes precedence even if a new driving packet has arrived."""
        if now is None:
            now = monotonic()
        if self.expires_at is not None and now >= self.expires_at:
            self._pause("telemetry timeout")
        elif self.pending and now >= self.pending[0]:
            _, side, mode, params, label = self.pending
            self.pending = None
            self._emit(side, mode, params, label)

    def receive_timeout(self):
        """Unrecognized traffic must not extend the last driving packet's lifetime."""
        if self.expires_at is None:
            return TELEMETRY_TIMEOUT
        deadline = self.expires_at
        if self.pending:
            deadline = min(deadline, self.pending[0])
        # A zero socket timeout switches recvfrom to nonblocking mode.
        return max(0.001, deadline - monotonic())


def parse_config(raw: bytes) -> dict:
    """Decode and check the same rules for installation and playback."""
    config = files.decode(raw.decode("utf-8"), maximum=game_rules.MAX_CONFIG, label="Forza config")
    if not isinstance(config, dict):
        raise ValueError("expected a Forza config object")
    actions = config.get("actions")
    if not isinstance(actions, list) or not actions:
        raise ValueError("invalid Forza rules")
    for action in actions:
        if (not isinstance(action, dict) or not isinstance(action.get("name", ""), str)
                or not game_rules.valid_duration(action.get("duration", 0))
                or not isinstance(action.get("filters"), list) or not action["filters"]):
            raise ValueError("invalid Forza action or filters")
        _condition(action)
        for item in action["filters"]:
            if (not isinstance(item, dict) or not isinstance(item.get("key"), str)
                    or item["key"] not in FIELDS or type(item.get("changed", False)) is not bool):
                raise ValueError("invalid Forza filter")
            if not item.get("changed"):
                _operand(item.get("op"), item.get("value"), boolean=item["key"] == "IsRaceOn")
        for key in ("trigger", "afterTrigger"):
            spec = action.get(key)
            if key == "afterTrigger" and spec is None:
                continue
            side = spec.get("side") if isinstance(spec, dict) else None
            if not isinstance(side, str) or side.lower() not in SIDE_BY_NAME:
                raise ValueError("invalid Forza trigger side")
            game_rules.validate_effect(spec, "params")
    return config


def load_config(path: Path | str) -> dict:
    return parse_config(files.read(path, maximum=game_rules.MAX_CONFIG, label="Forza config"))


def listen(port=FORZA_DATA_OUT_PORT, bind="127.0.0.1"):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((bind, port))
    sock.settimeout(TELEMETRY_TIMEOUT)
    return sock
