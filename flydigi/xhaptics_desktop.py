# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Shared desktop and automatic xHaptics playback commands and preferences."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys

from . import ds5_session, games, xhaptics_games, xhaptics_profiles as profiles

ROOT = Path(__file__).resolve().parents[1]
RENDERER = ROOT / "bin/xhaptics-render"


def command(selector, game, serial, grips, triggers):
    if not ds5_session.full_selector(selector) or not (grips or triggers):
        raise ValueError("Select an Apex 6 with a supported output")
    return [sys.executable, str(ROOT / "tools/flydigi-apex6"), "--device", selector,
            "--experimental", "fusion-play", "--profile=" + game, "--stream", str(serial),
            "--watch"] + ([] if grips else ["--no-grips"]) + ([] if triggers else ["--no-triggers"])


def voice_status():
    if not os.access(RENDERER, os.X_OK):
        return "Speech filtering unavailable. Build with make -C xhaptics voice."
    result = subprocess.run([RENDERER, "-check-voice"], capture_output=True, text=True, timeout=5)
    if not result.returncode:
        return "Speech filtering is available."
    if "flag provided but not defined" in result.stderr:
        return "Rebuild the renderer to check speech filtering availability."
    return "Speech filtering unavailable. " + result.stderr.strip().split("\n")[0]


def streams():
    if not os.access(RENDERER, os.X_OK):
        raise ValueError("Missing renderer. Run make -C xhaptics")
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


def titles():
    inventory = profiles.inventory()
    custom = [dict(key=g["name"], label=g["name"] + " (custom)", process=g["process"] or "")
              for g in inventory["custom"]]
    catalog = [dict(key=p.gid, label=p.name, process=p.process) for p in xhaptics_games.catalog()]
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
