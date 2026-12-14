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

**A mode is 24 kB of frames, not a mode byte.** The dock has no effect
generator: it plays what it is given, so `light` computes every frame here and
uploads the lot, 487 packets for a fifty-frame effect and about five seconds.
Writing the byte alone leaves it cycling whatever was in its frame memory --
measured, and it looks like corruption rather than like nothing happening.

`default` is deliberately missing. Space Station does not compute that one
either: it uploads a file its installer ships, and this repository does not
have it. See flydigi/charger.py.
"""
import argparse
from dataclasses import replace
import sys

from .common import Effect, register, resolve, run
from flydigi import charger, device, registry
from flydigi.domain import cd2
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
        model = charger.name_for(entry["info"]["device_type"])
        name = entry["nickname"] or model or entry["product"] or "unknown"
        if model is None:
            name += f"  -- charger type {entry['info']['device_type']}, not a CD2"
        print(f"{entry['path']}  {entry['uid']}  "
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

    result = operations.upload(port, config)
    print(f"{args.mode}: {result.frames} frames, {result.packets} packets")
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
    if not args.cmd:
        ap.print_help()
        return 2

    effect = resolve(ap, args)
    try:
        if effect is Effect.INSPECT:
            return args.handler(args)
        dock, selected = registry.open_verified_legacy(selector(args), kind=registry.KIND_DOCK)
        with dock:
            return args.handler(CD2(dock, expected_uid=selected["uid"]), args)
    except ValueError as exc:
        print(f"bad value: {exc}", file=sys.stderr)
        return 2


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
    return run(argv, context, command,
               errors=(OSError, device.DeviceNotFound, device.DeviceBusy,
                       charger.ProtocolError, charger.WrongDock))
