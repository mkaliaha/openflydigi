# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Read and edit the button-remapping profiles stored in the pad.

    tools/flydigi-mapping list
    tools/flydigi-mapping show 0
    tools/flydigi-mapping set 0 m1 a --save
    tools/flydigi-mapping clear 0 m1 --save
    tools/flydigi-mapping rename 3 "Racing" --save
    tools/flydigi-mapping apply 1
    tools/flydigi-mapping backup 0 profile0.bin
    tools/flydigi-mapping restore 0 profile0.bin --save
    tools/flydigi-mapping backup 0 profile-with-macros.bin --packed
    tools/flydigi-mapping restore 0 profile-with-macros.bin --replace-macros --save
    tools/flydigi-mapping macros 0
    tools/flydigi-mapping macro-record 0 m1 --seconds 8 --save
    tools/flydigi-mapping macro-set 0 m2 press:a wait:80 release:a --save
    tools/flydigi-mapping macro-clear 0 m1 --save
    tools/flydigi-mapping gyro 0 right --key m1 --sensitivity 60 --save

Edits land in working memory. Use --save to commit them to flash for
macro playback. Use backup --packed to include a separate macro store.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
import sys
import tempfile

from .. import device, factory_config, identity, macros as macro_recorder, registry
from ..application import legacy_import, legacy_profiles as profiles
from ..codecs import legacy
from ..codecs.legacy import keys as buttons, macros as macro_codec, motion as gyro
from ..domain import controls
from ..drivers.legacy_sessions import LegacyProfiles
from ..storage import legacy_profiles as profile_files
from .common import Context, Effect, register, resolve, run

MACRO_TYPES = {"once": macro_codec.MACRO_ONCE,
               "held": macro_codec.MACRO_WHILE_HELD,
               "toggle": macro_codec.MACRO_TOGGLE}

# Short names for MOTION_TARGETS, whose own are two words. Mouse is absent
# because the pad cannot do it -- see controls.MOTION_TARGETS.
GYRO_TARGETS = {"off": controls.MOTION_OFF,
                "left": controls.MOTION_LEFT_STICK,
                "right": controls.MOTION_RIGHT_STICK}


def describe(config, code=None):
    remapped = config.remapped(buttons.keys_for(code))
    if not remapped:
        return "default"
    parts = []
    for key, (target, mode, frequency) in sorted(remapped.items()):
        label = f"{key}->{target}"
        if frequency:
            label += f" turbo/{frequency}"
            label += "(hold)" if mode == buttons.TURBO_WHILE_HELD else "(toggle)"
        parts.append(label)
    return ", ".join(parts)


def describe_motion(config):
    """The gyro mapping as one line."""
    motion = config.motion()
    target = controls.MOTION_TARGETS.get(motion["target"], motion["target"])
    if motion["target"] == controls.MOTION_OFF:
        return "off"
    keys = [str(key) for key in motion["keys"] if key is not None]
    enable = controls.MOTION_ENABLE_TYPES.get(motion["enable_type"],
                                             motion["enable_type"])
    return (f"{target}, {enable} {' or '.join(keys) or 'nothing'}, "
            f"sensitivity {motion['sensitivity']}, "
            f"dead-zone offset {motion['dead_zone']}")


