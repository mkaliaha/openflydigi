# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Drive Apex 5 adaptive triggers from Forza telemetry.

In game: HUD and Gameplay -> Data Out -> ON, IP 127.0.0.1, port 5300.
Works with the game under Proton -- Wine shares the host loopback.

    tools/flydigi-forza                 # run
    tools/flydigi-forza --dump          # print telemetry only, no HID writes
"""
import argparse
import os
import socket
import sys
import time

from .common import Effect, register, resolve, run
from flydigi import effects, forza, games, identity
from flydigi import registry
from flydigi.device import DeviceNotFound

DEFAULT_CONFIG = games.data_path("configs/forza.json")


# How long to wait before saying that no telemetry has arrived. Long enough to
# cover loading into a session, short enough to notice before a race is over.
SILENT_AFTER = 45.0


def log(msg):
    print(f"[forza] {msg}", flush=True)


class DryRunController:
    def send(self, buf, wait=0.0):
        return []


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=forza.FORZA_DATA_OUT_PORT)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--dump", action="store_true",
                    help="print telemetry, do not touch the controller")
    ap.add_argument("--quiet", action="store_true", help="do not log each effect")
    ap.add_argument("--accept", action="append", metavar="LEN:OFFSET", default=[],
                    help="treat datagrams of LEN bytes as telemetry with the given "
                         "post-sled offset, e.g. --accept 331:12. Use when a newer "
                         "Forza ships a packet size we do not know yet")
    registry.add_device_argument(ap)

    register(ap, execute, Effect.LIVE)
    args = ap.parse_args(argv)
    resolve(ap, args)
    return args.handler(args, ap, context)


def execute(args, ap, context):

    for spec in args.accept:
        try:
            length, offset = (int(x) for x in spec.split(":", 1))
        except ValueError:
            sys.exit(f"--accept expects LEN:OFFSET, got {spec!r}")
        forza.BUFFER_OFFSETS[length] = offset
        log(f"accepting {length}-byte packets with offset {offset}")

    try:
        config = forza.load_config(args.config)
    except (OSError, ValueError) as exc:
        ap.exit(1, f"Could not read {args.config}: {exc}\n")
    log(f"{len(config.get('actions') or [])} rules from {os.path.basename(args.config)}")

    if args.dump:
        ctrl = DryRunController()
        log("dry run: no HID writes")
    else:
        try:
            ctrl = registry.open_capable_pad(args.device, "adaptive_triggers")
        except (DeviceNotFound, registry.DeviceBusy, identity.WrongDevice, OSError) as exc:
            sys.exit(str(exc))
        log(f"controller: {ctrl.path}")

    engine = forza.Engine(config, ctrl, verbose=not args.quiet and not args.dump)
    sock = forza.listen(args.port)
    log(f"listening on 127.0.0.1:{args.port} -- enable Data Out in game")

    packets = 0
    unknown = set()
    last_report = started = time.monotonic()
    warned_silent = False
    try:
        while True:
            sock.settimeout(engine.receive_timeout())
            try:
                data, _ = sock.recvfrom(2048)
            except socket.timeout:
                engine.flush_pending()
                # A listener that has heard nothing looks exactly like one
                # that is working. It matters more now that the daemon starts
                # this unattended: nobody is watching a terminal, so silence
                # has to announce itself once.
                if (not warned_silent and packets == 0
                        and time.monotonic() - started > SILENT_AFTER):
                    warned_silent = True
                    log(f"nothing received in {SILENT_AFTER:.0f}s -- the game "
                        f"has to be told to send it: Settings -> HUD and "
                        f"Gameplay -> Data Out On, IP 127.0.0.1, port "
                        f"{args.port}")
                continue
            packet = forza.parse(data)
            if packet is None:
                engine.flush_pending()
                if len(data) not in unknown:
                    unknown.add(len(data))
                    log(f"unknown packet size {len(data)} -- telemetry IS arriving, "
                        f"but this format is not known")
                    log(f"    known sizes: {sorted(forza.BUFFER_OFFSETS)}. The sled "
                        f"(first 232 bytes) is stable across versions, so try:")
                    log(f"    --accept {len(data)}:{len(data) - 312}  "
                        f"(then check gear/speed look sane in --dump)")
                continue
            packets += 1
            if packets == 1:
                log(f"telemetry flowing ({len(data)}-byte format)")
            if args.dump:
                if packet["IsRaceOn"] and time.monotonic() - last_report >= 0.5:
                    last_report = time.monotonic()
                    log(
                        f"gear={packet['Gear']} speed={packet['Speed']:.1f} "
                        f"accel={packet['Accelerator']} brake={packet['Brake']} "
                        f"slipRR={packet['TireSlipRatioRearRight']:+.2f}"
                    )
                continue
            engine.feed(packet)
    except KeyboardInterrupt:
        log(f"stopping after {packets} packets")
    finally:
        if not args.dump:
            try:
                result = effects.reset_triggers(ctrl)
                log(f"trigger reset acknowledgements: {result.summary()}")
            finally:
                ctrl.close()


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
