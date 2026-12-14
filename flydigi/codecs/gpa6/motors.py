# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Persistent, reversible motor records for both native controller families."""
from . import wire

SIDES = ("left", "right")


class MotorConfig:
    """Lossless layout-2 motor data; only persistent trigger settings editable."""

    def __init__(self, blob):
        if len(blob) != 64 or blob[0] != 2:
            raise wire.ProtocolError("unsupported motor configuration layout")
        self.blob = bytearray(blob)

    def trigger(self, side):
        if side not in SIDES:
            raise ValueError("trigger side must be left/right")
        offset = 1 + SIDES.index(side) * 11
        mode = self.blob[offset]
        width = (0, 10, 3)[mode] if mode in (0, 1, 2) else 10
        return {"mode": mode, "params": bytes(self.blob[offset + 1:offset + 1 + width]),
                "record": bytes(self.blob[offset:offset + 11])}

    def trigger_restorable(self, side):
        """Firmware clears unused bytes. Such bytes must already be zero to allow undo."""
        entry = self.trigger(side)
        return (entry["mode"] in (0, 1, 2)
                and entry["record"] == bytes([entry["mode"]]) + entry["params"].ljust(10, b"\0"))

    def set_trigger(self, side, mode, params=b""):
        old = self.trigger(side)
        if type(mode) is not int or mode not in (0, 1, 2) or len(params) != (0, 10, 3)[mode]:
            raise ValueError("invalid persistent trigger mode/parameters")
        wanted = bytes([mode]) + bytes(params).ljust(10, b"\0")
        if wanted == old["record"]:
            return
        if not self.trigger_restorable(side):
            raise wire.ProtocolError("selected trigger has an unsupported/non-restorable motor record")
        offset = 1 + SIDES.index(side) * 11
        self.blob[offset:offset + 11] = wanted
