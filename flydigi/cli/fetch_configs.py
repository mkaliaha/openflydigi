# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Fetch Flydigi's game list and per-game configs.

None of this is redistributed in the repository -- it is Flydigi's content, and
their API is public and unauthenticated, so we fetch it on demand instead.

    tools/fetch-configs              # game list + Forza rule config
    tools/fetch-configs --all-mods   # also every downloadable mod (~44 MB)
    tools/fetch-configs --xhaptics  # only xHaptics renderer presets (~61 MB download)
    tools/fetch-configs --xhaptics-list  # refresh the separate game catalog
    tools/fetch-configs --xhaptics-game 3216  # check one game for custom tuning
"""
import argparse
import io
import json
import os
import urllib.request
import zipfile

from .common import Effect, register, resolve, run
from flydigi import games
from flydigi.host import environment


def log(msg):
    print(f"[fetch] {msg}", flush=True)


def fetch_gamelist():
    data = games.fetch_gamelist()
    log(f"game list: {len(data)} games -> {games.DATA_DIR / 'gamelist.json'}")
    return data


def extract_from_mod(entry, members, dest_dir):
    """Download a mod zip and pull selected files out of it."""
    with urllib.request.urlopen(entry["modDownLoadUrl"], timeout=60) as resp:
        blob = resp.read()
    written = []
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        for name in zf.namelist():
            base = os.path.basename(name)
            if base in members:
                target = os.path.join(dest_dir, members[base])
                games.write_download(target, zf.read(name))
                written.append(target)
    return written


def fetch_forza(data, context):
    entry = next((g for g in data if g.get("enGameName") == "ForzaHorizon5"), None)
    if not entry or not entry.get("modDownLoadUrl"):
        log("Forza mod not listed; skipping")
        return
    written = extract_from_mod(entry, {"config.default.json": "forza.json"}, games.DATA_DIR / "configs")
    for path in written:
        log(f"Forza rules -> {os.path.relpath(path, context.root)}")


def fetch_monitor_configs(data):
    """Pull the JSON config out of every XGameMonitor mod."""
    targets = [g for g in data if g.get("modName") == "XGameMonitor.exe"]
    dest = os.path.join(games.DATA_DIR / "configs", "monitor")
    count = 0
    for entry in targets:
        try:
            with urllib.request.urlopen(entry["modDownLoadUrl"], timeout=60) as resp:
                blob = resp.read()
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                for name in zf.namelist():
                    if "/configs/" in name and name.endswith(".json"):
                        games.write_download(os.path.join(dest, os.path.basename(name)), zf.read(name))
                        count += 1
        except Exception as exc:  # noqa: BLE001
            log(f"  {entry.get('enGameName')}: {exc}")
    log(f"monitor configs: {count} -> {dest}")


def fetch_all_mods(data, context):
    mod_dir = (games.DATA_DIR if environment.PACKAGED or environment.APPIMAGE else context.root) / "mods"
    os.makedirs(mod_dir, exist_ok=True)
    targets = [g for g in data if g.get("modDownLoadUrl")]
    for entry in targets:
        name = f"{entry['id']:03d}_{(entry.get('enGameName') or 'unknown')}"
        name = name.replace("/", "_").replace(" ", "_")[:48] + ".zip"
        dest = os.path.join(mod_dir, name)
        if os.path.exists(dest) and os.path.getsize(dest):
            continue
        try:
            urllib.request.urlretrieve(entry["modDownLoadUrl"], dest)
        except Exception as exc:  # noqa: BLE001
            log(f"  {name}: {exc}")
    log(f"mods: {len(os.listdir(mod_dir))} archives -> {mod_dir}")


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all-mods", action="store_true",
                    help="also download every mod archive (~44 MB)")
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

    if args.xhaptics_list or args.xhaptics_game is not None:
        from flydigi import xhaptics_games

        try:
            packages = xhaptics_games.catalog(refresh=True, include_telemetry=True)
            packages = [p for p in packages if isinstance(p, (xhaptics_games.Package, xhaptics_games.RacingPackage))]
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

    data = fetch_gamelist()
    fetch_forza(data, context)
    if args.monitor_configs:
        fetch_monitor_configs(data)
    if args.all_mods:
        fetch_all_mods(data, context)


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
