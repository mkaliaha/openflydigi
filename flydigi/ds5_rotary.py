# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""USB DualSense grip audio and HID levels for Apex 6 rotary motors."""
import errno
import math

from . import evdev, evdev_rumble, haptics


def open_rumble(input_path, hidraw_path):
    """Open the selected gamepad's FF_RUMBLE fd; either path can move on reconnect."""
    root = evdev.usb_device_of_hidraw(hidraw_path)
    if not input_path or not root:
        raise OSError(errno.ENODEV, "selected controller has no USB gamepad")
    output = evdev_rumble.RumbleOutput(input_path)
    try:
        if (not evdev.input_belongs_to(output.fd, input_path, root)
                or evdev.usb_device_of_hidraw(hidraw_path) != root):
            raise OSError(errno.ENODEV, "selected gamepad changed while opening rumble")
        output.require_gamepad_rumble()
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

    def reset_filter(self):
        self.audio.reset()

    def write(self, pcm, rumble):
        """Send the latest combined USB audio and HID levels to the selected gamepad."""
        levels = haptics.mix_rumble(rumble, self.audio.update(pcm))
        if levels != self.playing:
            if any(levels):
                self.output.play(levels[0] * 257, levels[1] * 257, duration_ms=0)
            else:
                self.output.stop()
            self.playing = levels
