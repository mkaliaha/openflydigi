# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Present the Apex 5 to games as a DualSense, and translate its effects back.

    Apex 5 ──evdev──► relay ──► virtual DualSense (uhid) ──► game
                        ▲                                    │
                        └────── DS5 output reports ◄──────────┘
                        │       (trigger effects, rumble)
                        ▼
                  Flydigi cmd 81 / 0x12

For the 15 games that natively speak DualSense. Games see a real DualSense --
the kernel's hid-playstation driver binds to it and builds the usual device
tree.

    tools/flydigi-ds5              # run
    tools/flydigi-ds5 --dump       # decode effects, do not drive the pad

To hide the selected physical controller while the relay runs, use
    sudo tools/flydigi-ds5 --device uid:YOUR_UUID --hide-physical

With masking off, SDL games can filter every controller with the Apex 5 USB ID
using these launch options.
    SDL_GAMECONTROLLER_IGNORE_DEVICES=0x37d7/0x2501 SDL_JOYSTICK_IGNORE_DEVICES=0x37d7/0x2501 %command%
"""
import argparse

from .common import Effect, interrupt_on_stop, register, resolve, run
from flydigi import motion, registry, uhid
from flydigi.runtime.uhid_relay import serve


def log(msg):
    print(f"[ds5] {msg}", flush=True)


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dump", action="store_true",
                    help="print decoded effects, do not drive the Apex 5")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--no-motion", action="store_true",
                    help="do not enable the vendor motion stream (no gyro)")
    ap.add_argument("--gyro-scale", type=float, default=1.0,
                    help="scale factor applied to gyro values; tune by feel")
    registry.add_device_argument(
        ap, help="which pad to relay, on a desk with more than one. It pins both\n                 halves -- the input node and the vendor node -- to one physical\n                 device, since two Apex 5s are identical to every other filter")
    ap.add_argument("--accel-scale", type=float, default=motion.ACCEL_SCALE,
                    help=f"scale factor applied to accelerometer values "
                         f"(default {motion.ACCEL_SCALE:.3f}, derived from the "
                         f"DualSense calibration we advertise)")
    ap.add_argument("--hide-physical", action="store_true",
                    help="hide this physical pad during emulation (requires sudo and --device)")
    register(ap, execute, Effect.LIVE)
    args = ap.parse_args(argv)
    resolve(ap, args)
    return args.handler(args, ap, context)


def execute(args, ap, context):
    if args.hide_physical and not args.device:
        ap.error("--hide-physical requires --device")

    # Turn SIGTERM into the same clean shutdown as Ctrl-C. Without this, being
    # killed leaves the controller streaming raw data and any trigger effect
    # still applied, because the cleanup below never runs.
    with interrupt_on_stop():
        return serve(args, log)


def main(argv=None, context=None) -> int:
    return run(argv, context, command, errors=(OSError, RuntimeError, ValueError, registry.DeviceNotFound,
                                              uhid.UHIDError))