def parse_steps(tokens):
    """`press:a wait:80 release:a` into macro steps.

    `wait` is the pause before whatever comes next, which is how the blob
    stores it -- each step carries the gap in front of it, not behind.
    """
    steps, pending = [], 0
    for token in tokens:
        verb, _, argument = token.partition(":")
        if verb == "wait":
            try:
                milliseconds = int(argument)
            except ValueError:
                raise ValueError(f"{token!r} needs a number of milliseconds")
            if milliseconds < 0:
                raise ValueError("a wait cannot be negative")
            pending += milliseconds
        elif verb in ("press", "release"):
            if not argument:
                raise ValueError(f"{token!r} needs a key")
            if argument not in buttons.XINPUT_TARGETS:
                raise ValueError(f"a macro cannot send {argument!r}")
            steps.append({
                "delay": pending,
                "key": argument,
                "event": controls.MACRO_PRESS if verb == "press"
                         else controls.MACRO_RELEASE,
            })
            pending = 0
        else:
            raise ValueError(f"{token!r} is not press:<key>, release:<key> "
                             "or wait:<ms>")
    if not steps:
        raise ValueError("a macro needs at least one step")
    if verb == "wait":
        raise ValueError("a wait goes before a press or release")
    if len(steps) > macro_codec.MACRO_LIMITS_V32.steps:
        raise ValueError("too many macro steps")
    if sum(step["delay"] // macro_codec.MACRO_TICK_MS for step in steps) > 0xffff:
        raise ValueError("macro duration exceeds the storage limit")
    return steps


def warn_mixed_macros(job, config):
    warning = legacy_import.separate_recording_warning(job.code, config)
    if warning:
        print(f"warning: {warning} Only inline macros are shown or edited. "
              "Separate recordings can still play.", file=sys.stderr)
    return bool(warning)


def show_macros(config, *, inline_only):
    warning = config.macro_warning
    if warning:
        print(f"warning: {warning}", file=sys.stderr)
    stored = config.macros()
    if not stored and not warning:
        print("no inline macros in this profile" if inline_only else "no macros in this profile")
        return
    for macro in stored:
        kind = macro_codec.MACRO_TYPES.get(macro["type"], macro["type"])
        interval = ("unset" if macro["interval"] is None
                    else f"{macro['interval']} ms")
        print(f"{macro['key']}: {kind}, repeat interval {interval}, "
              f"{len(macro['steps'])} step(s), "
              f"{macro_recorder.total_ms(macro['steps'])} ms")
        for line in macro_recorder.describe(macro["steps"]):
            print(f"    {line}")


@dataclass(frozen=True)
class Job:
    args: argparse.Namespace
    context: Context
    port: LegacyProfiles
    code: str
    device_type: int

    def read(self) -> profiles.ProfileSnapshot | profiles.EditorBaseline:
        if getattr(self.args, "save", False):
            return profiles.read_editor(self.port, select=self.args.cfg).baseline
        return profiles.select_and_read(self.port, self.args.cfg)

    def read_file_target(self) -> profiles.ProfileSnapshot | profiles.EditorBaseline:
        # A reply can alias the other bank. Neither publish its bytes as
        # the requested backup nor authorize a restore there.
        snapshot = self.read()
        if snapshot.raw != self.args.cfg:
            raise profiles.ProfileWriteRefused("The active bank differs from the requested slot. Reload first.")
        return snapshot

    def commit(self, snapshot: profiles.ProfileSnapshot | profiles.EditorBaseline,
               new: legacy.MappingConfig) -> int:
        slot, save = self.args.cfg, self.args.save
        if save:
            if not isinstance(snapshot, profiles.EditorBaseline):
                raise profiles.ProfileWriteRefused("Reload the profile and lighting before saving.")
            result = profiles.save_editor(self.port, snapshot, profile=legacy.pack_config(new))
        else:
            edit = profiles.ProfileEdit(slot, legacy.logical_slot(slot), snapshot.packed,
                                        legacy.pack_config(new), False, raw=snapshot.raw)
            result = profiles.apply_profile(self.port, edit)
        return report_write(slot, new, snapshot.draft(), save, self.code, result)


def report_write(cfg_id, new, old, save, code, result):
    print(f"wrote {result.packets} packet(s) to profile {cfg_id}")
    if result.macro_reapplied:
        print("re-applied the profile after editing its inline macros")
    if result.saved:
        print(f"saved to flash (slot tag now {result.data_version})")
    elif save:
        print("warning: no reply to save -- change may be lost on power cycle")
    elif new.macro_store is not None and new.macro_page != old.macro_page:
        print("macro changes are staged in memory. Use --save to refresh playback and keep them.")
    else:
        print("not saved -- pass --save to keep it across a power cycle")
    if identity.can(code, "adaptive_triggers"):
        engaged = ", ".join(result.engaged_sides)
        print(f"engaged the stored trigger effect on: {engaged or 'neither trigger'}")
    else:
        print("no force triggers on this model, so nothing was engaged -- the "
              "stored effect is in the profile and this pad cannot play it")
    return int(save and not result.saved)


def edit_effect(args):
    return Effect.SAVE if args.save else Effect.WRITE


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--profiles", type=int, default=4,
                        help="how many profile slots to scan (default 4)")
    registry.add_device_argument(parser)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list", help="browse profiles, then restore the active bank. "
                        "Selecting slots can discard unsaved mapping and lighting changes")
    register(p, list_profiles, Effect.SELECT)
    p = sub.add_parser("show", help="show one profile in full")
    register(p, show_profile, Effect.SELECT)
    p.add_argument("cfg", type=int)

    p = sub.add_parser("set", help="remap a button")
    register(p, remap, edit_effect)
    p.add_argument("cfg", type=int)
    p.add_argument("key", help="a remappable button on this controller")
    p.add_argument("target", help="key to send instead")
    p.add_argument("--turbo", type=int, default=0,
                   help="turbo frequency; 0 disables")
    p.add_argument("--turbo-toggle", action="store_true",
                   help="turbo toggles rather than repeating while held")
    p.add_argument("--save", action="store_true")

    p = sub.add_parser("clear", help="restore a button to its default")
    register(p, clear, edit_effect)
    p.add_argument("cfg", type=int)
    p.add_argument("key")
    p.add_argument("--save", action="store_true")

    p = sub.add_parser("reset", help="restore one profile to factory")
    register(p, reset, Effect.SAVE)
    p.add_argument("cfg", type=int)
    p.add_argument("--yes", action="store_true",
                   help="do not ask; the slot is overwritten in flash")

    p = sub.add_parser("reset-all",
                       help="restore EVERY profile to factory (command 175)")
    register(p, reset_all, Effect.SAVE)
    p.add_argument("--yes", action="store_true",
                   help="do not ask; all four slots are overwritten in flash")

    p = sub.add_parser("to-switch",
                       help="activate the source and copy it into the matching Switch slot")
    register(p, to_switch, Effect.SAVE)
    p.add_argument("cfg", type=int)

    p = sub.add_parser("rename", help="rename a profile")
    register(p, rename, edit_effect)
    p.add_argument("cfg", type=int)
    p.add_argument("title")
    p.add_argument("--save", action="store_true")

    p = sub.add_parser("apply", help="switch the pad to a profile")
    register(p, activate, Effect.SELECT)
    p.add_argument("cfg", type=int)

    p = sub.add_parser("backup", help="write the profile to a file, optionally including its macro store")
    register(p, backup, Effect.SELECT)
    p.add_argument("cfg", type=int)
    p.add_argument("path")
    p.add_argument("--packed", action="store_true",
                   help="include the separate macro store for a v3.2 profile, as in desktop backups")

    p = sub.add_parser("restore", help="restore a raw or packed backup to a matching profile")
    register(p, restore, edit_effect)
    p.add_argument("cfg", type=int)
    p.add_argument("path")
    p.add_argument("--replace-macros", action="store_true",
                   help="approve replacing the slot's separate macro store from a packed file without prompting")
    p.add_argument("--save", action="store_true")

    p = sub.add_parser("macros", help="show a profile's macros")
    register(p, macros, Effect.SELECT)
    p.add_argument("cfg", type=int)

    p = sub.add_parser("macro-record",
                       help="record a macro off the pad and bind it to a key")
    register(p, record_macro, edit_effect)
    p.add_argument("cfg", type=int)
    p.add_argument("key", help="the key that will run it, e.g. m1")
    p.add_argument("--seconds", type=float, default=10.0,
                   help="how long to record for (default 10)")
    p.add_argument("--type", choices=sorted(MACRO_TYPES), default="once",
                   help="once per press, while held, or toggle (default once)")
    p.add_argument("--interval", type=int,
                   help="milliseconds between repeats, for held and toggle")
    p.add_argument("--save", action="store_true")

    p = sub.add_parser("macro-set", help="bind a macro written out by hand")
    register(p, set_macro, edit_effect)
    p.add_argument("cfg", type=int)
    p.add_argument("key")
    p.add_argument("steps", nargs="+",
                   help="press:<key>, release:<key> or wait:<ms>")
    p.add_argument("--type", choices=sorted(MACRO_TYPES), default="once")
    p.add_argument("--interval", type=int)
    p.add_argument("--save", action="store_true")

    p = sub.add_parser("macro-clear", help="drop the macro on a key")
    register(p, clear_macro, edit_effect)
    p.add_argument("cfg", type=int)
    p.add_argument("key")
    p.add_argument("--save", action="store_true")

    p = sub.add_parser("gyro", help="map the gyro onto a stick")
    register(p, map_gyro, edit_effect)
    p.add_argument("cfg", type=int)
    p.add_argument("target", choices=sorted(GYRO_TARGETS),
                   help="which stick the gyro drives, or off")
    p.add_argument("--key", help="the button that turns the gyro on")
    p.add_argument("--key2", help="a second button that also turns it on")
    p.add_argument("--enable", choices=("click", "hold"),
                   help="the key toggles the gyro, or holds it on")
    p.add_argument("--sensitivity", type=int,
                   help=f"0..{gyro.MOTION_SENSITIVITY_MAX}")
    p.add_argument("--dead-zone", type=int,
                   help=f"0..{gyro.MOTION_DEAD_ZONE_MAX}, an offset that "
                        "cancels a game's own dead zone rather than adding one")
    p.add_argument("--save", action="store_true")

    return parser


