# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Every Flydigi device attached, and what to call each one.

    tools/flydigi-devices list                       # the bus, one line each
    tools/flydigi-devices show                       # the first device, in full
    tools/flydigi-devices show --device Couch        # a particular one
    tools/flydigi-devices name "Sofa" --device Couch # rename it
    tools/flydigi-devices vader5-snapshot FILE --device SELECTOR

Use `show` for the node, UID, reported address and nickname. Commands that
use the registry accept these selectors, including an unambiguous UID prefix.

Only `name` writes to the device. It asks for confirmation unless given --yes.
Apex 6 nickname writes are unavailable. CD2 writes need hardware verification.

To list mock devices alongside attached hardware, run

    FLYDIGI_MOCK_BUS='pad,pad:f5=Couch,dock=Shelf' tools/flydigi-devices list

See flydigi/mock/__init__.py for the longer, editable form.
"""
import argparse
import sys

from .common import Effect, register, resolve, run
from flydigi import charger, device, identity, mock, motion, registry


def kinds_from(args):
    if args.pads:
        return (registry.KIND_PAD,)
    if args.docks:
        return (registry.KIND_DOCK,)
    return registry.KINDS


def listing(args, context):
    note = mock.summary()
    if note:
        print(note)
    found = registry.list_devices(kinds_from(args), deep=True)
    if not found:
        print("nothing attached -- a sleeping pad has left the USB bus "
              "entirely, so press a button", file=sys.stderr)
        return 1
    width = max(len(registry.key(e)) for e in found)
    for entry in found:
        print(f"{registry.key(entry):<{width}}  {registry.describe(entry)}")
    return 0


def show(args, context):
    entry = registry.find(args.device, kinds_from(args))
    print(f"{registry.label(entry)}")
    print(f"  kind        {entry['kind']}"
          + ("   (on the mock bus, not real hardware)" if entry["mock"] else ""))
    print(f"  node        {entry['path']}")
    print(f"  product     {entry['product'] or '(unnamed)'}")
    print(f"  model       {entry['model'] or 'unrecognised'}"
          f"   device type {entry['device_type']}")
    print(f"  uid         {entry['uid'] or '(no answer)'}")
    if entry["kind"] == registry.KIND_PAD:
        # Named as what it is: all-zero on the pad measured here, so a blank
        # line would read as a bug rather than as the finding it is.
        print(f"  address     {entry['mac'] or 'not reported by this pad'}")
    print(f"  nickname    {entry['nickname'] or '(none set)'}")
    print(f"  firmware    {entry['firmware'] or 'not reported'}")
    if entry["battery"] is not None:
        charge = ("charging" if entry["charging"]
                  else "{}/{}".format(entry["battery"], entry.get("battery_steps", motion.MAX_LEVEL)))
        print(f"  battery     {charge}   over {entry['connect_type']}")
    print(f"  selector    {registry.key(entry)}")
    if entry.get("vader5_gpa6"):
        print("  -- Vader 5 Pro GPA6: use flydigi-vader5 for experimental configuration")
    elif entry.get("experimental"):
        grips = entry.get("features", {}).get("haptic_grip", False)
        print("  -- experimental Apex 6: " + ("opt-in grip waveforms available"
                                              if grips else "no linear grips reported"))
        print("  -- configuration writes are refused; see tools/flydigi-apex6")
    elif not entry["supported"]:
        print("  -- this project does not drive it; writes are refused")
    if entry["error"]:
        print(f"  -- {entry['error']}")
    return 0


def vader5_snapshot(args, context):
    from ..drivers import vader5
    from ..storage import packages
    if not args.device.strip():
        raise ValueError("Select the Vader 5 Pro with --device")
    target = registry.resolve_vader5(args.device)
    with registry.open_pad(target.observation.path) as ctrl:
        data = vader5.snapshot(ctrl, expected_uid=target.uid)
    try:
        packages.publish(args.file, data)
    except FileExistsError:
        raise ValueError(f"{args.file} already exists. Choose a new file.") from None
    print(f"Captured active RAM for slot {data['active_slot'] + 1} in {args.file}. "
          "Diagnostic snapshot only. Restore is unavailable.")
    return 0


def name(args, context):
    entry = registry.find(args.device, kinds_from(args))
    uid = registry.require_legacy_uid(entry["uid"])
    what = registry.label(entry)
    if not args.yes:
        print(f"Naming {what} ({entry['path']}) {args.nickname!r}.")
        print("The pad stores this until it is named again; there is no way to "
              "clear it back to\nthe bytes it shipped with.")
        if context.prompt("Go ahead? [y/N] ").strip().lower() not in ("y", "yes"):
            print("nothing sent")
            return 1
    handle, _ = registry.open_verified_legacy(
        entry["path"], kind=entry["kind"], expected_uid=uid)
    with handle, handle.claim():
        registry.verify_legacy(handle, kind=entry["kind"], expected_uid=uid)
        if entry["kind"] == registry.KIND_DOCK:
            written = charger.write_nickname(handle, args.nickname)
        else:
            written = identity.write_nickname(handle, args.nickname,
                                              reference=args.reference)
    if written == args.nickname:
        print(f"{what} is now {written!r}")
        return 0
    print(f"the write was acknowledged and the device reads back {written!r}, "
          f"not {args.nickname!r}", file=sys.stderr)
    return 1


def command(argv, context):
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n".join(__doc__.splitlines()[1:]))

    # One shared parent, so `--device`, `--pads` and `--docks` may be written
    # after the subcommand -- which is where a hand puts them -- and mean the
    # same thing in every one of them.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--pads", action="store_true", help="controllers only")
    common.add_argument("--docks", action="store_true",
                        help="charging docks only")
    registry.add_device_argument(common)
    sub = ap.add_subparsers(dest="cmd")

    devices = sub.add_parser("list", parents=[common],
                   help="every device on the bus, one line each")
    details = sub.add_parser("show", parents=[common],
                   help="everything one device will say")

    snapshot = sub.add_parser("vader5-snapshot",
                              help="capture active RAM on Vader 5 Pro GPA6 7.2.2.8 without changing profiles")
    snapshot.add_argument("file", metavar="FILE", help="new diagnostic JSON file")
    snapshot.add_argument("--device", metavar="SELECTOR", required=True, help=registry.DEVICE_HELP)

    rename = sub.add_parser("name", parents=[common],
                            help="give a device a nickname")
    rename.add_argument("nickname")
    rename.add_argument("--yes", action="store_true", help="do not ask first")
    rename.add_argument("--reference", action="store_true",
                        help="send Flydigi's own bytes, checksum bug included. "
                             "The pad stores the name with its second "
                             "character overwritten, which is what Space "
                             "Station does to it")

    register(devices, listing, Effect.INSPECT)
    register(details, show, Effect.INSPECT)
    register(snapshot, vader5_snapshot, Effect.FILE)
    register(rename, name, Effect.WRITE)
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 2
    resolve(ap, args)
    return args.handler(args, context)


def main(argv=None, context=None) -> int:
    return run(argv, context, command, interrupt=130,
               errors=(device.DeviceNotFound, device.DeviceBusy, identity.WrongDevice,
                       identity.NicknameRefused, charger.ProtocolError,
                       charger.WrongDock, ValueError, OSError, EOFError))
