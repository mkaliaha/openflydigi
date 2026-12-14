# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""CD2 preset generation, packed frame codec and LED header serialization."""
from __future__ import annotations

import math
from typing import Iterable, Iterator, Sequence

from ..domain import cd2
from ..domain.dock import Colour, DockLights

Frame = list[Colour]


class LightingError(ValueError):
    """Invalid or unsupported lighting inputs."""


def _rgb(channels: Iterable[int]) -> Colour:
    red, green, blue = channels
    return red, green, blue


class LedConfig:
    """The dock's lighting.

    `frames` is a list of frames, each a list of `cd2.LED_COUNT` (r, g, b) tuples.
    A read never returns frames -- command 20 answers with the header only --
    so a config that came off the dock has `frames == []` and cannot be
    re-uploaded as-is. Regenerate from `mode` instead; that is what `generate`
    is for.
    """

    def __init__(self, mode: int = cd2.MODE_PULSE, brightness: int = 50,
                 period: int | None = None, direction: int | None = None,
                 colours: Iterable[Colour] | None = None, frames: list[Frame] | None = None,
                 use_colour_count: int | None = None) -> None:
        effect = cd2.EFFECT_BY_MODE.get(mode)
        period_default = effect.period if effect else (3 if mode == cd2.MODE_DEFAULT else 1)
        colours_default = effect.colours if effect else ()
        direction_default = effect.direction if effect else cd2.DIR_NONE
        self.mode = mode
        self.brightness = brightness
        self.period = period_default if period is None else period
        self.direction = direction_default if direction is None else direction
        self.colours = [_rgb(c) for c in
                        (colours_default if colours is None else colours)]
        self.frames = [] if frames is None else frames
        # `useColorCount` is a field of its own on the wire, not the palette's
        # length, and Flydigi's own preset table has the two disagreeing in
        # both directions -- two colours with a count of 0, and a count of 1
        # with no colours. That the dock plays those presets regardless is the
        # evidence it does not use the byte to find the frame data. Deriving it
        # is what every live path does; this exists so a captured config can be
        # replayed byte for byte.
        self.use_colour_count = use_colour_count

    @property
    def colour_count(self) -> int:
        if self.use_colour_count is None:
            return len(self.colours)
        return self.use_colour_count

    def copy(self) -> LedConfig:
        return LedConfig(self.mode, self.brightness, self.period,
                         self.direction, list(self.colours),
                         [list(f) for f in self.frames], self.use_colour_count)

    def __repr__(self) -> str:
        return (f"LedConfig(mode={cd2.MODE_NAMES.get(self.mode, self.mode)}, "
                f"brightness={self.brightness}, period={self.period}, "
                f"direction={cd2.DIR_NAMES.get(self.direction, self.direction)}, "
                f"colours={self.colours}, frames={len(self.frames)})")


def serialise(config: LedConfig) -> bytes:
    """`ConfigParser.ParseFrameLedConfigToArray`, byte for byte.

    The two length checks are this module's, not Flydigi's. Every field here is
    one byte, so a 256th frame or a 161-LED frame would wrap silently through
    `& 0xFF` into a header that disagrees with the payload -- and
    `write_led_config` records what the dock does with that: it walks its own
    frame memory at offsets that are not multiples of three and plays noise.
    A caller that builds frames from an image is exactly the caller that can
    get the count wrong, so the wrapping is refused rather than uploaded.
    """
    if len(config.frames) > cd2.MAX_FRAMES:
        raise LightingError(
            f"{len(config.frames)} frames, and the frame count is one byte -- "
            f"at most {cd2.MAX_FRAMES} can be uploaded")
    for index, frame in enumerate(config.frames):
        if len(frame) != cd2.LED_COUNT:
            raise LightingError(
                f"frame {index} has {len(frame)} colours and the dock has "
                f"{cd2.LED_COUNT} LEDs")
    out = bytearray((len(config.frames) & 0xFF, config.period & 0xFF,
                     config.brightness & 0xFF, config.mode & 0xFF,
                     config.direction & 0xFF, config.colour_count & 0xFF))
    for colour in config.colours:
        out += bytes(int(c) & 0xFF for c in colour)
    for frame in config.frames:
        for colour in frame:
            out += bytes(int(c) & 0xFF for c in colour)
    return bytes(out)


