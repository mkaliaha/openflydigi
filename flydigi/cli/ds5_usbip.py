# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Present a physical controller as a virtual USB DualSense through vhci-hcd.

Apex 5 uses native force-trigger commands and rotary grip motors.
Apex 6 and Apex 6 Pro require --experimental-apex6 and --device. Both use
XInput gamepad input and render trigger effects as vibrations. The base model
uses rotary grips. The Pro streams stereo waveforms to its linear grips.

By default start a proxy and its controller client. --proxy-only keeps just
the virtual device and optional mask. --attach connects a controller to an
existing proxy by full UUID. A client can quit without removing the proxy.

Approve the prompt to attach the virtual controller or start with sudo.
The relay runs as your user. Add --motors to play the game's grip
audio and --haptics to meter USB audio channels. Use --hide-physical with
--device to hide the selected physical pad from newly launched games. See the
virtual DualSense sections in docs/guides/gaming.md for model-specific commands and Steam
launch options.

A sleeping or disconnected pad releases its virtual inputs. On reconnect,
Apex 5 reapplies saved trigger effects. Both Apex 6 models start with cleared
feedback and wait for fresh game output. Stop the relay with Ctrl-C or SIGTERM.
"""

import argparse
from contextlib import contextmanager
from functools import partial
import math
import os
import subprocess

from .common import Effect, interrupt_on_stop, register, resolve, run
from flydigi import ds5_session, dsmode, haptics as haptics_dsp, motion, registry, usbip
from flydigi.runtime.usbip_relay import serve


def log(msg):
    try:
        print(f"[ds5] {msg}", flush=True)
    except OSError:
        pass  # Losing a terminal must not interrupt cleanup.


def command(argv, context):
    # Resolve the selector once. Only controller options travel to the child.
    launcher = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    mode = launcher.add_mutually_exclusive_group()
    mode.add_argument("--proxy-only", action="store_true", help="serve USB/IP without launching a controller")
    mode.add_argument("--attach", action="store_true", help="connect to a running proxy by full UUID")
    registry.add_device_argument(
        launcher, help="select the physical pad for input and feedback, required on Apex 6 and Apex 6 Pro")
    launcher.add_argument("--desktop-log", action="store_true", help=argparse.SUPPRESS)
    launcher.add_argument("--replace", type=int, help=argparse.SUPPRESS)
    launcher.add_argument("--hide-physical", action="store_true",
                          help="hide the selected physical pad from newly launched games during emulation")
    launcher.add_argument("--experimental-apex6", action="store_true",
                          help="enable Apex 6/6 Pro trigger vibration and grip rumble, with optional "
                               "haptic audio on linear or rotary grips (requires --device)")
    ap = argparse.ArgumentParser(parents=[launcher], description=__doc__, allow_abbrev=False,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dump", action="store_true",
                    help="print decoded effects, do not drive the Apex 5")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--no-motion", action="store_true",
                    help="disable gyro and accelerometer forwarding. Apex 6 independent "
                         "triggers still read raw input for analog travel")
    ap.add_argument("--gyro-scale", type=float, default=1.0)
    ap.add_argument("--accel-scale", type=float, help="override the model's raw accelerometer scale")
    ap.add_argument("--haptics", action="store_true",
                    help="analyse the haptic stream and report peaks per channel")
    ap.add_argument("--motors", action="store_true",
                    help="drive the controller's grip motors from the haptic stream")
    ap.add_argument("--adjustable-triggers", action="store_true",
                    help="use OpenFlydigi adjustable triggers on Apex 5 (experimental). "
                         "The default is Flydigi Space Station.")
    ap.add_argument("--fusion-triggers", action="store_true",
                    help="use shared Fusion vibration on Apex 6/6 Pro. Default independent Mode 4 "
                         "uses raw travel. Without raw input, active "
                         "triggers may behave as on/off buttons")
    ap.add_argument("--gain", type=float, default=haptics_dsp.USB_GAIN)
    ap.add_argument("--crossover", type=float, default=haptics_dsp.USB_CROSSOVER_HZ)
    ap.add_argument("--gate", type=float, default=haptics_dsp.GATE)
    ap.add_argument("--curve", type=float, default=haptics_dsp.CURVE)
    ap.add_argument("--verify", action="store_true",
                    help="read our own virtual pad back from evdev, to prove "
                         "input reaches the OS independently of any game")
    register(ap, execute, Effect.LIVE)
    args = ap.parse_args(argv)
    resolve(ap, args)
    _, controller_args = launcher.parse_known_args(argv)
    if args.proxy_only and controller_args:
        ap.error(f"{controller_args[0]} requires a controller and cannot be used with --proxy-only")
    return args.handler(args, ap, controller_args)


def execute(args, ap, controller_args):
    if args.replace is not None and (not args.attach or args.replace <= 0):
        ap.error("--replace requires --attach and a controller PID")
    if args.attach and (not ds5_session.full_selector(args.device) or args.hide_physical):
        ap.error("--attach requires a full --device uid: selector and uses the existing mask")
    if args.adjustable_triggers and args.experimental_apex6:
        ap.error("--adjustable-triggers is only available on Apex 5")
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

    if os.geteuid() == 0:
        raise RuntimeError("The DualSense relay must run as a regular user")

    native = args.experimental_apex6 or (args.proxy_only and ds5_session.APEX6.accepts(args.device))
    route = ds5_session.APEX6 if native else ds5_session.LEGACY
    with interrupt_on_stop():
        if args.attach:
            route.validate(args.device, fusion_triggers=args.fusion_triggers,
                           adjustable_triggers=args.adjustable_triggers)
            try:
                return attach(args, route)
            except KeyboardInterrupt:
                return 0
        if args.desktop_log:
            controller_args.append("--desktop-log")
        launch = None if args.proxy_only else partial(initial_controller, controller_args, route)
        return serve(args, log, route=route, launch=launch)


@contextmanager
def initial_controller(controller_args, route, selector):
    argv = [dsmode.RELAY, *dsmode.attach_args(selector, route), *controller_args]
    proc = subprocess.Popen(argv, start_new_session=True)
    try:
        yield proc
    finally:
        # The proxy already allowed the attached client to clean up on EOF.
        # Only escalate for our own child within the remaining Stop budget.
        for action, timeout in ((None, .25), (proc.terminate, 1), (proc.kill, .5)):
            if action is not None:
                action()
            try:
                proc.wait(timeout=timeout)
                break
            except subprocess.TimeoutExpired:
                continue
        else:
            log(f"Controller {proc.pid} still exiting after SIGKILL. Releasing USB.")


def attach(args, route):
    from flydigi.runtime import controller_relay, legacy_relay, relay_client

    selector = args.device.lower()
    if args.replace is not None:
        dsmode.stop_controller(selector, args.replace)
    with relay_client.connect(selector, meter=args.haptics) as client, ds5_session.controller(
            selector, route=route, motors=args.motors, fusion_triggers=args.fusion_triggers,
            adjustable_triggers=args.adjustable_triggers, restartable=args.desktop_log) as publish:
        if client.nodes is None:
            log("games: set " + dsmode.ignore_devices(route))
        meter = controller_relay.Haptics() if args.haptics else None
        if args.experimental_apex6:
            from flydigi import ds5_apex6
            return ds5_apex6.run(args, log, meter, client, publish)
        from flydigi.runtime.adjustable_triggers import adjustable
        from flydigi.runtime.legacy_feedback import space_station
        log(f"Apex 5 trigger renderer: {ds5_session.apex5_renderer_name(args.adjustable_triggers)}")
        return legacy_relay.run(args, log, meter, client, publish,
                                renderer=adjustable if args.adjustable_triggers else space_station)


def main(argv=None, context=None) -> int:
    return run(argv, context, command, errors=(OSError, RuntimeError, ValueError, registry.DeviceNotFound,
                                              usbip.UsbIpError))
