# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Listen for DualSenseX (DSX) UDP packets and drive the Apex 5 triggers.

Point any DSX-compatible game mod at 127.0.0.1:7878. Mods running under Proton
reach this listener unchanged, since Wine shares the host network stack.

    tools/flydigi-dsx                  # run
    tools/flydigi-dsx --dump           # decode packets, do not touch the pad
    tools/flydigi-dsx --forward 8787   # also relay datagrams onward
"""
import argparse
import os
import socket
import sys
import time

from .common import Effect, register, resolve, run
from flydigi import dsx, effects, identity
from flydigi import registry
from flydigi.device import DeviceNotFound


# See tools/flydigi-forza for why silence is reported at all.
SILENT_AFTER = 45.0


def log(msg):
    print(f"[dsx] {msg}", flush=True)


class DryRunController:
    def send(self, buf, wait=0.0):
        return []


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=dsx.DSX_PORT)
    ap.add_argument("--forward", type=int, default=None,
                    help=f"relay datagrams to this port (Flydigi uses {dsx.FORWARD_PORT})")
    ap.add_argument("--dump", action="store_true",
                    help="decode and print only, no HID writes")
    ap.add_argument("--quiet", action="store_true")
    registry.add_device_argument(ap)

    register(ap, execute, Effect.LIVE)
    args = ap.parse_args(argv)
    resolve(ap, args)
    return args.handler(args, ap, context)


def execute(args, ap, context):

    if args.dump:
        ctrl = DryRunController()
        log("dry run: no HID writes")
    else:
        try:
            ctrl = registry.open_capable_pad(args.device, "adaptive_triggers")
        except (DeviceNotFound, registry.DeviceBusy, identity.WrongDevice, OSError) as exc:
            sys.exit(str(exc))
        log(f"controller: {ctrl.path}")

    listener = dsx.Listener(ctrl, forward_port=args.forward,
                            verbose=not args.quiet and not args.dump)
    sock = dsx.listen(args.port)
    log(f"listening on 127.0.0.1:{args.port}")
    if args.forward:
        log(f"forwarding to 127.0.0.1:{args.forward}")

    total = applied = 0
    started = time.time()
    warned_silent = False
    try:
        while True:
            try:
                data, _ = sock.recvfrom(65535)
            except socket.timeout:
                # These packets come from a game-side mod, which this project
                # does not ship. Started by the daemon, an empty listener is
                # indistinguishable from a working one, so it says so once.
                if (not warned_silent and total == 0
                        and time.time() - started > SILENT_AFTER):
                    warned_silent = True
                    log(f"nothing received in {SILENT_AFTER:.0f}s -- these are "
                        f"sent by a mod inside the game; check it is installed "
                        f"and pointed at 127.0.0.1:{args.port}")
                continue
            total += 1
            if args.dump:
                parsed = dsx.parse(data)
                log(f"{len(data)}B -> {parsed if parsed else 'no trigger instructions'}")
                continue
            applied += listener.handle(data)
    except KeyboardInterrupt:
        log(f"stopping: {total} packets, {applied} effects applied")
    finally:
        listener.close()
        if not args.dump:
            try:
                result = effects.reset_triggers(ctrl)
                log(f"trigger reset acknowledgements: {result.summary()}")
            finally:
                ctrl.close()


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