# The effects, computed here because the dock plays frames rather than
# generating them
# --------------------------------------------------------------------------
#
# Ported from Space Station's own generators in `useLedEffectRenderer`, which
# is where the arithmetic below comes from -- including the parts that look
# wrong. Two of them are worth naming, since a "corrected" port would not match
# the reference:
#
#   * `_hsl` uses `q = l + s - l*s` unconditionally, where the usual HSL
#     conversion picks `l * (1 + s)` below mid-lightness. Every call site passes
#     lightness 0.5 and saturation 1, where the two agree.
#   * `_fade` takes the period and ignores it, so a breath's step size does not
#     depend on its frame interval.
#
# The geometric effects (pulse, diagonal flow) do not use the LED positions the
# image sampler uses. They build their own lattice around whichever preview
# circle sits nearest the middle of a 450x420 box -- `point_115`, index 114 --
# with a horizontal pitch of width/20 and a vertical pitch of that times
# sqrt(3)/2. Transcribed rather than reasoned about.

_VIEW_W, _VIEW_H = 450.0, 420.0
_CENTRE_X = 47.56 * _VIEW_W / 100.0
_CENTRE_Y = 50.48 * _VIEW_H / 100.0
_PITCH_X = _VIEW_W / 20.0
_PITCH_Y = _PITCH_X * math.sqrt(3) / 2.0


def js_round(value: float) -> int:
    """JavaScript's `Math.round`: halves go **up**, where Python's go to even.

    Public because the desktop app needs it too. Every number this project sends
    the dock was computed by Space Station with `Math.round`, and Python's
    banker's rounding disagrees with it on every exact half -- `round(4.5)` is 4
    where `Math.round(4.5)` is 5. On a frame interval of 45 ms that is a period
    of 4 against their 5, and the animation runs a fifth fast.
    """
    return int(math.floor(value + 0.5))


def _lattice() -> Iterator[tuple[int, float, float]]:
    """(index, x, y) for each LED on the synthetic grid the effects use."""
    index = 0
    for row, length in enumerate(cd2.ROW_LENGTHS):
        left = _CENTRE_X - ((length - 1) * _PITCH_X) / 2.0
        y = _CENTRE_Y + (row - len(cd2.ROW_LENGTHS) / 2.0) * _PITCH_Y
        for column in range(length):
            yield index, left + column * _PITCH_X, y
            index += 1


def _hsl(hue: float, saturation: float, lightness: float) -> Colour:
    def channel(low: float, high: float, position: float) -> float:
        if position < 0:
            position += 1
        if position > 1:
            position -= 1
        if position < 1 / 6:
            return low + (high - low) * 6 * position
        if position < 0.5:
            return high
        if position < 2 / 3:
            return low + (high - low) * (2 / 3 - position) * 6
        return low
    high = lightness + saturation - lightness * saturation
    low = 2 * lightness - high
    return (js_round(channel(low, high, hue + 1 / 3) * 255),
            js_round(channel(low, high, hue) * 255),
            js_round(channel(low, high, hue - 1 / 3) * 255))


def _fade(current: int, target: int, step: int) -> int:
    value = (target - current) * step / 50 + current
    if value < 0:
        return 0
    if value > 255:
        return 255
    return int(math.floor(value))


def _flat(colour: Sequence[int]) -> Frame:
    return [(colour[0], colour[1], colour[2])] * cd2.LED_COUNT


def _colour(config: LedConfig, index: int, fallback: Colour) -> Colour:
    if index < len(config.colours):
        return config.colours[index]
    return fallback


def close_frames(_config: LedConfig) -> list[Frame]:
    return [_flat((0, 0, 0))]


def solid_frames(config: LedConfig) -> list[Frame]:
    return [_flat(_colour(config, 0, cd2.FALLBACK_COLOUR))]


def breath_frames(config: LedConfig) -> list[Frame]:
    """Fade the colour to black one step at a time, then play it backwards.

    The step count is not fixed: each step scales what is left by
    `1 - step / 50`, so a darker colour reaches black sooner and yields fewer
    frames. Termination is guaranteed by step 50, where the factor turns
    negative and the clamp takes over.
    """
    if not config.colours:
        return []
    current = list(_colour(config, 0, cd2.BLUE))
    frames = [_flat(current)]
    step = 1
    while current[0] or current[1] or current[2]:
        current[2] = _fade(current[2], 0, step)
        current[0] = _fade(current[0], 0, step)
        current[1] = _fade(current[1], 0, step)
        frames.append(_flat(current))
        step += 1
    # The mirror, minus both endpoints so neither is played twice. Flydigi
    # reverse, `pop()` and `shift()`; on a one-frame list -- which is what an
    # all-black colour produces, since the fade loop never runs -- their
    # `shift()` on an already-emptied array is a no-op, while popping index 0
    # here would raise. A slice gets both cases right.
    return frames + frames[-2:0:-1]


