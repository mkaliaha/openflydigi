# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Game list handling.

gamelist.json comes from the public, unauthenticated endpoint:
    GET https://api.flydigi.com/pc/adapter_trigger/list
Refresh with fetch_gamelist().
"""
import json
import os
from pathlib import Path
import tempfile
import urllib.request

API_URL = "https://api.flydigi.com/pc/adapter_trigger/list"
SOURCE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "openflydigi"
DEFAULT_PATH = str(DATA_DIR / "gamelist.json")


def data_path(relative):
    """Read shared downloads first, including existing checkout data as a fallback."""
    path = DATA_DIR / relative
    if path.exists():
        return path
    return SOURCE_DIR / relative


def write_download(path, data):
    """Replace a download only after it can be read in full by another process."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def fetch_gamelist(path=None, timeout=30):
    with urllib.request.urlopen(API_URL, timeout=timeout) as resp:
        payload = json.load(resp)
    entries = payload["data"]
    write_download(path or DEFAULT_PATH, json.dumps(payload).encode())
    return entries


def load(path=None):
    source = data_path("gamelist.json") if path is None else path
    try:
        with open(source) as fh:
            payload = json.load(fh)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError(f"{source}: expected a game list in 'data'")
        return payload["data"]
    except FileNotFoundError as exc:
        if path is not None:
            raise
        raise FileNotFoundError(
            exc.errno,
            "Flydigi game list missing. Run tools/fetch-configs from the checkout root",
            exc.filename,
        ) from None


def names(game):
    return (game.get("enGameName") or "") + " " + (game.get("gameName") or "")


def find(name, games=None):
    """Find one game by substring match on either name field."""
    games = games if games is not None else load()
    needle = name.lower()
    matches = [g for g in games if needle in names(g).lower()]
    if not matches:
        raise KeyError(f"no game matching {name!r}")
    # prefer an exact English-name hit when the substring is ambiguous
    for g in matches:
        if (g.get("enGameName") or "").lower() == needle:
            return g
    return matches[0]


def tier(game):
    """Choose the default game route. DualSense emulation is set per pad."""
    if game.get("modDownLoadUrl"):
        mod = game.get("modName") or "(unnamed)"
        if mod == "XGameMonitor.exe":
            return "monitor"
        if mod == "ForzaDualSense.exe":
            return "telemetry"
        return "bespoke"
    if game.get("isVibration"):
        return "vibration"
    return "unknown"


def ds5_aware(game):
    """Report the catalog flag. Unlisted games can also use DualSense mode."""
    return bool(game.get("isPS5"))


def _claim(index, name, game):
    """Record a process name for a game, without displacing an earlier claim."""
    if name is not None and not isinstance(name, str):
        raise ValueError("expected an executable name to be a string")
    name = (name or "").strip().lower()
    if not name:
        return
    index.setdefault(name, game)
    if name.endswith(".exe"):
        index.setdefault(name[:-4], game)


def process_index(games=None):
    """Index primary process names before aliases, with and without .exe.

    Both Uncharted entries list u4 and tll as aliases, but each executable
    needs its own route. OVERWATCH also lists HorizonForbiddenWest and
    RiftApart. Claiming every primary name first keeps those games distinct.
    For equal-priority claims the first catalog entry wins.
    """
    games = games if games is not None else load()
    index = {}
    for g in games:
        if not isinstance(g, dict):
            raise ValueError("expected a game list entry to be an object")
        _claim(index, g.get("processGameName"), g)
    for g in games:
        aliases = g.get("processGameNames") or []
        if not isinstance(aliases, (list, tuple)):
            raise ValueError("expected processGameNames to be a list of executable names")
        for p in aliases:
            _claim(index, p, g)
    return index
