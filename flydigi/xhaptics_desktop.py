# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Shared desktop and automatic xHaptics playback commands and preferences."""
import json
import os
from pathlib import Path
import subprocess
import sys

from .codecs import renderer
from .domain.devices import Driver
from .host import commands
from .runtime.processes import candidate_names, executable_names
from .storage import files
from .storage.preferences import MAX_PREFERENCES_SIZE
from . import ds5_session, xhaptics_games, xhaptics_presets, xhaptics_profiles as profiles

ROOT = Path(__file__).resolve().parents[1]
RENDERER = ROOT / "bin" / commands.RENDERER
GAME_EXIT_GRACE = 3.0


def command(selector, game, source, grips, triggers, *, automatic=False):
    """Launch a PipeWire serial or one of Horizon's two named UDP presets."""
    if not ds5_session.full_selector(selector, driver=Driver.APEX6) or not (grips or triggers):
        raise ValueError("Select an Apex 6 with a supported output")
    launcher = [sys.executable, str(ROOT / "tools" / commands.APEX6), "--device", selector.lower(), "--experimental"]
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


def stream_names(props):
    return executable_names(str(props.get(k, "")) for k in
                            ("application.process.binary", "application.name", "node.name"))


def _game_streams(process, aliases=()):
    wanted = executable_names((process, *aliases))
    if not wanted:
        return []
    rows = []
    for props in playback_nodes(running_only=False):
        # A Proton node can identify Wine as its binary. Check the owning
        # client's command line as well, without scanning unrelated processes.
        if wanted.isdisjoint(stream_names(props)):
            pid = str(props.get("application.process.id", ""))
            if not pid.isdecimal() or wanted.isdisjoint(candidate_names(pid)):
                continue
        serial = str(props["object.serial"])
        labels = [str(props.get(k) or "") for k in ("application.name", "node.name", "media.name")]
        rows.append(renderer.stream_row(serial, labels))
    return rows


def streams(process=None, aliases=()):
    if not os.access(RENDERER, os.X_OK):
        raise ValueError("Missing renderer. Run make -C xhaptics")
    if process is not None:
        return _game_streams(process, aliases)
    result = subprocess.run([RENDERER, "-list"], capture_output=True, text=True, timeout=5,
                            env={**os.environ, renderer.EVENTS: "1"})
    if result.returncode:
        raise ValueError(result.stderr.strip() or "Cannot list PipeWire playback streams")
    return renderer.listing(result.stdout)


def _racing_samples_status() -> str:
    """All Horizon games use the waveforms installed by the shared download."""
    bank = xhaptics_presets.directory() / "racing/samples.bin"
    try:
        size = bank.stat().st_size
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unavailable"
    return "ready" if size == xhaptics_presets.RACING_SAMPLE_SIZE else "outdated"


def titles(*, packages=None):
    if packages is None:
        packages = xhaptics_games.catalog(include_telemetry=True)
    inventory = profiles.inventory()
    custom = [dict(key=g["name"], label=g["name"] + " (custom)", process=g["process"] or "")
              for g in inventory["custom"]]
    catalog = []
    samples = _racing_samples_status()
    for game in packages:
        audio = isinstance(game, xhaptics_games.Package)
        racing = isinstance(game, xhaptics_games.RacingPackage) and game.gid in xhaptics_games.HORIZON_GAMES
        installed = racing and game.racing_path.is_file()
        catalog.append(dict(key=game.gid, label=game.name if audio or racing else game.name + " (audio only)",
                            process=game.process, processGameNames=game.aliases,
                            audioPackage=audio, telemetry=not audio, racing=racing,
                            racingInstalled=installed, racingSamples=samples if racing else "",
                            racingReady=installed and samples == "ready"))
    return custom + sorted(catalog, key=lambda g: g["label"].casefold()), inventory["saved"]


def _routes(name):
    """Use the same case-insensitive UUID as the relay and playback lease.

    Ambiguous grants must stop Auto. Choosing either spelling could override
    the user's decision to disable a controller or its UDP listener.
    """
    path = profiles.directory() / name
    try:
        raw = files.read(path, maximum=MAX_PREFERENCES_SIZE, label=name)
    except FileNotFoundError:
        return {}
    data = files.decode(raw, maximum=MAX_PREFERENCES_SIZE, label=name)
    if not isinstance(data, dict) or not all(ds5_session.full_selector(k) for k in data):
        raise ValueError(f"Invalid xHaptics {name}")
    routes = {selector.lower(): route for selector, route in data.items()}
    if len(routes) != len(data):
        raise ValueError(f"Duplicate controller UUID in xHaptics {name}")
    return routes


def _write_routes(name, routes):
    raw = files.encode(routes, maximum=MAX_PREFERENCES_SIZE, label=name)
    files.write_atomic(profiles.directory() / name, raw)


def automatic():
    data = _routes("auto.json")
    if not all(isinstance(v, list) and all(isinstance(s, str) for s in v) for v in data.values()):
        raise ValueError("Invalid xHaptics auto.json")
    return data


def racing_modes():
    data = _routes("racing.json")
    if not all(isinstance(routes, dict)
               and all(key in xhaptics_games.HORIZON_GAMES and mode in ("audio", *xhaptics_games.RACING_PRESETS)
                       for key, mode in routes.items())
               for routes in data.values()):
        raise ValueError("Invalid xHaptics racing.json")
    return data


def set_racing_mode(selector, game, mode):
    """Call under profiles.editing(). Existing Auto entries without a mode use audio."""
    if (not ds5_session.full_selector(selector) or game not in xhaptics_games.HORIZON_GAMES
            or mode not in ("audio", *xhaptics_games.RACING_PRESETS)):
        raise ValueError("Invalid Horizon controller, game or preset")
    data = racing_modes()
    data.setdefault(selector.lower(), {})[game] = mode
    _write_routes("racing.json", data)


def set_auto(selector, key, enabled):
    """Call under profiles.editing(). A snapshot cannot grant playback permission."""
    if not ds5_session.full_selector(selector) or key == "default":
        raise ValueError("Select a controller and game first")
    selector = selector.lower()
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
    _write_routes("auto.json", data)