def validate_args(args, code):
    """Check everything independent of the live slot before activating it."""
    count = legacy.SWITCH_BANK + legacy.SLOTS
    if args.cmd == "list":
        if not 1 <= args.profiles <= count:
            raise ValueError(f"--profiles must be 1..{count}")
        return
    if args.cmd == "reset-all":
        return
    if args.cmd in ("reset", "to-switch"):
        count = legacy.SLOTS
    if not 0 <= args.cfg < count:
        raise ValueError(f"profile slot must be 0..{count - 1}")

    for key in (getattr(args, "key", None), getattr(args, "key2", None)):
        if key is not None and key not in buttons.keys_for(code):
            raise ValueError(f"unknown key {key!r} for {identity.PRODUCT_NAMES[code]}")
    if args.cmd == "set" and args.target not in buttons.targets_for(code):
        raise ValueError(f"unknown target {args.target!r} for {identity.PRODUCT_NAMES[code]}")
    if args.cmd == "gyro" and args.target != "off" and args.key is None:
        raise ValueError("--key says which button turns the gyro on. "
                         "There is no always-on setting, and the bytes already "
                         "in the profile are the factory's, not a choice.")
    for name, maximum in (("turbo", 255), ("sensitivity", gyro.MOTION_SENSITIVITY_MAX),
                          ("dead_zone", gyro.MOTION_DEAD_ZONE_MAX),
                          ("interval", macro_codec.MACRO_LIMITS_V32.interval_max)):
        value = getattr(args, name, None)
        if value is not None and not 0 <= value <= maximum:
            raise ValueError(f"--{name.replace('_', '-')} must be 0..{maximum}")
    if args.cmd == "macro-record" and (not math.isfinite(args.seconds) or args.seconds <= 0):
        raise ValueError("--seconds must be a positive finite duration")