def gradient_frames(config: LedConfig) -> list[Frame]:
    return [_flat(_hsl(step / 50, 1, 0.5)) for step in range(50)]


def rainbow_frames(config: LedConfig) -> list[Frame]:
    frames = []
    rows = len(cd2.ROW_LENGTHS)
    for step in range(50):
        offset = (step / 50) % 1
        frame: Frame = [(0, 0, 0)] * cd2.LED_COUNT
        index = 0
        for row, length in enumerate(cd2.ROW_LENGTHS):
            for column in range(length):
                if config.direction == cd2.DIR_DOWN:
                    along = 1 - row / rows
                elif config.direction == cd2.DIR_UP:
                    along = row / rows
                elif config.direction == cd2.DIR_RIGHT:
                    along = 1 - column / length
                else:
                    along = column / length
                frame[index] = _hsl((offset + along) % 1, 1, 0.5)
                index += 1
        frames.append(frame)
    return frames


def wave_gradient_frames(config: LedConfig) -> list[Frame]:
    first = _colour(config, 0, (255, 0, 0))
    second = _colour(config, 1, (0, 0, 255))
    rows = len(cd2.ROW_LENGTHS)
    frames = []
    for step in range(50):
        phase = step / 50 * math.pi * 2
        frame: Frame = [(0, 0, 0)] * cd2.LED_COUNT
        index = 0
        for row, length in enumerate(cd2.ROW_LENGTHS):
            for column in range(length):
                if config.direction in (cd2.DIR_DOWN, cd2.DIR_UP):
                    ripple = row if config.direction == cd2.DIR_UP else rows - 1 - row
                    across = row / (rows - 1)
                else:
                    ripple = (column if config.direction == cd2.DIR_LEFT
                              else length - 1 - column)
                    across = column / (length - 1)
                if config.direction in (cd2.DIR_UP, cd2.DIR_LEFT):
                    across = 1 - across
                level = (math.sin(phase + ripple * 0.3) + 1) / 2
                frame[index] = _rgb(
                    js_round((a + (b - a) * across) * level)
                    for a, b in zip(first, second))
                index += 1
        frames.append(frame)
    return frames


def diagonal_flow_frames(config: LedConfig) -> list[Frame]:
    first = _colour(config, 0, (255, 0, 0))
    second = _colour(config, 1, (0, 0, 255))
    lattice = list(_lattice())
    frames = []
    for step in range(50):
        phase = step / 50 * math.pi * 2
        frame: Frame = [(0, 0, 0)] * cd2.LED_COUNT
        for index, x, y in lattice:
            angle = math.atan2(y - _CENTRE_Y, x - _CENTRE_X) + phase
            turn = ((angle + math.pi) / (math.pi * 2)) % 1
            across = turn * 2 if turn < 0.5 else 2 - turn * 2
            frame[index] = _rgb(js_round(a + (b - a) * across)
                                 for a, b in zip(first, second))
        frames.append(frame)
    return frames


def pulse_frames(config: LedConfig) -> list[Frame]:
    first = _colour(config, 0, (255, 0, 0))
    lattice = list(_lattice())
    furthest = max(math.hypot(x - _CENTRE_X, y - _CENTRE_Y)
                   for _, x, y in lattice) or 1.0
    frames = []
    for step in range(50):
        phase = step / 50 * math.pi * 2
        frame: Frame = [(0, 0, 0)] * cd2.LED_COUNT
        for index, x, y in lattice:
            reach = math.hypot(x - _CENTRE_X, y - _CENTRE_Y) / furthest * 10
            level = (math.sin(phase - reach) + 1) / 2
            frame[index] = _rgb(js_round(c * level) for c in first)
        frames.append(frame)
    return frames


GENERATORS = {
    cd2.MODE_CLOSE: close_frames,
    cd2.MODE_SOLID: solid_frames,
    cd2.MODE_DIAGONAL_FLOW: diagonal_flow_frames,
    cd2.MODE_BREATH: breath_frames,
    cd2.MODE_GRADIENT: gradient_frames,
    cd2.MODE_WAVE_GRADIENT: wave_gradient_frames,
    cd2.MODE_RAINBOW: rainbow_frames,
    cd2.MODE_PULSE: pulse_frames,
}


