# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Manage local xHaptics settings without opening a controller."""
import argparse
import json

from .common import Effect, register, resolve, run
from flydigi import xhaptics_profiles as profiles


def assignments(items):
    values = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not value or key in values:
            raise ValueError(f"expected a unique KEY=VALUE, got {item!r}")
        values[key] = value if key.endswith(".profile") else json.loads(value)
    return values


def command(argv, context):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="list custom games, overridden game IDs and saved profiles")
    register(listing, inventory, Effect.OFFLINE)
    add = sub.add_parser("add", help="register a custom game using the shared defaults")
    register(add, add_game, Effect.FILE)
    add.add_argument("name")
    add.add_argument("--process", help="optional executable name for the game")
    for action, help_text in (("show", "show effective settings"), ("set", "change one or more settings"),
                              ("reset", "inherit selected settings or reset the whole scope"),
                              ("save", "save effective settings as a named snapshot"),
                              ("restore", "apply a named snapshot to this scope")):
        cmd = sub.add_parser(action, help=help_text)
        handler = {"show": show, "set": change, "reset": reset, "save": save, "restore": restore}[action]
        register(cmd, handler, Effect.OFFLINE if action == "show" else Effect.FILE)
        cmd.add_argument("game", help="default, catalog ID/title/process, or custom game name")
        if action == "show":
            cmd.add_argument("--overrides", action="store_true")
        elif action == "set":
            cmd.add_argument("changes", nargs="+", metavar="KEY=VALUE")
        elif action == "reset":
            cmd.add_argument("keys", nargs="*", metavar="KEY")
        else:
            cmd.add_argument("name")
    args = parser.parse_args(argv)
    effect = resolve(parser, args)
    try:
        if effect is Effect.OFFLINE:
            print(json.dumps(args.handler(args), indent=2, ensure_ascii=False))
        else:
            with profiles.editing():
                args.handler(args)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.exit(1, f"xhaptics-profiles: {exc}\n")
    return 0


def inventory(args):
    return profiles.inventory()


def show(args):
    return profiles.Profile(args.game).show(args.overrides)


def add_game(args):
    profiles.add(args.name, args.process)


def change(args):
    profiles.Profile(args.game).set(assignments(args.changes))


def reset(args):
    profiles.Profile(args.game).reset(args.keys)


def save(args):
    profiles.Profile(args.game).save(args.name)


def restore(args):
    profiles.Profile(args.game).restore(args.name)


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