def load_backup(path):
    """Validate the source before a selecting read, as for a desktop import."""
    # Existing raw restores accept input streams. A packed restore asks
    # for a fresh regular-file read only after interactive confirmation.
    with open(path, "rb") as stream:
        return legacy_import.Backup(stream.read(profile_files.MAX_PROFILE_SIZE + 1))


@contextmanager
def backup_destination(path):
    """Check writability before selecting a slot, publish only after its read."""
    try:
        # Keep existing permissions and follow links and output streams.
        # Do not truncate a previous backup until we have the replacement.
        fd = os.open(path, os.O_WRONLY)
    except FileNotFoundError:
        if os.path.islink(path) or not os.path.basename(path):
            raise
        # A new backup should never appear empty after a failed read.
        stream = tempfile.NamedTemporaryFile(dir=os.path.dirname(path) or ".", delete=False)
        try:
            with stream:
                yield stream
            os.replace(stream.name, path)
        except BaseException:
            os.unlink(stream.name)
            raise
    else:
        with os.fdopen(fd, "wb") as stream:
            yield stream
            if stream.seekable():
                stream.truncate()


def list_profiles(job):
    rows = profiles.browse_restoring(job.port, job.args.profiles)
    status = 0
    for slot, config in enumerate(rows):
        if isinstance(config, profiles.Unreadable):
            print(f"{slot}: unreadable ({config.reason})")
            status = 1
        else:
            print(f"{slot}: {config.title!r:20} {describe(config, job.code)}")
    return status


