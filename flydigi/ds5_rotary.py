# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""USB DualSense grip audio and HID levels for Apex 6 rotary motors."""
import errno
import math

from . import evdev, evdev_rumble, haptics

# The mask owner retains the evdev handle if the client dies. Renew a held
# level halfway through a finite effect so the kernel can stop it on its own.
HOLD_MS = 150


def open_rumble(input_path, hidraw_path, *, nodes=None):
    """Open the selected gamepad's FF_RUMBLE fd; either path can move on reconnect."""
    root = evdev.usb_device_of_hidraw(hidraw_path)
    if not input_path or not root:
        raise OSError(errno.ENODEV, "selected controller has no USB gamepad")
    output = (evdev_rumble.RumbleOutput(input_path) if nodes is None else
              evdev_rumble.RumbleOutput(input_path, fd=nodes.rumble_fd(input_path)))
    try:
        if (not evdev.input_belongs_to(output.fd, input_path, root)
                or evdev.usb_device_of_hidraw(hidraw_path) != root):
            raise OSError(errno.ENODEV, "selected gamepad changed while opening rumble")
        slots = output.require_gamepad_rumble()
        if nodes is not None:
            output.clear_owned_effects(slots)
        return output
    except BaseException:
        output.close()
        raise


class RotaryGrips:
    def __init__(self, output, *, gain, crossover, gate, curve):
        if not (math.isfinite(crossover) and crossover > 0 and 0 <= gate <= 1
                and math.isfinite(curve) and curve > 0):
            raise ValueError("expected positive finite crossover and curve, and gate between 0 and 1")
        self.output = output
        self.audio = haptics.UsbRumble(gain=gain, crossover=crossover, gate=gate, curve=curve)
        self.playing = (0, 0)
        self.refresh_at = 0.0

    def reset_filter(self):
        self.audio.reset()

    def write(self, pcm, rumble, now):
        """Send the latest combined USB audio and HID levels to the selected gamepad."""
        levels = haptics.mix_rumble(rumble, self.audio.update(pcm))
        if any(levels):
            if levels == self.playing and now < self.refresh_at:
                return
            self.output.play(levels[0] * 257, levels[1] * 257, duration_ms=HOLD_MS)
            self.refresh_at = now + HOLD_MS / 2000
        elif any(self.playing):
            self.output.stop()
        self.playing = levels
