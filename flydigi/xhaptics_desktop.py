# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Shared desktop and automatic xHaptics playback commands and preferences."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys

from .auto_apex5 import candidate_names
from . import ds5_session, games, xhaptics_games, xhaptics_presets, xhaptics_profiles as profiles

ROOT = Path(__file__).resolve().parents[1]
RENDERER = ROOT / "bin/xhaptics-render"
GAME_EXIT_GRACE = 3.0


def command(selector, game, source, grips, triggers, *, automatic=False):
    """Launch a PipeWire serial or one of Horizon's two named UDP presets."""
    if not ds5_session.full_selector(selector) or not (grips or triggers):
        raise ValueError("Select an Apex 6 with a supported output")
    launcher = [sys.executable, str(ROOT / "tools/flydigi-apex6"), "--device", selector, "--experimental"]
    mode = "Auto" if automatic else "Manual"
    if source in xhaptics_games.RACING_PRESETS:
        if game not in xhaptics_games.HORIZON_GAMES or not triggers:
            raise ValueError("Horizon UDP playback requires a supported game and haptic triggers")
        return [*launcher, "forza-play", "--game", game, "--preset", source, "--duration", "0s",
                "--diagnostics", mode]
    return [*launcher, "fusion-play", "--profile=" + game, "--stream", str(source),
            "--diagnostics", mode, "--watch",
            *([] if grips else ["--no-grips"]), *([] if triggers else ["--no-triggers"])]


def voice_status():
    if not os.access(RENDERER, os.X_OK):
        return "Speech filtering unavailable. Build with make -C xhaptics voice."
    result = subprocess.run([RENDERER, "-check-voice"], capture_output=True, text=True, timeout=5)
    if not result.returncode:
        return "Speech filtering is available."
    if "flag provided but not defined" in result.stderr:
        return "Rebuild the renderer to check speech filtering availability."
    return "Speech filtering unavailable. " + result.stderr.strip().split("\n")[0]


def playback_nodes(*, running_only=True):
    data = subprocess.check_output(["pw-dump"], timeout=3)
    objects = json.loads(data)
    # Native PipeWire often stores the process ID on the client alone.
    clients = {str(o["id"]): (o.get("info") or {}).get("props", {}) for o in objects
               if o.get("type") == "PipeWire:Interface:Client"}
    for node in objects:
        if node.get("type") != "PipeWire:Interface:Node":
            continue
        info = node.get("info") or {}
        props = info.get("props", {})
        if props.get("media.class") != "Stream/Output/Audio" or (running_only and info.get("state") != "running"):
            continue
        if str(props.get("object.serial", "")).isdecimal():
            yield {**clients.get(str(props.get("client.id")), {}), **props}


def executable(name):
    return os.path.basename(name.replace("\\", "/")).lower().removesuffix(".exe")


def stream_names(props):
    return {executable(str(props.get(k, ""))) for k in
            ("application.process.binary", "application.name", "node.name")}


def _game_streams(process):
    wanted = executable(process)
    rows = []
    for props in playback_nodes(running_only=False):
        # A Proton node can identify Wine as its binary. Check the owning
        # client's command line as well, without scanning unrelated processes.
        if wanted not in stream_names(props):
            pid = str(props.get("application.process.id", ""))
            if not pid.isdecimal() or wanted not in candidate_names(pid):
                continue
        serial = str(props["object.serial"])
        labels = dict.fromkeys(str(props.get(k) or "") for k in ("application.name", "node.name", "media.name"))
        rows.append(dict(serial=serial, label=" · ".join([*filter(None, labels), "#" + serial])))
    return rows


def streams(process=None):
    if not os.access(RENDERER, os.X_OK):
        raise ValueError("Missing renderer. Run make -C xhaptics")
    if process is not None:
        return _game_streams(process) if executable(process) else []
    result = subprocess.run([RENDERER, "-list"], capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "Cannot list PipeWire playback streams")
    rows = []
    for line in result.stdout.splitlines():
        # The renderer uses Go %q, including \xNN escapes for control characters.
        serial, *fields = line.split("\t")
        if serial.isdecimal() and len(fields) == 3:
            labels = dict.fromkeys(ast.literal_eval(s) for s in fields)
            rows.append(dict(serial=serial, label=" · ".join([*filter(None, labels), "#" + serial])))
    return rows


def _racing_ready(path):
    try:
        return path.is_file() and path.with_name("samples.bin").stat().st_size == xhaptics_presets.RACING_SAMPLE_SIZE
    except FileNotFoundError:
        return False


def titles():
    inventory = profiles.inventory()
    custom = [dict(key=g["name"], label=g["name"] + " (custom)", process=g["process"] or "")
              for g in inventory["custom"]]
    catalog = []
    for game in xhaptics_games.catalog(include_telemetry=True):
        audio = isinstance(game, xhaptics_games.Package)
        racing = isinstance(game, xhaptics_games.RacingPackage) and game.gid in xhaptics_games.HORIZON_GAMES
        catalog.append(dict(key=game.gid, label=game.name if audio or racing else game.name + " (audio only)",
                            process=game.process, audioPackage=audio, telemetry=not audio, racing=racing,
                            racingReady=racing and _racing_ready(game.racing_path)))
    return custom + sorted(catalog, key=lambda g: g["label"].casefold()), inventory["saved"]


def automatic():
    path = profiles.directory() / "auto.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or not all(ds5_session.full_selector(k) and isinstance(v, list)
                                            and all(isinstance(s, str) for s in v)
                                            for k, v in data.items()):
        raise ValueError("Invalid xHaptics auto.json")
    return data


def racing_modes():
    path = profiles.directory() / "racing.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or not all(
        ds5_session.full_selector(selector) and isinstance(routes, dict)
        and all(key in xhaptics_games.HORIZON_GAMES and mode in ("audio", *xhaptics_games.RACING_PRESETS)
                for key, mode in routes.items())
        for selector, routes in data.items()
    ):
        raise ValueError("Invalid xHaptics racing.json")
    return data


def set_racing_mode(selector, game, mode):
    """Call under profiles.editing(). Existing Auto entries without a mode use audio."""
    if (not ds5_session.full_selector(selector) or game not in xhaptics_games.HORIZON_GAMES
            or mode not in ("audio", *xhaptics_games.RACING_PRESETS)):
        raise ValueError("Invalid Horizon controller, game or preset")
    data = racing_modes()
    data.setdefault(selector, {})[game] = mode
    games.write_download(profiles.directory() / "racing.json", json.dumps(data, indent=2).encode())


def set_auto(selector, key, enabled):
    """Call under profiles.editing(). A snapshot cannot grant playback permission."""
    if not ds5_session.full_selector(selector) or key == "default":
        raise ValueError("Select a controller and game first")
    data = automatic()
    keys = set(data.get(selector, []))
    if enabled:
        keys.add(key)
    else:
        keys.discard(key)
    if keys:
        data[selector] = sorted(keys)
    else:
        data.pop(selector, None)
    games.write_download(profiles.directory() / "auto.json", json.dumps(data, indent=2).encode())
