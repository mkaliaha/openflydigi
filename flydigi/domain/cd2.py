# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CD2 command IDs, reported fields and the controls for each lighting effect."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from .dock import Colour, DockLights


@dataclass(frozen=True)
class Switch:
    name: str
    command: int
    offset: int
    cli: str
    label: str
    help: str


# Intelligent start takes both sets of LEDs down while docked. It overrides
# sync and power display without changing their stored bits. Do not silently
# turn another switch off when applying a user's choice.
SWITCHES = (
    Switch("sleep_when_charging", 17, 18, "sleep-when-charging", "Sleep while docked",
           "both devices go dark while a pad is docked, which overrides "
           'lighting-sync and power-display; Flydigi call it "Intelligent start"'),
    Switch("led_sync", 18, 19, "lighting-sync", "Lighting sync",
           "keep the dock's lighting in step with the pad's"),
    Switch("close_with_system", 19, 20, "close-with-system", "Close when shut down",
           "go dark when the host shuts down"),
    Switch("show_animation_when_charging", 25, 21, "power-display", "Power display",
           'Flydigi call this "Power Display"'),
)
SWITCH_BY_NAME = MappingProxyType({item.name: item for item in SWITCHES})


@dataclass(frozen=True)
class SwitchChange:
    name: str
    value: bool

    def __post_init__(self) -> None:
        if self.name not in SWITCH_BY_NAME or type(self.value) is not bool:
            raise ValueError(f"Invalid dock switch or value for {self.name!r}")


LED_COUNT = 162
ROW_LENGTHS = (14, 15, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3)
MAX_FRAMES = 255   # Wire limit, one byte.
SAFE_FRAMES = 200  # Largest animation offered by Space Station.
PACK_BYTES = 50
PERIOD_MS = 20
BRIGHTNESS_MIN = 1
BRIGHTNESS_MAX = 100

MODE_CLOSE = 0
MODE_SOLID = 1
MODE_DEFAULT = 2
MODE_CUSTOM = 3
MODE_DIAGONAL_FLOW = 4
MODE_BREATH = 5
MODE_GRADIENT = 6
MODE_WAVE_GRADIENT = 7
MODE_RAINBOW = 8
MODE_PULSE = 9

DIR_NONE = 0
DIR_RIGHT = 1
DIR_LEFT = 2
DIR_DOWN = 3
DIR_UP = 4
# ChargerLedDirection also reserves 5..8 for diagonals. Only the four
# cardinal directions are offered for Rainbow and Wave Gradient.
DIRECTIONS = MappingProxyType({"right": DIR_RIGHT, "left": DIR_LEFT, "down": DIR_DOWN, "up": DIR_UP})
DIR_NAMES = MappingProxyType({DIR_NONE: "none", **{value: key for key, value in DIRECTIONS.items()}})

BLUE = (0, 116, 255)
VIOLET = (195, 32, 230)
CYAN = (22, 230, 249)
FALLBACK_COLOUR = (0x21, 0x22, 0x25)


@dataclass(frozen=True)
class Effect:
    mode: int
    name: str
    label: str
    period: int
    maximum: int
    swatches: int = 0
    colours: tuple[Colour, ...] = ()
    direction: int = DIR_NONE

    @property
    def directional(self) -> bool:
        return self.direction != DIR_NONE

    @property
    def preset(self) -> DockLights:
        return DockLights(self.mode, 50, self.period, self.direction, self.colours)


# Display order follows Space Station. Solid has a wire ID but no default
# palette there. With no supplied colour its generator uses #212225. The
# default animation (2) requires a verified mapping, never a generator.
EFFECTS = (
    Effect(MODE_CLOSE, "close", "Off", 3, 1),
    Effect(MODE_SOLID, "solid", "Solid", 1, 1, 1),
    Effect(MODE_BREATH, "breath", "Breath", 3, 5, 1, (BLUE,)),
    Effect(MODE_DIAGONAL_FLOW, "diagonal-flow", "Diagonal flow", 2, 5, 2, (VIOLET, CYAN)),
    Effect(MODE_GRADIENT, "gradient", "Gradient", 5, 10),
    Effect(MODE_WAVE_GRADIENT, "wave-gradient", "Wave gradient", 2, 5, 2, (VIOLET, CYAN), DIR_RIGHT),
    Effect(MODE_RAINBOW, "rainbow", "Rainbow", 2, 5, direction=DIR_RIGHT),
    Effect(MODE_PULSE, "pulse", "Pulse", 2, 5, 1, (BLUE,)),
    Effect(MODE_CUSTOM, "custom", "Picture", 1, 1),
)
EFFECT_BY_MODE = MappingProxyType({effect.mode: effect for effect in EFFECTS})
MODE_NAMES = MappingProxyType({MODE_DEFAULT: "default", **{e.mode: e.name for e in EFFECTS}})
