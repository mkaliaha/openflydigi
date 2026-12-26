# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Small synthetic CD2 protobufs and independently assembled LED payloads."""
from hashlib import sha256

from flydigi.codecs.cd2_stock import MappingFile


def number(value):
    if value < 128:
        return bytes([value])
    return bytes([128 | value & 127]) + number(value >> 7)


def field(index, value):
    if isinstance(value, bytes):
        return number(index * 8 + 2) + number(len(value)) + value
    return number(index * 8) + number(value)


def mapping(sku, *, frames=3, leds=162, period=2, brightness=50, mode=2,
            extra=b"", frame_brightness=None, pixel=None):
    """The first LED has two missing channels. All other LEDs are empty messages."""
    palette = ((90, 9, 230), (55, 46, 230)) if sku == 3 else ()
    cfg = field(1, mode) + field(2, period) + field(3, brightness)
    for r, g, b in palette:
        cfg += field(4, field(1, r) + field(2, g) + field(3, b))
    if palette:
        cfg += field(5, 2) + field(6, 1)
    cfg += extra
    rgb = bytearray()
    for i in range(frames):
        value = (sku + 1) if i % 2 == 0 else 0
        frame = field(1, brightness if frame_brightness is None else frame_brightness)
        frame += field(2, field(2, value) if pixel is None else pixel)
        frame += field(2, b"") * (leds - 1)
        cfg += field(7, frame)
        rgb.extend(bytes([0, value, 0]) + bytes(3 * (leds - 1)))
    data = field(1, 1) + field(7, cfg)
    wire = bytes([frames, period, brightness, mode, int(bool(palette)), len(palette)])
    wire += b"".join(map(bytes, palette)) + rgb
    asset = MappingFile(f"test-{sku}.dat", len(data), frames, sha256(data).hexdigest(),
                        sha256(wire).hexdigest())
    return asset, data, wire


def stub_fetch(root, sku, data, destination, *, delay=0):
    """Stand in for the CLI across the real QProcess boundary, entirely offline."""
    tool = root / "tools/flydigi-charger"
    tool.parent.mkdir(exist_ok=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    response = root / "response.dat"
    response.write_bytes(data)
    calls = root / "requests"
    tool.write_text("import sys, shutil, time\n"
                    f"assert sys.argv[1:] == ['fetch-stock', '{sku}']\n"
                    f"with open({str(calls)!r}, 'a') as log: log.write('1')\n"
                    f"time.sleep({delay})\n"
                    f"shutil.copyfile({str(response)!r}, {str(destination)!r})\n")
    return calls
