# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Small Linux FF_RUMBLE output adapter, using the native input.h ABI."""
from array import array
import ctypes as C
import errno
import fcntl
import os
import struct

from . import evdev

EV_FF, FF_RUMBLE = 0x15, 0x50


def _read_evdev(fd, number, buffer):
    size = len(buffer) * buffer.itemsize
    request = (2 << 30) | (size << 16) | (ord("E") << 8) | number
    fcntl.ioctl(fd, request, buffer, True)


def _has_codes(fd, event_type, *codes):
    word_bits = C.sizeof(C.c_ulong) * 8
    mask = array("L", [0]) * (max(codes) // word_bits + 1)
    _read_evdev(fd, 0x20 + event_type, mask)  # EVIOCGBIT
    return all(mask[code // word_bits] & (1 << (code % word_bits)) for code in codes)


class _Periodic(C.Structure):
    _fields_ = [("waveform", C.c_uint16), ("period", C.c_uint16),
                ("magnitude", C.c_int16), ("offset", C.c_int16),
                ("phase", C.c_uint16), ("envelope", C.c_uint16 * 4),
                ("custom_len", C.c_uint32), ("custom_data", C.POINTER(C.c_int16))]


class _Rumble(C.Structure):
    _fields_ = [("strong", C.c_uint16), ("weak", C.c_uint16)]


class _Union(C.Union):
    # Periodic is the largest/alignment-determining union member on Linux.
    _fields_ = [("periodic", _Periodic), ("rumble", _Rumble)]


class _Effect(C.Structure):
    _fields_ = [("type", C.c_uint16), ("id", C.c_int16), ("direction", C.c_uint16),
                ("trigger", C.c_uint16 * 2), ("replay", C.c_uint16 * 2), ("u", _Union)]


class RumbleOutput:
    def __init__(self, path, *, fd=None):
        self.fd = fd if fd is not None else os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.effect_id = -1
        self._uploaded = None

    def require_gamepad_rumble(self):
        """Check the gamepad and return its number of force-feedback slots."""
        if (not _has_codes(self.fd, evdev.EV_KEY, evdev.BTN_SOUTH)
                or not _has_codes(self.fd, evdev.EV_ABS, evdev.ABS_X, evdev.ABS_Y,
                                  evdev.ABS_Z, evdev.ABS_RZ)):
            raise OSError(errno.ENODEV, "selected evdev node is not the gamepad")
        if not _has_codes(self.fd, EV_FF, FF_RUMBLE):
            raise OSError(errno.EOPNOTSUPP, "selected gamepad does not support FF_RUMBLE")
        slots = array("i", [0])
        _read_evdev(self.fd, 0x84, slots)  # EVIOCGEFFECTS
        if slots[0] <= 0:
            raise OSError(errno.EOPNOTSUPP, "selected gamepad has no force-feedback slots")
        return slots[0]

    def _erase(self, effect_id):
        fcntl.ioctl(self.fd, (1 << 30) | (C.sizeof(C.c_int) << 16) | (ord('E') << 8) | 0x81,
                    effect_id)

    def clear_owned_effects(self, slots):
        """Reclaim effects left by a previous user of this open file description."""
        for effect_id in range(slots):
            try:
                # EVIOCRMFF checks ownership before stopping the effect.
                # An EV_FF stop by ID alone could stop another application's effect.
                self._erase(effect_id)
            except OSError as exc:
                if exc.errno not in (errno.EINVAL, errno.EACCES):  # empty or another owner
                    raise

    def play(self, strong, weak, duration_ms=150):
        """Start/update an effect; duration 0 holds until stop or fd closure."""
        if (any(type(v) is not int or not 0 <= v <= 65535 for v in (strong, weak))
                or type(duration_ms) is not int or not 0 <= duration_ms <= 65535):
            raise ValueError("invalid rumble magnitude or duration")
        wanted = strong, weak, duration_ms
        if self._uploaded != wanted:
            effect = _Effect()
            effect.type, effect.id = FF_RUMBLE, self.effect_id
            effect.replay[0] = duration_ms
            effect.u.rumble.strong, effect.u.rumble.weak = strong, weak
            data = bytearray(bytes(effect))
            fcntl.ioctl(self.fd, (1 << 30) | (C.sizeof(_Effect) << 16) | (ord('E') << 8) | 0x80, data, True)
            self.effect_id = _Effect.from_buffer_copy(data).id
            self._uploaded = wanted
        # Playback restarts the finite effect's stop timer. Re-upload only
        # when parameters change, avoiding redundant kernel effect updates.
        os.write(self.fd, struct.pack('llHHi', 0, 0, EV_FF, self.effect_id, 1))

    def stop(self):
        if self.fd is not None and self.effect_id >= 0:
            os.write(self.fd, struct.pack('llHHi', 0, 0, EV_FF, self.effect_id, 0))

    def close(self):
        try:
            self.stop()
            if self.effect_id >= 0 and self.fd is not None:
                self._erase(self.effect_id)
        finally:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
