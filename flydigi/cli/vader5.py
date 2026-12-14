# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Experimental configuration for Vader 5 Pro GPA6 (130, 7.2.2.8)."""
import argparse
from functools import partial
import json
from pathlib import Path
import sys

from .common import Effect, register, resolve, run
from flydigi import device, identity, registry
from flydigi.application import vader5_edit
from flydigi.application.restore import preview
from flydigi.application.settings import SettingChange, set_settings
from flydigi.codecs.gpa6.blocks import lighting_config
from flydigi.domain.vader5 import Config, inspect_mapping
from flydigi.domain.vader5_profile import Profile
from flydigi.drivers import restore as restores, vader5
from flydigi.drivers.settings import VaderSettings
from flydigi.storage import vader5 as recovery, vader5_library


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
        epilog="Tested in firmware emulation only. Apply can persist without Save. "
               "See docs/reference/vader5-cli.md for the edit format.")
    parser.add_argument("--device", metavar="SELECTOR", required=True, help=registry.DEVICE_HELP)
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show", help="inspect current settings, mapping, lighting and vibration",
                          allow_abbrev=False)
    register(show, inspect, Effect.INSPECT)
    show.add_argument("--preview", metavar="EDITS", help="show proposed JSON edits without writing")
    capture = sub.add_parser("backup", help="back up active RAM and global settings without changing slots",
                             allow_abbrev=False)
    register(capture, backup, Effect.FILE)
    capture.add_argument("file", metavar="NEW_FILE")
    capture.add_argument("--profile-only", action="store_true", help="export a portable profile without global settings")
    for command, help_text in (("apply", "apply a JSON edit file to active RAM"),
                               ("restore", "restore a backup to its original controller and slot"),
                               ("save", "request persistence of the current RAM including global settings"),
                               ("slot", "select a profile, which can persist pending changes to the outgoing slot")):
        write = sub.add_parser(command, help=help_text, allow_abbrev=False)
        handler = {"slot": switch, "save": save, "restore": restore, "apply": apply}[command]
        register(write, handler, Effect.SELECT if command == "slot" else write_effect)
        if command == "slot":
            write.add_argument("destination", type=int, choices=range(1, 5))
        elif command == "save":
            write.set_defaults(save=True)
        else:
            write.add_argument("file", metavar="EDITS" if command == "apply" else "BACKUP")
            write.add_argument("--save", action="store_true", help="also request persistence after verification")
        if command == "restore":
            write.add_argument("--profile-only", action="store_true",
                               help="copy a compatible profile or backup into the current slot, preserving globals")
        write.add_argument("--from-slot" if command == "slot" else "--slot", dest="slot",
                           type=int, choices=range(1, 5), required=True, help="expected current slot")
        write.add_argument("--recovery", type=Path, metavar="NEW_FILE",
                           help="choose the automatic pre-write backup path")
        write.add_argument("--yes", action="store_true", required=True,
                           help="allow experimental writes that may persist immediately")
    return parser


def write_effect(args):
    return Effect.SAVE if args.save else Effect.WRITE


def package_loader(args):
    if args.profile_only:
        return partial(vader5_library.load_package, allow_backup=True)
    return recovery.load_package


def command(argv, context):
    parser = build_parser()
    args = parser.parse_args(argv)
    effect = resolve(parser, args)
    args.device = args.device.strip()
    if not args.device:
        parser.error("--device needs a selector")
    # Decode external inputs before claiming a device.
    prepared = None
    if args.command == "restore":
        prepared = package_loader(args)(args.file)
    elif args.command == "apply":
        prepared = recovery.load_changes(args.file)
    elif args.command == "show" and args.preview is not None:
        prepared = recovery.load_changes(args.preview)

    target = registry.resolve_vader5(args.device)
    with registry.open_pad(target.observation.path) as ctrl:
        current = vader5.read_config(ctrl, expected_uid=target.uid)
        if effect in (Effect.SELECT, Effect.WRITE, Effect.SAVE):
            if current.cfg_id != args.slot - 1:
                raise ValueError(f"expected slot {args.slot}, found slot {current.cfg_id + 1}. No slot switch sent.")
        return args.handler(args, ctrl, current, prepared)


