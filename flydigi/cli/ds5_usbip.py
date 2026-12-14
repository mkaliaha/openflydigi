# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Present a physical controller as a virtual USB DualSense through vhci-hcd.

Apex 5 uses native force-trigger commands and rotary grip motors.
Apex 6 and Apex 6 Pro require --experimental-apex6 and --device. Both use
XInput gamepad input and render trigger effects as vibrations. The base model
uses rotary grips. The Pro streams stereo waveforms to its linear grips.

Start the USB/IP relay with sudo to attach the virtual controller. It drops
root before opening the physical pad. Add --motors to play the game's grip
audio and --haptics to meter USB audio channels. Use --hide-physical with
--device to hide the selected physical pad from newly launched games. See the
virtual DualSense sections in docs/guides/gaming.md for model-specific commands and Steam
launch options.

A sleeping or disconnected pad releases its virtual inputs. On reconnect,
Apex 5 reapplies saved trigger effects. Both Apex 6 models start with cleared
feedback and wait for fresh game output. Stop the relay with Ctrl-C or SIGTERM.
"""

import argparse
import math
import os
import sys

from .common import Effect, interrupt_on_stop, register, resolve, run
from flydigi import haptics as haptics_dsp, motion, registry, usbip
from flydigi.runtime.usbip_relay import serve


def log(msg):
    print(f"[ds5] {msg}", flush=True)


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dump", action="store_true",
                    help="print decoded effects, do not drive the Apex 5")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--desktop-log", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-motion", action="store_true",
                    help="disable gyro and accelerometer forwarding. Apex 6 independent "
                         "triggers still read raw input for analog travel")
    ap.add_argument("--gyro-scale", type=float, default=1.0)
    registry.add_device_argument(
        ap, help="select the physical pad for input and feedback, required on Apex 6 and Apex 6 Pro")
    ap.add_argument("--accel-scale", type=float, help="override the model's raw accelerometer scale")
    ap.add_argument("--haptics", action="store_true",
                    help="analyse the haptic stream and report peaks per channel")
    ap.add_argument("--motors", action="store_true",
                    help="drive the controller's grip motors from the haptic stream")
    ap.add_argument("--hide-physical", action="store_true",
                    help="hide the selected physical pad from newly launched games during emulation")
    ap.add_argument("--experimental-apex6", action="store_true",
                    help="enable Apex 6/6 Pro trigger vibration and grip rumble, with optional "
                         "haptic audio on linear or rotary grips (requires --device)")
    ap.add_argument("--fusion-triggers", action="store_true",
                    help="use shared Fusion vibration on Apex 6/6 Pro. Default independent Mode 4 "
                         "uses raw travel. Without raw input, active "
                         "triggers may behave as on/off buttons")
    ap.add_argument("--gain", type=float, default=haptics_dsp.USB_GAIN)
    ap.add_argument("--crossover", type=float, default=haptics_dsp.USB_CROSSOVER_HZ)
    ap.add_argument("--gate", type=float, default=haptics_dsp.GATE)
    ap.add_argument("--curve", type=float, default=haptics_dsp.CURVE)
    ap.add_argument("--stay-root", action="store_true",
                    help="do not drop back to the invoking user after the "
                         "attach (for debugging; the relay needs no privilege "
                         "once the port is up)")
    ap.add_argument("--verify", action="store_true",
                    help="read our own virtual pad back from evdev, to prove "
                         "input reaches the OS independently of any game")
    register(ap, execute, Effect.LIVE)
    args = ap.parse_args(argv)
    resolve(ap, args)
    return args.handler(args, ap, context)


def execute(args, ap, context):
    if args.fusion_triggers and not args.experimental_apex6:
        ap.error("--fusion-triggers requires --experimental-apex6")
    if args.hide_physical and not args.device:
        ap.error("--hide-physical requires --device")
    if args.experimental_apex6:
        if not args.device:
            ap.error("--experimental-apex6 requires --device (see flydigi-devices list)")
        if args.dump:
            ap.error("--dump cannot be combined with --experimental-apex6")
        if not 0 <= args.gain <= 4:
            ap.error("Apex 6 audio gain must be finite and between 0 and 4")
        if not math.isfinite(args.gyro_scale) or (args.accel_scale is not None and not math.isfinite(args.accel_scale)):
            ap.error("motion scales must be finite")
    elif args.accel_scale is None:
        args.accel_scale = motion.ACCEL_SCALE

    if os.geteuid() != 0:
        sys.exit("needs root: attaching to vhci is a privileged sysfs write.\n"
                 "  sudo tools/flydigi-ds5-usbip --haptics --motors\n"
                 "Root is given up again as soon as the attach is done, unless "
                 "--stay-root says otherwise.")

    with interrupt_on_stop():
        return serve(args, log)


def main(argv=None, context=None) -> int:
    return run(argv, context, command, errors=(OSError, RuntimeError, ValueError, registry.DeviceNotFound,
                                              usbip.UsbIpError))
