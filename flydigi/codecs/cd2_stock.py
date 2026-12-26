# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CD2 ChargerMappingConfigBean field 7 and the pinned Default transfers."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from ..domain import cd2
from ..domain.dock import Colour, DockLights
from . import cd2 as lighting


@dataclass(frozen=True)
class MappingFile:
    filename: str
    size: int
    frames: int
    sha256: str
    wire_sha256: str


# Web Space Station 5.0.3.12. The second digest covers the complete command
# 98 payload, including the header and (for Skirk) the palette.
MAPPINGS = {
    0: MappingFile("default_mapping_0-CcFPX9jr.dat", 84_248, 83,
                   "39c8b90d55c70d8b26fbe73f6909b7356c0f3defc528399b8a6229c121c520a9",
                   "ff37432f344e374962d1e7be09de673f1313a3fbf185f06ff93b386f969f5680"),
    1: MappingFile("default_mapping_1-1GlAotYk.dat", 196_366, 149,
                   "d8b3d9537f00a692a1d47bebe3e1f79641ea5593e722e725b592337d4f424668",
                   "0266207c105f5be327a1ae64c6cb5a6a449896a36b6f4ef9af8f439149015084"),
    2: MappingFile("default_mapping_2-B6VYlbXD.dat", 66_220, 47,
                   "207c84d011e0e2139dc53e1320e10cb8923845b96a00ec4962b827eb43e23b80",
                   "acd15861df2d42935db1d5203b53da809b50f73710a36933b9ff8a53218eb97b"),
    3: MappingFile("default_mapping_3-CLifgyJE.dat", 65_930, 50,
                   "0153f2fe6d5b2f7e8202c5236341a9dd8f1c783e16d1e2ae0aef41c2286791a6",
                   "d61888ccb10d89659b13d660465c2d90f2d451d2630116d1206d4b7dcc7a4ef5"),
    4: MappingFile("default_mapping_4-CuYkDoXW.dat", 166_526, 123,
                   "c004c947e7384faf6073cb1c65e2a2bab8587fcbe7b1b16eee3ed3673d79158b",
                   "9119d702e9b3fe7f9261c843adda1baf9a3f28e28489c64f84b84f8d6ab7bf72"),
    5: MappingFile("default_mapping_5-YN6xld8W.dat", 130_426, 99,
                   "8ff3f6f683be02f15b6e667617148685c42a2650cdca1b8f1cf591ef9283de19",
                   "414f1f226e68974243a99bcd387ee5e034956a0ea4342a29ff26713ecc1b66fe"),
    6: MappingFile("default_mapping_6-dfNjHRXl.dat", 63_509, 48,
                   "d3767d7f6ab9b43ec4acb75fba69fa560a3bd41fc42374675e56f5310b30fb9a",
                   "6856aa13a5813d0d9b91f03b602a0e2d7bc82905ef04be288a29b0214ae9c06d"),
    7: MappingFile("default_mapping_7-Bs1mflWP.dat", 216_742, 157,
                   "1e7c4aa37a426b49bdecab07270f5f56a3e2cb0d42e0054909fca80741f88c41",
                   "f2a208254baaaa6a311c9b46f166597191da9905fde09bd726bfa497560b5770"),
    8: MappingFile("default_mapping_8-D-anfOfg.dat", 95_232, 72,
                   "38e96a4d06b5e1bb65cf770ab6d2a71ddef29e96fd7f80e9b47fcc7ef5b7cb8e",
                   "09927288984f1ff963e68f2cf90b8419e21415062b2c02ae31124d3039b2d483"),
    9: MappingFile("default_mapping_9-B22VF4tJ.dat", 94_329, 72,
                   "54ae57446b1cde69286a187dcd145597341e33555c00fc94bef3253695dbf8e6",
                   "e66a5928e2d60b0ea2dc2f95a92653cdb49e2b7ce34adaf0a48bdc14f77d73c5"),
    10: MappingFile("default_mapping_10-DcrI0LYi.dat", 276_967, 200,
                   "36eda19c11606add4503ee77c31707359a5619a8ae66f95981d4dbde38148840",
                   "ad7344a147243b28822d605d57a16455faf53206d0c99ca5c42afa5cf856fcac"),
}
MAX_BYTES = max(asset.size for asset in MAPPINGS.values())