def show(config, preview):
    print(json.dumps({
        "uid": config.source["uid"], "slot": config.cfg_id + 1,
        "mock": config.source["mock"], "preview": preview,
        "settings": config.settings(), "lighting": lighting_config(config.lighting),
        "mapping": inspect_mapping(config.mapping.blob),
        "vibration": {target: config.vibration(target) for target in ("grips", "left", "right")},
    }, ensure_ascii=False, indent=2))


def inspect(args, ctrl, current, changes):
    if changes is not None:
        current = vader5_edit.edited(current, changes)
    show(current, changes is not None)


def backup(args, ctrl, current, prepared):
    if args.profile_only:
        vader5_library.export_config(args.file, Profile.from_config(current))
        print(f"Exported profile {current.cfg_id + 1} without global settings to {args.file}")
    else:
        recovery.export_config(args.file, current)
        print(f"Backed up {current.source['uid']} slot {current.cfg_id + 1} and global settings to {args.file}")


def switch(args, ctrl, current, prepared):
    if args.slot == args.destination:
        print(f"Profile {args.slot} is already active. No changes sent.")
        return
    uid = current.source["uid"]
    path = args.recovery or recovery.recovery_path()
    print(f"Backing up {uid} slot {args.slot} to {path} before switching. "
          "Switching can persist pending edits.", file=sys.stderr)
    selected = vader5.switch_slot(ctrl, args.destination - 1, expected_uid=uid,
                                  expected_config=current,
                                  publish_recovery=partial(recovery.publish_recovery, path))
    print(f"Verified active profile {selected.cfg_id + 1}.")


def apply(args, ctrl, current, changes):
    wanted = vader5_edit.edited(current, changes)
    write(args, ctrl, current, wanted, changes=changes)


def restore(args, ctrl, current, entry):
    review = preview(entry, current.freeze(), save=args.save)
    write(args, ctrl, current, Config.thaw(review.plan.wanted), review=review)


def save(args, ctrl, current, prepared):
    write(args, ctrl, current, current)


def write(args, ctrl, current, wanted, *, changes=None, review=None):
    if current.blocks() == wanted.blocks() and not args.save:
        if review is not None:
            review.verify(package_loader(args)(review.package.path), current.freeze())
        print("Already matches. No changes sent.")
        return
    uid = current.source["uid"]
    path = args.recovery or recovery.recovery_path()
    publish = partial(recovery.publish_recovery, path)
    issues = review.issues if review is not None else wanted.playback_issues()
    for issue in issues:
        print(issue.message, file=sys.stderr)
    print(f"Backing up {uid} slot {args.slot} to {path} before writing.", file=sys.stderr)
    if review is not None:
        restores.vader(ctrl, review, load=package_loader(args), publish_recovery=publish)
    elif changes is not None and set(changes) == {"settings"} and changes["settings"]:
        requests = tuple(SettingChange(uid, name, value)
                         for name, value in changes["settings"].items())
        port = VaderSettings(ctrl, current, publish_recovery=publish, save=args.save)
        result = set_settings(requests, port)
        if not result.confirmed:
            raise ValueError("unconfirmed setting readback")
    else:
        # Keep mixed edits under the same baseline, recovery file and Save.
        vader5.write_config(ctrl, wanted, expected_uid=uid, expected_slot=current.cfg_id,
                            expected_config=current, publish_recovery=publish, save=args.save)
    print("Verified active RAM. Playback is unconfirmed.")
    if args.save:
        print("Save acknowledged. Recheck after reconnect to verify persistence.")
    else:
        print("No Save requested. Applied edits may still persist.")


def main(argv=None, context=None) -> int:
    return run(argv, context, command, interrupt=130,
               errors=(device.DeviceNotFound, device.DeviceBusy, identity.WrongDevice, OSError, ValueError))