def activate(job):
    result = profiles.activate(job.port, job.args.cfg)
    if not result.acknowledged:
        print("no reply -- the pad may be asleep")
        return 1
    print("switched")
    if identity.can(job.code, "adaptive_triggers"):
        engaged = ", ".join(result.engaged_sides)
        print(f"engaged the stored trigger effect on: {engaged or 'neither trigger'}")
    else:
        print("no force triggers on this model; skipped stored effect engagement")
    return 0


def backup(job):
    with backup_destination(job.args.path) as stream:
        snapshot = job.read_file_target()
        config = snapshot.draft()
        warning = legacy_import.separate_recording_warning(job.code, config)
        if job.args.packed:
            if warning:
                raise ValueError(f"{warning} Omit --packed for a profile-only backup.")
            data = snapshot.packed
        else:
            if not config.macros_in_blob:
                warning = "This raw backup omits the separate macro store. Use --packed to include it."
            if warning:
                print(f"warning: {warning}", file=sys.stderr)
            data = config.blob
        stream.write(data)
    print(f"wrote {len(data)} bytes to {job.args.path}")


def reset(job):
    args = job.args
    if not args.yes:
        print(f"Profile {args.cfg} goes back to factory: every mapping, the "
              f"sticks, the triggers, the macros -- and its name.")
        if job.code == "f5":
            print("This clears onboard macros, including any missing from the profile backup.")
        if factory_config.lighting_for_slot(job.device_type, args.cfg) is not None:
            print("This also restores the factory lighting for this edition and slot.")
        else:
            print("This slot keeps its current lighting.")
        if job.context.prompt("Type yes to continue: ").strip().lower() != "yes":
            print("nothing sent")
            return
    result = profiles.reset_profile(job.port, args.cfg, factory_config)
    restored = legacy.unpack_config(result.profile, result.slot)
    print(f"profile {args.cfg} restored to {restored.title!r}"
          + ("" if result.saved else " -- save unconfirmed. Verify after reconnect."))
    return int(not result.saved)


def reset_all(job):
    if not job.args.yes:
        print("EVERY profile goes back to factory -- all four, whatever "
              "you name. Their names go too, back to the Chinese ones the "
              "pad shipped with. This cannot be undone.")
        if job.context.prompt("Type yes to continue: ").strip().lower() != "yes":
            print("nothing sent")
            return 0
    profiles.reset_all_profiles(job.port)
    print("every profile restored to factory")
    return 0


