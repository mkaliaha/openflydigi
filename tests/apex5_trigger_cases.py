# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Synthetic DualSense blocks and expected Apex 5 presets for CI and offline K5 replay."""

# Values are mode and parameters with trailing zeros omitted. Include
# equivalent presets across encodings and distinct programs within a mode.
# The SDL controller demos use 01 00 6e and 06 0f 3f 80.
ACTIVE = {
    "01 00 6e": (1, 0, 110),
    "01 2a 80": (1, 42, 128),
    "06 0f 3f 80": (2, 128, 1, 255, 15),
    "06 32 20 00": (2, 0, 1, 130, 50),
    "02 0a 14 96": (3, 15, 0, 118),
    "02 10 40 80": (3, 21, 95, 108),
    "11 2a 05": (1, 42, 128),
    "11 00 0a": (1, 0, 255),
    "12 10 40 05": (3, 21, 95, 108),
    "12 40 7f 09": (3, 69, 132, 157),
    "21 ff 03 49 92 24 09": (1, 0, 96),
    "21 80 02 00 00 40 10": (1, 178, 96),
    "22 22 00 39": (3, 30, 231, 77),
    "22 24 00 01": (3, 56, 166, 77),
    "23 02 01 0d 0a": (2, 26, 1, 128, 20),
    "23 02 02 27 06": (2, 26, 1, 128, 12),
    "25 0c 00 02": (3, 41, 76, 1),
    "25 0c 00 06": (3, 41, 76, 85),
    "25 0c 00 fe": (3, 41, 76, 85),
    "25 24 00 01": (3, 56, 166, 77),
    "26 ff 03 24 49 92 24 aa bb 17": (2, 0, 1, 116, 23),
    "26 ff 03 db b6 6d 1b 00 00 32": (2, 0, 1, 70, 50),
    "27 02 02 07 7d 02": (2, 26, 1, 128, 125),
    "27 02 02 07 14 02": (2, 26, 1, 128, 20),
}


def report(left="", right="", flags=12, length=48):
    data = bytearray(64)
    data[:2] = bytes([2, flags])
    for offset, block in ((11, right), (22, left)):
        data[offset:offset + 11] = bytes.fromhex(block).ljust(11, b"\0")
    return bytes(data[:length])
