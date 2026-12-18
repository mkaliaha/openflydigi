# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Fetch Flydigi's game list and per-game configs.

None of this is redistributed in the repository -- it is Flydigi's content, and
their API is public and unauthenticated, so we fetch it on demand instead.

    tools/fetch-configs              # game list + Forza rule config
    tools/fetch-configs --monitor-configs  # also extract monitor rules
    tools/fetch-configs --all-mods   # also keep complete third-party archives
    tools/fetch-configs --xhaptics  # only xHaptics renderer presets (~61 MB download)
    tools/fetch-configs --xhaptics-list  # refresh the separate game catalog
    tools/fetch-configs --xhaptics-game 3216  # check one game for custom tuning
"""
import argparse
import os

from .common import Effect, register, resolve, run, warn_download
from flydigi import game_mods, games


def log(msg):
    print(f"[fetch] {msg}", flush=True)


def fetch_desktop(args, context):
    if args.all_mods:
        print("These archives may contain unverified third-party executables and DLLs.\n"
              "Running them could harm your system or trigger anti-cheat penalties.\n"
              "OpenFlydigi saves the archives without installing or running the mods.",
              file=context.stderr, flush=True)
        try:
            answer = context.prompt("Type yes to download all mod archives or press Enter to cancel. ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() != "yes":
            print("Download cancelled. No files changed.", file=context.stderr)
            return 1

    data = games.fetch_gamelist()
    log(f"game list: {len(data)} games -> {games.DATA_DIR / 'gamelist.json'}")
    mod_dir = game_mods.archive_directory(context.root) if args.all_mods else None
    result = game_mods.fetch_batch(
        data, monitor_configs=args.monitor_configs, archive_dir=mod_dir,
        on_forza=lambda path: log(f"Forza rules -> {os.path.relpath(path, context.root)}"),
        on_error=lambda name, error: log(f"  {name}: {error}"))
    if not result.forza_listed:
        log("Forza mod not listed, skipping")
    if args.monitor_configs:
        log(f"monitor configs: {result.monitors} -> {games.DATA_DIR / 'configs/monitor'}")
    if mod_dir is not None:
        log(f"mods: {result.archives} archives -> {mod_dir}")
    return 1 if result.failures else 0


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all-mods", action="store_true",
                    help="ask for confirmation before saving all mod ZIPs, which may contain executables")
    ap.add_argument("--monitor-configs", action="store_true",
                    help="extract the JSON config from every XGameMonitor mod")
    audio = ap.add_mutually_exclusive_group()
    audio.add_argument("--xhaptics-list", action="store_true", help="list games with audio or racing packages")
    audio.add_argument("--xhaptics-game", metavar="GAME", help="check for game tuning by ID, name or process")
    audio.add_argument("--xhaptics", nargs="?", const="", metavar="INSTALLER",
                    help="fetch only xHaptics presets, optionally from a local 5.0.2.12 installer")
    register(ap, execute, Effect.FILE)
    args = ap.parse_args(argv)
    resolve(ap, args)
    return args.handler(args, ap, context)


def execute(args, ap, context):
    if (args.xhaptics is not None or args.xhaptics_list or args.xhaptics_game is not None) and (
            args.all_mods or args.monitor_configs):
        ap.error("xHaptics downloads run separately from --all-mods and --monitor-configs")

    # Only an explicit local installer path avoids a network request.
    if not args.xhaptics:
        warn_download()

    if args.xhaptics_list or args.xhaptics_game is not None:
        from flydigi import xhaptics_games

        try:
            packages = xhaptics_games.publications(refresh=True)
            if args.xhaptics_list:
                for p in packages:
                    kind = "UDP" if isinstance(p, xhaptics_games.RacingPackage) else "audio"
                    print(f"{p.gid}\t{p.name}\t{p.process}\trev {p.revision}\t{kind}")
                return
            package = xhaptics_games.select(packages, args.xhaptics_game)
            if isinstance(package, xhaptics_games.RacingPackage):
                names = xhaptics_games.install_racing(package)
                log(f"{package.name} ({package.gid}), revision {package.revision} -> {package.racing_path}")
                log("Downloaded racing presets: " + ", ".join(names))
                return
            refs = xhaptics_games.install(package)
        except (OSError, ValueError) as exc:
            ap.exit(1, f"Could not fetch xHaptics game data: {exc}\n")
        log(f"{package.name} ({package.gid}), revision {package.revision} -> {package.path}")
        if not package.override.is_file():
            log("Matches the shared default apart from the game ID. No copy needed.")
        log("Active presets: " + ", ".join(refs))
        return

    if args.xhaptics is not None:
        from flydigi import xhaptics_presets

        log(f"Reading Flydigi Engine {xhaptics_presets.VERSION} from "
            f"{args.xhaptics or xhaptics_presets.URL}")
        try:
            dest = xhaptics_presets.fetch(args.xhaptics)
        except (OSError, ValueError) as exc:
            ap.exit(1, f"Could not fetch xHaptics presets: {exc}\n")
        log(f"xHaptics presets -> {dest}")
        return

    try:
        return fetch_desktop(args, context)
    except (OSError, ValueError) as exc:
        ap.exit(1, f"Could not fetch desktop game data: {exc}\n")


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