def to_switch(job):
    cfg = job.args.cfg
    print(f"Selecting source profile {cfg} for the Switch copy.")
    result = profiles.copy_to_switch(job.port, cfg, select_source=True)
    for note in result.stripped:
        print(f"dropped for the Switch: {note}")
    if result.packets:
        print(f"wrote {result.packets} packet(s) back to profile {cfg} "
              "(working memory only, not saved)")
    acknowledged = result.destination is profiles.Destination.ACKNOWLEDGED
    if acknowledged:
        print(f"profile {cfg} copied into Switch slot {result.slot} (tag {result.version})")
    else:
        print(f"Switch slot {result.slot}: {result.destination.value}", file=sys.stderr)
    if result.source_verified:
        print(f"Running profile {cfg} verified against the original.")
    for issue in result.issues:
        print(issue, file=sys.stderr)
    return int(not acknowledged or not result.source_verified or bool(result.issues))


def show_profile(job):
    args = job.args
    config = job.read().draft()
    version = f"{config.proto_version >> 8}.{config.proto_version & 0xF}"
    print(f"profile {args.cfg}: {config.title!r}")
    print(f"  protocol v{version}, {len(config.blob)} bytes, "
          f"data version {config.data_version}")
    for key in buttons.keys_for(job.code):
        target, mode, frequency = config.mapping(key)
        note = "" if target == key and not frequency else "   <-- remapped"
        turbo = f" turbo {frequency}" if frequency else ""
        print(f"  {key:<7} -> {target}{turbo}{note}")
    print(f"  gyro    -> {describe_motion(config)}")
    inline_only = warn_mixed_macros(job, config)
    if config.macros() or config.macro_warning or inline_only:
        print()
        show_macros(config, inline_only=inline_only)


def macros(job):
    config = job.read().draft()
    show_macros(config, inline_only=warn_mixed_macros(job, config))


def remap(job):
    args = job.args
    snapshot, new = macro_draft(job)
    mode = buttons.TURBO_TOGGLE if args.turbo_toggle else buttons.TURBO_WHILE_HELD
    new.set_mapping(args.key, args.target, mode, args.turbo)
    return job.commit(snapshot, new)


def clear(job):
    snapshot, new = macro_draft(job)
    new.set_mapping(job.args.key, None)
    return job.commit(snapshot, new)


def rename(job):
    snapshot = job.read()
    new = snapshot.draft()
    new.title = job.args.title
    return job.commit(snapshot, new)


def macro_draft(job):
    """Remapping a button can remove its macro, just like macro-clear."""
    snapshot = job.read()
    config = snapshot.draft()
    warn_mixed_macros(job, config)
    interval = getattr(job.args, "interval", None)
    if interval is not None and interval > config.macro_limits.interval_max:
        raise ValueError(f"this profile accepts intervals up to {config.macro_limits.interval_max} ms")
    return snapshot, config


def record_macro(job):
    args = job.args
    snapshot, config = macro_draft(job)
    if config.mapping(args.key)[0] == "macro":
        print(f"note: {args.key} is bound to a macro in this profile. "
              "Pressing it may play a recording instead of recording the key.")

    def ready():
        print(f"Recording for {args.seconds:g} s — play the sequence on "
              "the pad now. Anything still held is released at the end.", flush=True)

    steps = job.port.record(snapshot.raw, args.seconds, ready=ready)
    if not steps:
        raise ValueError("nothing was recorded. If another program has "
                         "taken the pad over, the evdev node stops reporting — "
                         "turn third-party control off and try again.")
    print(f"{len(steps)} step(s), "
          f"{macro_recorder.total_ms(steps)} ms:")
    for line in macro_recorder.describe(steps):
        print(f"    {line}")
    config.set_macro(args.key, steps, MACRO_TYPES[args.type], args.interval)
    return job.commit(snapshot, config)


def set_macro(job):
    args = job.args
    steps = parse_steps(args.steps)
    snapshot, config = macro_draft(job)
    config.set_macro(args.key, steps, MACRO_TYPES[args.type], args.interval)
    return job.commit(snapshot, config)


