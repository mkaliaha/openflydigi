# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Adaptive-trigger game list and shared download policy for both catalogs."""
import os
from pathlib import Path

from . import downloads
from .runtime.processes import executable
from .storage import files

API_URL = "https://api.flydigi.com/pc/adapter_trigger/list"
DESKTOP_VERSION = "4.2.3.1"
SOURCE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "openflydigi"
MAX_CATALOG = 4 << 20


def data_path(relative):
    """Read shared downloads first, including existing checkout data as a fallback."""
    path = DATA_DIR / relative
    if path.exists():
        return path
    return SOURCE_DIR / relative


def _decode_catalog(raw, *, require_status=True):
    payload = files.decode(raw, maximum=MAX_CATALOG, label="game catalog")
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("expected a game list in 'data'")
    # Older checkout lists and user-provided fixtures can omit the API status.
    status = payload.get("status", None if require_status else 0)
    if type(status) is not int or status != 0:
        raise ValueError("invalid Flydigi game catalog status")
    return payload["data"]


def catalog(path, *, refresh=False, engine_version=None, parse=None, timeout=30):
    """Read one client view. Only publish downloads the consumer can use."""
    desktop = engine_version is None
    if refresh:
        # The query alone does not select Engine data. Both clients send
        # appVersion, but only the Engine repeats its version in the URL.
        headers = {"appVersion": engine_version or DESKTOP_VERSION,
                   "language": "en" if desktop else "en-US", "Accept-Encoding": "gzip"}
        raw = downloads.read(f"{API_URL}?version={engine_version or '0'}", MAX_CATALOG,
                             timeout=timeout, headers=headers)
    else:
        raw = files.read(path, maximum=MAX_CATALOG, label="game catalog")
    entries = _decode_catalog(raw, require_status=refresh or not desktop)
    # Validate all names before publication. A disabled sibling can still own
    # a primary executable that another package lists as an alias.
    owners = process_index(entries) if refresh or parse else None
    if refresh:
        _check_download(entries, desktop=desktop)
    result = parse(entries, owners) if parse else entries
    if refresh:
        files.write_atomic(path, raw)
    return result


def _check_download(entries, *, desktop):
    from . import effects

    if not entries:
        raise ValueError("empty Flydigi game catalog")
    if any(not isinstance(g, dict) or g.get("isMod") not in (0, 1) for g in entries):
        raise ValueError("invalid Flydigi game catalog entry")
    # Both views carry audio packages and mod URLs. Only the desktop view
    # enables mods. Older headerless Engine caches remain readable offline.
    if any(g["isMod"] for g in entries) != desktop:
        client = "Space Station" if desktop else "Flydigi Engine"
        raise ValueError(f"expected the {client} game list")
    ids = set()
    for game in entries:
        key = game.get("id" if desktop else "gid")
        if type(key) is not int or key <= 0 or key in ids:
            raise ValueError("invalid or duplicate game ID")
        ids.add(key)
        if any(game.get(k) is not None and not isinstance(game[k], str)
               for k in ("enGameName", "gameName", "modName", "modDownLoadUrl")):
            raise ValueError(f"invalid game metadata for {key}")
        if any(game.get(k, 0) not in (0, 1)
               for k in ("isVibration", "isPS5", "isRealtimeAudio", "isRacingTelemetry")):
            raise ValueError(f"invalid game flags for {key}")
        if not names(game).strip() or not (game.get("processGameName") or "").strip():
            raise ValueError(f"missing game or process name for {key}")
        if desktop and game.get("isVibration"):
            effects.vibration_bindings(game)


def fetch_gamelist(path=None, timeout=30):
    return catalog(path or DATA_DIR / "gamelist.json", refresh=True, timeout=timeout)


def load(path=None):
    source = data_path("gamelist.json") if path is None else path
    try:
        return catalog(source)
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
    stem = executable(name or "")
    if not stem:
        return
    owner = index.setdefault(stem, game)
    index.setdefault(stem + ".exe", owner)


def process_aliases(game):
    aliases = game.get("processGameNames")
    if aliases is None:
        return ()
    if not isinstance(aliases, (list, tuple)) or not all(isinstance(p, str) for p in aliases):
        raise ValueError("expected processGameNames to be a list of executable names")
    return aliases


def owned_aliases(game, owners):
    """Keep distinct aliases in catalog order after resolving primary claims."""
    primary = executable(game.get("processGameName") or "")
    stems = dict.fromkeys(map(executable, process_aliases(game)))
    return tuple(stem for stem in stems if stem and stem != primary and owners.get(stem) is game)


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
        for p in process_aliases(g):
            _claim(index, p, g)
    return index
