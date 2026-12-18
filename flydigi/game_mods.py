# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Download desktop archives and select data for the two Linux helpers."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Callable, Iterable
import zipfile

from . import downloads, forza, games, monitor
from .codecs.game_rules import MAX_CONFIG
from .host import environment
from .runtime.processes import executable
from .storage import files

MAX_ARCHIVE = 32 << 20
FORZA_RULES_GID = 268  # Horizon 5 supplies the shared rules for all Forza titles.


def archive_directory(root: Path) -> Path:
    """Keep complete ZIPs in the checkout or the installed app's user data."""
    return (games.DATA_DIR if environment.PACKAGED or environment.APPIMAGE else root) / "mods"


@dataclass
class BatchResult:
    forza_listed: bool = False
    monitors: int = 0
    archives: int = 0
    failures: int = 0


def fetch_batch(entries: Iterable[dict], *, monitor_configs: bool, archive_dir: Path | None,
                on_forza: Callable[[Path], None], on_error: Callable[[str, str], None]) -> BatchResult:
    """Fetch shared rules and requested extras, continuing after each failed title."""
    result = BatchResult()
    for entry in entries:
        if not entry.get("modDownLoadUrl"):
            continue
        route = games.tier(entry)
        shared = route == "telemetry" and entry.get("gid") == FORZA_RULES_GID
        monitored = monitor_configs and route == "monitor"
        if not (shared or monitored or archive_dir is not None):
            continue
        if shared:
            result.forza_listed = True
        try:
            path = fetch(entry, config=shared or monitored, archive_dir=archive_dir)
        except (OSError, ValueError) as exc:
            result.failures += 1
            on_error(entry.get("enGameName") or str(entry["id"]), str(exc))
            continue
        if shared:
            on_forza(path)
        if monitored:
            result.monitors += 1
        if archive_dir is not None:
            result.archives += 1
    return result


def _url(entry: dict) -> str:
    url = entry.get("modDownLoadUrl")
    if not isinstance(url, str):
        raise ValueError("missing game archive URL")
    if re.fullmatch(
            r"https://tencent-android\.cdn\.flydigi\.com/PC/MOD/(?:[0-9]+/)+[A-Za-z0-9_-][A-Za-z0-9_.-]*\.zip",
            url):
        return url
    return downloads.archive_url(url)


def _config(entry: dict, archive: zipfile.ZipFile) -> tuple[Path, bytes]:
    route = games.tier(entry)
    is_monitor = route == "monitor"
    if is_monitor:
        process = executable(entry.get("processGameName") or "")
        if not process:
            raise ValueError("missing XGameMonitor process name")
        candidates = [m for m in archive.infolist() if "/configs/" in m.filename
                      and m.filename.endswith(".json")
                      and Path(m.filename).name.lower().startswith(process + ".")]
    elif route == "telemetry":
        candidates = [m for m in archive.infolist() if Path(m.filename).name == "config.default.json"]
    else:
        raise ValueError("this game has no supported helper config")
    if len(candidates) != 1 or candidates[0].file_size > MAX_CONFIG:
        raise ValueError("expected one matching, bounded game config")
    member = candidates[0]
    if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ValueError("unsupported config compression")
    raw = archive.read(member)
    if is_monitor:
        monitor.parse_config(raw, expected_process=process)
        return games.DATA_DIR / "configs/monitor" / Path(member.filename).name, raw
    forza.parse_config(raw)
    return games.DATA_DIR / "configs/forza.json", raw


def fetch(entry: dict, *, config: bool = True, archive_dir: Path | None = None) -> Path:
    """Fetch once, optionally keeping both the archive and its helper config."""
    if not config and archive_dir is None:
        raise ValueError("choose a helper config or an archive directory")
    archive_path = None
    if archive_dir is not None:
        name = f"{entry['id']:03d}_{entry.get('enGameName') or 'unknown'}"
        archive_path = archive_dir / (name.replace("/", "_").replace(" ", "_")[:48] + ".zip")
        if archive_path.is_file() and zipfile.is_zipfile(archive_path):
            if not config:
                return archive_path
            # Always refresh requested rules from the current URL.
            archive_path = None
    data = downloads.read(_url(entry), MAX_ARCHIVE, timeout=60)
    with downloads.archive(data, maximum=128 << 20, members=1024, label="game archive") as archive:
        selected = _config(entry, archive) if config else None
    if archive_path is not None:
        files.write_atomic(archive_path, data)
    if selected:
        target, raw = selected
        files.write_atomic(target, raw)
        return target
    assert archive_path is not None
    return archive_path