def clear_macro(job):
    snapshot, config = macro_draft(job)
    if config.macro(job.args.key) is None:
        raise ValueError(f"no macro for {job.args.key} in this profile")
    config.clear_macro(job.args.key)
    return job.commit(snapshot, config)


def map_gyro(job):
    args = job.args
    snapshot = job.read()
    new = snapshot.draft()
    target = GYRO_TARGETS[args.target]
    keys = (args.key, args.key2) if args.key is not None or args.key2 is not None else None
    new.set_motion(target=target, enable_type=args.enable, keys=keys,
                   sensitivity=args.sensitivity, dead_zone=args.dead_zone)
    print(f"gyro: {describe_motion(new)}")
    landed = new.motion()
    if args.key2 is not None and landed["keys"][1] != args.key2:
        # Flydigi's format only carries a change to byte 7 under Hold, and
        # this mirrors it -- so say so rather than let --key2 look applied.
        print("note: --key2 was not written. The profile's enable type is "
              "toggle, and the blob only carries a change to the second "
              "key while it is hold -- pass --enable hold to set it.")
    if target != controls.MOTION_OFF and landed["keys"][1] is not None:
        print(f"note: {landed['keys'][1]} also switches the gyro on. The "
              "pad ships with one set in that byte and honours it, so it "
              "is a real binding whether or not you chose it.")
    if target != controls.MOTION_OFF:
        print("note: the pad lowers its polling rate while this is on")
    return job.commit(snapshot, new)


def macro_summary(config):
    if config.macro_warning:
        return "unreadable or ambiguous recordings"
    return ", ".join(f"{macro['key']} ({len(macro['steps'])} steps)"
                     for macro in config.macros()) or "no recordings"


def approve_store(job, review, candidate):
    """Bind the decision to one immutable input and the slot about to be written."""
    current = legacy.unpack_config(review.destination, review.bank)
    print(f"Controller {job.port.uid}, slot {review.bank}. The entire separate macro store will be replaced.")
    print(f"Current macros: {macro_summary(current)}")
    print(f"Backup macros: {macro_summary(candidate)}")
    if not job.args.replace_macros:
        if job.context.prompt("Type replace to continue: ").strip() != "replace":
            raise ValueError("Restore cancelled. No profile data written.")
        if profile_files.load(job.args.path) != review.source:
            raise ValueError("The backup changed during confirmation. Review it again.")


def restore(job):
    args = job.args
    backup = load_backup(args.path)
    if args.replace_macros and not backup.includes_store:
        raise ValueError("--replace-macros requires a packed backup containing a separate macro store.")
    snapshot = job.read_file_target()
    review = backup.review(snapshot.packed, snapshot.raw)
    draft = review.resolve(legacy_import.MacroChoice.KEEP if review.needs_choice else None)
    candidate = legacy.unpack_config(draft, snapshot.raw)
    if backup.includes_store:
        approve_store(job, review, candidate)
    elif review.needs_choice:
        print("warning: raw restore keeps the slot's separate recordings. Restored button bindings "
              "may refer to missing macros and do nothing.", file=sys.stderr)
    else:
        warning = legacy_import.separate_recording_warning(job.code, candidate)
        if warning:
            print(f"warning: {warning}", file=sys.stderr)
    return job.commit(snapshot, candidate)


def command(argv, context):
    parser = build_parser()
    args = parser.parse_args(argv)
    resolve(parser, args)
    try:
        ctrl, found = registry.open_verified_legacy(args.device)
        with ctrl:
            validate_args(args, found["code"])
            port = LegacyProfiles(ctrl, found["uid"])
            return args.handler(Job(args, context, port, found["code"], found["device_type"]))
    except EOFError:
        print("confirmation cancelled", file=sys.stderr)
        return 1
    except (ValueError, legacy.ProtocolError, profiles.ProfileWriteRefused,
            identity.WrongDevice, device.DeviceNotFound, device.DeviceBusy, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def main(argv=None, context=None) -> int:
    return run(argv, context, command, interrupt=130)