@dataclass(frozen=True)
class Animation:
    device_type: int
    lights: DockLights

    def payload(self) -> bytes:
        """Only the pinned, complete transfer for this edition can be Default."""
        asset = MAPPINGS.get(self.device_type)
        cfg = self.lights
        lighting.validate_fields(cfg)
        if (type(self.device_type) is not int or asset is None
                or type(cfg.mode) is not int or cfg.mode != cd2.MODE_DEFAULT
                or len(cfg.frames) != asset.frames * cd2.LED_COUNT * 3):
            raise ValueError("Incomplete or unknown CD2 stock animation.")
        data = lighting.serialise(lighting.LedConfig(
            cfg.mode, cfg.brightness, cfg.period, cfg.direction, cfg.colours,
            lighting.unpack_frames(cfg.frames), len(cfg.colours)))
        if sha256(data).hexdigest() != asset.wire_sha256:
            raise ValueError("CD2 stock lighting payload failed SHA-256 verification.")
        return data


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    # Only nonnegative int32 values, tags and bounded lengths occur here.
    value = 0
    for shift in range(0, 35, 7):
        if pos >= len(data):
            break
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << shift
        if byte < 128:
            if value > 0x7fffffff or (shift and not byte):
                break
            return value, pos
    raise ValueError("Malformed CD2 mapping integer.")


def _message(data: bytes, *, integers: tuple[int, ...], messages: tuple[int, ...] = (),
             repeated: tuple[int, ...] = ()) -> tuple[dict[int, int], dict[int, list[bytes]]]:
    """Read only the wire types in this schema. Never merge duplicate scalars."""
    numbers: dict[int, int] = {}
    children: dict[int, list[bytes]] = {}
    pos = 0
    while pos < len(data):
        tag, pos = _varint(data, pos)
        field, wire = divmod(tag, 8)
        value, pos = _varint(data, pos)
        if wire == 0 and field in integers and field not in numbers:
            numbers[field] = value
        elif wire == 2 and field in messages and (field in repeated or field not in children):
            end = pos + value
            if end > len(data):
                raise ValueError("Truncated CD2 mapping field.")
            children.setdefault(field, []).append(data[pos:end])
            pos = end
        else:
            raise ValueError(f"Unexpected or duplicate CD2 mapping field {field}.")
    return numbers, children


def _colour(data: bytes) -> Colour:
    channels, _ = _message(data, integers=(1, 2, 3))
    if any(c > 255 for c in channels.values()):
        raise ValueError("Invalid CD2 RGB channel.")
    # Even an empty message occupies one black LED.
    return channels.get(1, 0), channels.get(2, 0), channels.get(3, 0)


def decode(data: bytes) -> DockLights:
    """Decode a fingerprint-checked file. cfgId and title do not identify artwork."""
    if len(data) > MAX_BYTES:
        raise ValueError("CD2 mapping is too large.")
    _, bean = _message(data, integers=(1,), messages=(2, 7, 8, 9), repeated=(8,))
    if 7 not in bean:
        raise ValueError("Missing current CD2 lighting configuration.")
    header, led = _message(bean[7][0], integers=(1, 2, 3, 5, 6), messages=(4, 7), repeated=(4, 7))
    mode, period, brightness = (header.get(key, 0) for key in (1, 2, 3))
    count, direction = header.get(5, 0), header.get(6, 0)
    frames = led.get(7, [])
    if (mode != cd2.MODE_DEFAULT or not 1 <= period <= 255 or not 1 <= brightness <= 100
            or not 1 <= len(frames) <= cd2.SAFE_FRAMES):
        raise ValueError("Invalid CD2 Default header or frame count.")
    palette = tuple(_colour(c) for c in led.get(4, []))
    if count != len(palette) or (direction, count) not in ((cd2.DIR_NONE, 0), (cd2.DIR_RIGHT, 2)):
        raise ValueError("Invalid CD2 Default palette or direction.")
    rgb = bytearray()
    for frame in frames:
        settings, colours = _message(frame, integers=(1,), messages=(2,), repeated=(2,))
        if settings.get(1) != brightness or len(colours.get(2, [])) != cd2.LED_COUNT:
            raise ValueError("Invalid CD2 frame brightness or LED count.")
        for colour in colours[2]:
            rgb.extend(_colour(colour))
    return DockLights(mode, brightness, period, direction, palette, bytes(rgb))
