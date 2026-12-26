# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""The CD2 charging dock: its four switches and its lighting.

    tools/flydigi-charger show                     # everything it will say
    tools/flydigi-charger list                     # every dock on the bus
    tools/flydigi-charger light pulse              # a mode at its own defaults
    tools/flydigi-charger light breath --colour ff0055 --brightness 80
    tools/flydigi-charger light rainbow --direction left --interval 4
    tools/flydigi-charger light close              # lights off, dock still on
    tools/flydigi-charger lighting-sync on
    tools/flydigi-charger power-display off
    tools/flydigi-charger fetch-stock 0            # print verified path
    tools/flydigi-charger check FILE.dat          # offline
    tools/flydigi-charger --device uid:UID send FILE.dat --restore-default

**A mode is 24 kB of frames, not a mode byte.** The dock has no effect
generator: it plays what it is given, so `light` computes every frame here and
uploads the lot, 487 packets for a fifty-frame effect and about five seconds.
Writing the byte alone leaves it cycling whatever was in its frame memory --
measured, and it looks like corruption rather than like nothing happening.

Use send with --restore-default for the dock's own verified stock mapping.
Without the flag, send writes the chosen animation as Custom. Both replace
the complete animation. Only the lighting header can be read back.
"""
import argparse
from dataclasses import replace
import sys

from .common import Effect, register, resolve, run, warn_download
from flydigi import charger, device, dock_stock, registry
from flydigi.domain import cd2
from flydigi.domain.dock import DockTarget
from flydigi.application import dock as operations
from flydigi.drivers.dock import CD2

SWITCHES = {switch.cli: switch for switch in cd2.SWITCHES}
MODES = {effect.name: effect for effect in cd2.EFFECTS if effect.mode != cd2.MODE_CUSTOM}
USES_DIRECTION = tuple(sorted(effect.name for effect in cd2.EFFECTS if effect.directional))


def parse_colour(text):
    value = text.strip().lstrip("#")
    if len(value) != 6:
        raise ValueError(f"{text!r} is not a six-digit hex colour")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def show(port):
    state = port.inspect()
    print(f"dock          {port.dock.path}")
    print(f"  firmware    {state.firmware or 'not reported'}")
    print(f"  model       {charger.name_for(state.device_type, state.usb_product)}")
    print(f"  device type {state.device_type}  chip {state.chip_type}")
    print(f"  uid         {state.uid}")
    print(f"  nickname    {state.nickname or '(none set)'}")
    print("  switches")
    for key, value in state.switches:
        item = cd2.SWITCH_BY_NAME[key]
        print(f"    {item.cli:<22} {'on' if value else 'off':<4} -- {item.help}")

    config = state.lights
    colours = " ".join(f"#{r:02x}{g:02x}{b:02x}" for r, g, b in config.colours)
    print("  lighting")
    print(f"    mode                 {cd2.MODE_NAMES.get(config.mode, config.mode)}")
    print(f"    brightness           {config.brightness}")
    print(f"    frame interval       {config.period}")
    print(f"    direction            {cd2.DIR_NAMES.get(config.direction, config.direction)}")
    print(f"    colours              {colours or '(none)'}")
    # The header is all a read returns. The frames are write-only, so what the
    # dock is actually playing cannot be read back off it.
    print("    frames               not readable -- command 20 answers the header only")

    if state.docked is None:
        print("  no status report in the last second")
    elif state.docked:
        print(f"  a controller is docked, battery "
              f"{charger.describe_battery(state.battery)}")
    else:
        print("  nothing docked")
    return 0


def listing(args):
    docks = registry.list_devices(registry.KIND_DOCK, deep=True)
    if not docks:
        print("no charging dock found", file=sys.stderr)
        return 1
    for entry in docks:
        if entry["info"] is None:
            print(f"{entry['path']}  {entry['product'] or '(unnamed)'}  "
                  f"-- did not answer")
            continue
        model = entry["model"]
        name = entry["nickname"] or model or entry["product"] or "unknown"
        if model is None:
            name += f"  -- charger type {entry['info']['device_type']}, not a CD2"
        print(f"{entry['path']}  {entry['uid']}  DeviceType {entry['device_type']}  "
              f"fw {entry['info']['firmware']}  {name}")
    return 0


def light(port, args):
    effect = MODES[args.mode]
    config = effect.preset

    if args.colour:
        wanted = effect.swatches
        if wanted == 0:
            print(f"{args.mode} ignores colour -- its generator does not read "
                  f"one", file=sys.stderr)
            return 2
        if len(args.colour) > wanted:
            print(f"{args.mode} uses {wanted} colour(s); {len(args.colour)} given",
                  file=sys.stderr)
            return 2
        config = replace(config, colours=tuple(parse_colour(c) for c in args.colour))
    if args.direction:
        if args.mode not in USES_DIRECTION:
            print(f"{args.mode} ignores direction -- only "
                  f"{' and '.join(USES_DIRECTION)} read it", file=sys.stderr)
            return 2
        config = replace(config, direction=cd2.DIRECTIONS[args.direction])
    if args.brightness is not None:
        low, high = cd2.BRIGHTNESS_MIN, cd2.BRIGHTNESS_MAX
        if not low <= args.brightness <= high:
            print(f"brightness is {low}..{high}", file=sys.stderr)
            return 2
        config = replace(config, brightness=args.brightness)
    if args.interval is not None:
        low, high = 1, effect.maximum
        if not low <= args.interval <= high:
            print(f"{args.mode}'s frame interval is {low}..{high} in Space "
                  f"Station", file=sys.stderr)
            return 2
        config = replace(config, period=args.interval)

    return upload(port, config, args.mode)


def fetch_stock(args):
    print(dock_stock.fetch(args.device_type, before_download=warn_download))
    return 0


def describe(source):
    cfg = source.lights
    frames = len(cfg.frames) // (3 * cd2.LED_COUNT)
    print(f"{charger.name_for(source.device_type)} (DeviceType {source.device_type})")
    print(f"{frames} frames, {cfg.period * cd2.PERIOD_MS} ms per frame, brightness {cfg.brightness}%")


def check(args):
    describe(dock_stock.load(args.file))
    print("Verified CD2 stock file and Default lighting payload.")
    return 0


def send(port, args):
    review = operations.review_stock(args.source, port.target, restore_default=args.restore_default)
    describe(review.source)
    mode = "Default" if review.restore_default else "Custom"
    target = review.target
    print(f"Replacing lighting on {charger.name_for(target.device_type, target.usb_product)} "
          f"(uid:{target.uid}, DeviceType {target.device_type}) as {mode}.", flush=True)
    return upload(port, review, mode)


def upload(port, request, mode):
    try:
        result = operations.upload(port, request)
    except KeyboardInterrupt:
        print("Lighting upload interrupted. The dock may hold a partial animation. "
              "Upload the whole animation again.", file=sys.stderr)
        return 130
    print(f"{mode}: {result.frames} frames, {result.packets} packets")
    after = result.observed
    print(f"dock now reports mode "
          f"{cd2.MODE_NAMES.get(after.mode, after.mode)}, "
          f"brightness {after.brightness}, interval {after.period}")
    if not result.header_confirmed:
        print("lighting unconfirmed by dock readback", file=sys.stderr)
        return 1
    return 0


def command(argv, context):
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n".join(__doc__.splitlines()[1:]))
    registry.add_device_argument(ap)
    # Kept as its own flag rather than folded into --device: it is what the
    # dock's own docs and this tool's help have said since before there was a
    # shared selector, and it takes the same values that selector does.
    ap.add_argument("--uid", metavar="SELECTOR",
                    help="the same thing as --device, under the name this tool "
                         "used first")
    sub = ap.add_subparsers(dest="cmd")

    register(sub.add_parser("show", help="everything the dock will report"), inspect, Effect.INSPECT)
    register(sub.add_parser("list", help="every dock on the bus"), listing, Effect.INSPECT)

    fetch = sub.add_parser("fetch-stock", help="reuse or download a verified CD2 mapping from Flydigi")
    fetch.add_argument("device_type", type=int, choices=sorted(dock_stock.MAPPINGS))
    register(fetch, fetch_stock, Effect.FILE)
    verify = sub.add_parser("check", help="check a CD2 .dat file and its lighting payload offline")
    verify.add_argument("file")
    register(verify, check, Effect.OFFLINE)
    upload = sub.add_parser("send", help="replace dock lighting with a verified CD2 animation as Custom")
    upload.add_argument("file")
    upload.add_argument("--restore-default", action="store_true",
                        help="restore Default instead, requiring this dock's exact edition")
    register(upload, send, Effect.WRITE)

    lit = sub.add_parser("light", help="set a lighting mode")
    lit.add_argument("mode", choices=sorted(MODES))
    lit.add_argument("--colour", "--color", action="append", metavar="RRGGBB",
                     help="repeat for a mode that takes two")
    lit.add_argument("--brightness", type=int, metavar="1-100")
    lit.add_argument("--interval", type=int, metavar="N",
                     help="frame interval; bigger is slower")
    lit.add_argument("--direction", choices=sorted(cd2.DIRECTIONS))

    register(lit, light, Effect.WRITE)
    for item in cd2.SWITCHES:
        switch = sub.add_parser(item.cli, help=item.help)
        switch.add_argument("value", choices=("on", "off"))
        register(switch, toggle, Effect.WRITE)

    args = ap.parse_args(argv)
    if args.device is not None and args.uid is not None:
        ap.error("select the dock with either --device or --uid")
    if not args.cmd:
        ap.print_help()
        return 2

    effect = resolve(ap, args)
    try:
        if effect in (Effect.INSPECT, Effect.FILE, Effect.OFFLINE):
            return args.handler(args)
        if args.cmd == "send":
            args.source = dock_stock.load(args.file)
        dock, selected = registry.open_verified_legacy(
            selector(args), kind=registry.KIND_DOCK, require_unique=True)
        with dock:
            target = DockTarget(selected["uid"], selected["device_type"], selected.get("usb_product"))
            return args.handler(CD2(dock, expected_uid=target.uid, target=target), args)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1 if effect in (Effect.FILE, Effect.OFFLINE) else 2


def selector(args):
    return args.device if args.device is not None else args.uid


def inspect(args):
    dock, selected = registry.open_verified_legacy(selector(args), kind=registry.KIND_DOCK)
    with dock:
        return show(CD2(dock, expected_uid=selected["uid"]))


def toggle(port, args):
    change = cd2.SwitchChange(SWITCHES[args.cmd].name, args.value == "on")
    result = operations.set_switch(port, change)
    state = "on" if result.value else "off"
    print(f"{args.cmd} is {state}")
    if not result.confirmed:
        print(f"{args.cmd} unconfirmed by dock readback", file=sys.stderr)
        return 1
    return 0


def main(argv=None, context=None) -> int:
    return run(argv, context, command, interrupt=130,
               errors=(OSError, device.DeviceNotFound, device.DeviceBusy,
                       charger.ProtocolError, charger.WrongDock))
