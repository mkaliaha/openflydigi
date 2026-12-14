# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Native action declarations shared by wire encoding, authoring and inspection.

A target describes its own fields, supported loaders and individual playback
diagnostics. Interactions between actions belong to the playback engine.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable, Mapping

from .rules import Loader


@dataclass(frozen=True)
class Warning:
    code: str
    message: str = field(compare=False)


@dataclass(frozen=True)
class Target:
    kind: int
    # Field name and inclusive bounds. Unused bytes in the target are reserved.
    fields: tuple[tuple[str, int, int], ...]
    loaders: frozenset[Loader] | None = None
    warning: Callable[[Mapping[str, Any]], Warning | None] | None = None
    v110_zone: bool = False

    def available(self, loader: Loader) -> bool:
        return self.loaders is None or loader in self.loaders


UNSUPPORTED = "target_model"
CONSUMER_IDS = (*range(13), *range(100, 113))


def _consumer(target: Mapping[str, Any]) -> Warning | None:
    if target["consumer_id"] not in CONSUMER_IDS:
        return Warning("silent_consumer", f"Consumer key ID {target['consumer_id']} produces no output. "
                       "Choose an ID from 0–12 or 100–112.")
    return None


def _keyboard(target: Mapping[str, Any]) -> Warning | None:
    if not target["key_id"] and not target.get("modifier"):
        return Warning("silent_keyboard", "Keyboard usage 0 without a modifier produces no output. "
                       "Choose a key or set a modifier.")
    return None


CATALOG: Mapping[str, Target] = MappingProxyType({
    "btn_gamepad": Target(0, (("id", 0, 255),), v110_zone=True),
    "btn_keyboard": Target(1, (("key_id", 0, 255), ("modifier", 0, 255)), warning=_keyboard, v110_zone=True),
    "btn_mouse": Target(2, (("mouse_id", 0, 4),), v110_zone=True),
    "btn_consumer": Target(3, (("consumer_id", 0, 255),), warning=_consumer, v110_zone=True),
    "turbo_gamepad": Target(10, (("button_id", 0, 255), ("turbo_interval_10ms", 1, 65535)), v110_zone=True),
    "layer_hold": Target(20, (("layer_id", 0, 3),)),
    "layer_toggle": Target(21, (("layer_id", 0, 3),)),
    "macro": Target(30, (("macro_id", 0, 255),), v110_zone=True),
    "simulate_mouse_move": Target(40, (("delta_x", -128, 127), ("delta_y", -128, 127)), v110_zone=True),
    "simulate_mouse_wheel": Target(41, (("delta_wheel", -128, 127),), v110_zone=True),
    "simulate_joystick_left": Target(42, (("axis_x", -128, 127), ("axis_y", -128, 127)), v110_zone=True),
    "simulate_joystick_right": Target(43, (("axis_x", -128, 127), ("axis_y", -128, 127)), v110_zone=True),
    "simulate_linear_left": Target(44, (("linear_value", 0, 255),), v110_zone=True),
    "simulate_linear_right": Target(45, (("linear_value", 0, 255),), v110_zone=True),
    "simulate_moto": Target(46, (("motor_value_left", 0, 255), ("motor_value_right", 0, 255)), v110_zone=True),
})


def has_restrictions(loader: Loader) -> bool:
    return any(not spec.available(loader) for spec in CATALOG.values())