def generate(config: LedConfig) -> LedConfig:
    """Fill `config.frames` for its mode. Returns the config.

    `cd2.MODE_DEFAULT` is the one mode that cannot be computed: Space Station does
    not generate it either, it reads the frames out of a `.dat` file its
    installer ships under `Configs/Charger/cd2/default/`. Nothing in this
    repository has that file and `tools/fetch-configs` does not fetch it, so
    the mode is rejected rather than silently producing something else.

    `cd2.MODE_CUSTOM` keeps whatever frames the caller supplied.
    """
    if config.mode == cd2.MODE_DEFAULT:
        raise LightingError(
            "the 'default' mode's frames come from a file Space Station "
            "installs, not from a calculation, and this repository does not "
            "have it")
    if config.mode == cd2.MODE_CUSTOM:
        return config
    generator = GENERATORS.get(config.mode)
    if generator is None:
        config.frames = solid_frames(config)
        return config
    config.frames = generator(config)
    return config


def pack_frames(frames: Iterable[Iterable[Colour]]) -> bytes:
    """Frames -> one flat `bytes`. The form that crosses a thread boundary.

    A queued Qt signal marshals a `bytes` as a QByteArray and copies it once;
    the same animation as nested lists is up to 124,000 Python ints going
    through the same queue.
    """
    out = bytearray()
    for frame in frames:
        for colour in frame:
            out += bytes(int(c) & 0xFF for c in colour)
    return bytes(out)


def unpack_frames(blob: bytes) -> list[Frame]:
    """The other half of `pack_frames`."""
    stride = cd2.LED_COUNT * 3
    if len(blob) % stride:
        raise ValueError(
            f"{len(blob)} bytes is not a whole number of {cd2.LED_COUNT}-LED frames")
    return [[(blob[base + i * 3], blob[base + i * 3 + 1], blob[base + i * 3 + 2])
             for i in range(cd2.LED_COUNT)]
            for base in range(0, len(blob), stride)]


def image_config(frames: Iterable[Frame], period: int = 1, brightness: int = 100) -> LedConfig:
    """The config Space Station's DIY page uploads, with `frames` in it.

    Their still-picture path sends `period: 1` and their animation path
    `Math.round(interval_ms / 10)`; both send `brightness: 100`, no palette and
    `useColorCount: 0`, with no control over any of it on the page. Everything
    here is theirs except the arithmetic behind `period`, which is the caller's
    -- and `gui/models/dock.py` divides by 20 rather than 10, because **one
    period unit is 20 ms on this dock, measured.** Their own preview says 20 and
    their writer says 10; the hardware agrees with the preview.
    """
    return LedConfig(mode=cd2.MODE_CUSTOM, brightness=brightness, period=period,
                     direction=cd2.DIR_NONE, colours=[], frames=list(frames),
                     use_colour_count=0)


def prepare(request: DockLights) -> bytes:
    """Build a complete, validated LED transfer from a preset or sampled frames."""
    effect = cd2.EFFECT_BY_MODE.get(request.mode)
    if type(request.mode) is not int or effect is None:
        raise LightingError("Unknown or unavailable dock effect")
    if type(request.brightness) is not int or not cd2.BRIGHTNESS_MIN <= request.brightness <= cd2.BRIGHTNESS_MAX:
        raise LightingError("Expected dock brightness 1..100")
    if type(request.period) is not int or not 1 <= request.period <= 255:
        raise LightingError("Expected a non-zero dock interval byte")
    if type(request.direction) is not int or request.direction not in (
            cd2.DIRECTIONS.values() if effect.directional else (cd2.DIR_NONE,)):
        raise LightingError(f"Invalid direction for {effect.name}")
    if not isinstance(request.colours, tuple) or not isinstance(request.frames, bytes):
        raise LightingError("Dock palette and frames must be immutable")
    for colour in request.colours:
        if (not isinstance(colour, tuple) or len(colour) != 3
                or any(type(c) is not int or not 0 <= c <= 255 for c in colour)):
            raise LightingError("Expected RGB bytes in the dock palette")
    if request.mode == cd2.MODE_CUSTOM:
        count = len(request.frames) // (3 * cd2.LED_COUNT)
        if not 1 <= count <= cd2.SAFE_FRAMES or request.colours:
            raise LightingError(f"A picture needs 1..{cd2.SAFE_FRAMES} frames and no palette")
        config = image_config(unpack_frames(request.frames), request.period, request.brightness)
    else:
        if request.frames or len(request.colours) > effect.swatches:
            raise LightingError(f"Invalid palette or unexpected picture for {effect.name}")
        # Close has period 3 in the preset, despite a 1..1 slider.
        if request.period > effect.maximum and request.period != effect.period:
            raise LightingError(f"Invalid interval for {effect.name}")
        config = generate(LedConfig(request.mode, request.brightness, request.period,
                                    request.direction, request.colours))
    if not config.frames:
        raise LightingError("Refusing to send a lighting header without frames")
    return serialise(config)
