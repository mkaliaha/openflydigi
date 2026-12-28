# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Nonblocking ALSA capture from the gadget's host-to-device PCM stream."""
import ctypes as c
import errno
import os

FRAME_BYTES = 8


class PollFD(c.Structure):
    _fields_ = [("fd", c.c_int), ("events", c.c_short), ("revents", c.c_short)]


def check(status):
    if status < 0:
        raise OSError(-status, os.strerror(-status))
    return status


class Capture:
    """One hardware PCM, no resampling, mixer, PipeWire or stdout buffering."""

    def __init__(self, card):
        self.lib = a = c.CDLL("libasound.so.2")
        a.snd_pcm_readi.restype = c.c_long  # snd_pcm_sframes_t
        self.pcm = c.c_void_p()
        self.buffer = c.create_string_buffer(768 * FRAME_BYTES)
        self.xruns = 0
        # SND_PCM_STREAM_CAPTURE, SND_PCM_NONBLOCK
        check(a.snd_pcm_open(c.byref(self.pcm), f"hw:{card},0".encode(), 1, 1))
        try:
            # S16_LE, RW_INTERLEAVED, 4 channels, 48 kHz, soft_resample=0, 12 ms.
            check(a.snd_pcm_set_params(self.pcm, 2, 3, 4, 48000, 0, 12000))
            poll = PollFD()
            if check(a.snd_pcm_poll_descriptors(self.pcm, c.byref(poll), 1)) != 1:
                raise RuntimeError("Expected a single hardware PCM descriptor")
            self.fd = poll.fd
            check(a.snd_pcm_start(self.pcm))
        except BaseException:
            self.close()
            raise

    def close(self):
        self.lib.snd_pcm_close(self.pcm)

    def read(self):
        n = self.lib.snd_pcm_readi(self.pcm, self.buffer, c.c_ulong(len(self.buffer) // FRAME_BYTES))
        if n == -errno.EAGAIN:
            return b""
        if n in (-errno.EPIPE, -errno.EBADFD):
            # Closing the host stream can stop the gadget PCM. Rearm it for
            # the next SET_INTERFACE, without waiting on the HID thread.
            self.xruns += 1
            check(self.lib.snd_pcm_prepare(self.pcm))
            check(self.lib.snd_pcm_start(self.pcm))
            return b""
        return self.buffer[:check(n) * FRAME_BYTES]
