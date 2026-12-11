# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Flydigi's versioned realtime-audio and Horizon telemetry packages."""
from dataclasses import dataclass
import hashlib
import io
import json
import math
import re
import urllib.request
import zipfile
import zlib

from . import games, xhaptics_presets as presets

CATALOG = f"{games.API_URL}?version={presets.VERSION}"
CDN = "https://api-web.cdn.flydigi.com/realtime-audio/"
MAX_PACKAGE = 1024 * 1024
HORIZON_GAMES = ("444", "268", "3230")
RACING_PRESETS = ("balanced", "enhanced")


@dataclass(frozen=True)
class Game:
    gid: str
    name: str
    process: str

    @property
    def path(self):
        return presets.game_profile("default")


@dataclass(frozen=True)
class Package(Game):
    revision: str
    digest: str
    url: str

    @property
    def override(self):
        return presets.directory() / "packages" / f"{self.gid}.json"

    @property
    def path(self):
        return self.override if self.override.is_file() else presets.game_profile("default")


@dataclass(frozen=True)
class RacingPackage(Game):
    revision: str
    digest: str
    url: str

    @property
    def racing_path(self):
        # The inherited path remains the shared mix for audio sessions.
        return presets.directory() / "racing" / f"{self.gid}.json"


def _racing(game, field):
    backends = json.loads(field) if isinstance(field, str) else field
    if not isinstance(backends, dict) or "racing-telemetry" not in backends:
        return game
    item = backends["racing-telemetry"]
    if not isinstance(item, dict):
        raise ValueError(f"invalid telemetry publication for game {game.gid}")
    revision = str(item.get("revision"))
    digest = str(item.get("sha256"))
    url = str(item.get("downloadUrl"))
    if (not re.fullmatch(r"[0-9]{1,20}", revision) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not re.fullmatch(r"https?://api-web\.cdn\.flydigi\.com/pcspacegame/"
                                r"[0-9]{4}/[0-9]{2}/[0-9]{2}/[a-f0-9]{32}\.zip", url)):
        raise ValueError(f"invalid telemetry publication for game {game.gid}")
    return RacingPackage(game.gid, game.name, game.process, revision, digest,
                         url.replace("http://", "https://", 1))


def install_racing(package):
    """Replace both Horizon presets together after verifying the whole release."""
    blob = _download(package.url, MAX_PACKAGE)
    if hashlib.sha256(blob).hexdigest() != package.digest:
        raise ValueError(f"SHA-256 mismatch for game {package.gid}")
    profiles = {}
    names = RACING_PRESETS
    files = ["manifest.json", *(f"profiles/{name}.json" for name in names)]
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            if (sorted(archive.namelist()) != files
                    or sum(info.file_size for info in archive.infolist()) > MAX_PACKAGE):
                raise ValueError("unexpected racing archive contents or size")
            manifest = json.loads(archive.read("manifest.json"))
            slot = manifest["slots"]["telemetry"]
            if (manifest["schemaVersion"] != 1 or manifest["gameId"] != package.gid
                    or manifest["revision"] != package.revision or manifest["backend"] != "racing-telemetry"
                    or manifest["adapter"]["implementation"] != "forza-horizon-v1"
                    or slot["defaultProfileId"] != "balanced" or set(slot["profiles"]) != set(names)):
                raise ValueError("unsupported Horizon telemetry manifest")
            for name in names:
                path = f"profiles/{name}.json"
                if slot["profiles"][name]["file"] != path:
                    raise ValueError(f"invalid racing profile path for {name}")
                profile = json.loads(archive.read(path))
                algorithm = profile["algorithm"]
                config = algorithm["config"]
                settings = config["settings"]
                if (profile["schemaVersion"] != 1 or algorithm["implementation"] != "forza-haptics-v1"
                        or config["version"] != 53 or not isinstance(settings, dict) or not settings
                        or any(type(v) not in (int, float, bool) or not math.isfinite(v)
                               for v in settings.values())):
                    raise ValueError(f"unsupported racing profile {name}")
                profiles[name] = settings
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, KeyError, TypeError,
            AttributeError, OverflowError) as exc:
        raise ValueError(f"invalid racing package for {package.gid}: {exc}") from exc
    payload = dict(gameId=package.gid, revision=package.revision, version=53, profiles=profiles)
    games.write_download(package.racing_path, json.dumps(payload, allow_nan=False).encode())
    return names


def _download(url, limit):
    with urllib.request.urlopen(url, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"download exceeds {limit} bytes")
    return data


def _catalog(raw, *, include_telemetry=False):
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("status") != 0 or not isinstance(payload.get("data"), list):
        raise ValueError("invalid xHaptics catalog response")
    packages = {}
    for entry in payload["data"]:
        # profilePackages (without V1) contains a different StyleSpec format.
        if not isinstance(entry, dict):
            raise ValueError("invalid xHaptics catalog entry")
        field = entry.get("profilePackagesV1")
        if not field or entry.get("isRealtimeAudio") == 0:
            continue
        backends = json.loads(field) if isinstance(field, str) else field
        if not isinstance(backends, dict):
            raise ValueError("invalid profilePackagesV1")
        if "realtime-audio" not in backends:
            continue
        gid = str(entry.get("gid"))
        item = backends["realtime-audio"]
        if not isinstance(item, dict) or not re.fullmatch(r"[1-9][0-9]{0,15}", gid) or gid in packages:
            raise ValueError(f"invalid or duplicate realtime-audio game ID {gid}")
        rev = str(item.get("revision"))
        digest = str(item.get("sha256"))
        url = str(item.get("downloadUrl"))
        if (not re.fullmatch(r"[0-9]{1,20}", rev) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not re.fullmatch(re.escape(f"{CDN}{gid}/{digest}/") + r"[A-Za-z0-9_.-]+\.zip", url)):
            raise ValueError(f"invalid realtime-audio publication for game {gid}")
        name = entry.get("enGameName") or entry.get("gameName") or gid
        process = entry.get("processGameName") or ""
        if not isinstance(name, str) or not isinstance(process, str):
            raise ValueError(f"invalid name for game {gid}")
        packages[gid] = Package(gid, name, process, rev, digest, url)
    if not packages:
        raise ValueError("no single-config realtime-audio packages in the catalog")
    if include_telemetry:
        # Windows also lists racing titles with a separate UDP engine. They
        # can use the shared audio mix, but have no audio package to install.
        for entry in payload["data"]:
            gid = str(entry.get("gid"))
            if entry.get("isRacingTelemetry") != 1 or gid in packages:
                continue
            name = entry.get("enGameName") or entry.get("gameName") or gid
            process = entry.get("processGameName") or ""
            if (re.fullmatch(r"[1-9][0-9]{0,15}", gid) and isinstance(name, str)
                    and isinstance(process, str)):
                name = re.sub(r"^ForzaHorizon *(\d+)$", r"Forza Horizon \1", name)
                packages[gid] = _racing(Game(gid, name, process), entry.get("profilePackages"))
    return list(packages.values())


def catalog(refresh=False, *, include_telemetry=False):
    path = presets.directory() / "catalog.json"
    if not refresh:
        return _catalog(path.read_bytes(), include_telemetry=include_telemetry) if path.is_file() else []
    raw = _download(CATALOG, 4 * MAX_PACKAGE)
    packages = _catalog(raw, include_telemetry=include_telemetry)
    games.write_download(path, raw)
    return packages


def select(packages, query):
    needle = query.strip().casefold()
    if not needle:
        raise ValueError("specify a game name, process or game ID")
    matches = [p for p in packages if needle in (p.gid, p.name.casefold(), p.process.casefold())]
    if not matches and not needle.isdecimal():
        matches = [p for p in packages if needle in p.name.casefold() or needle in p.process.casefold()]
    if not matches:
        raise ValueError(f"no xHaptics package matching {query!r}. Run tools/fetch-configs --xhaptics-list")
    if len(matches) > 1:
        choices = ", ".join(f"{p.gid} {p.name}" for p in matches)
        raise ValueError(f"ambiguous game {query!r}. Select an ID from {choices}")
    return matches[0]


def _module(kind, source):
    ref = source["profile"]
    if not isinstance(ref, str) or not re.fullmatch(kind + r"/[A-Za-z0-9_-][A-Za-z0-9_.-]*", ref):
        raise ValueError(f"invalid {kind} reference {ref!r}")
    path = presets.directory() / "dsp_profiles" / (ref + ".json")
    if not path.is_file():
        raise ValueError(f"missing {ref}. Run tools/fetch-configs --xhaptics first")
    module = json.loads(path.read_bytes())
    if module.get("module") != kind or module.get("id") != ref.split("/")[1]:
        raise ValueError(f"wrong DSP preset for {ref}")
    if kind in ("grip_dsp", "trigger_dsp") and module.get("algorithm") != "hpss-mapper-v2":
        raise ValueError(f"unsupported audio algorithm in {ref}")
    return ref


def module_choices():
    result = {}
    for kind in ("auto_gain", "voice_vad", "grip_dsp", "trigger_dsp", "fusion_dsp"):
        result[kind] = []
        for path in sorted((presets.directory() / "dsp_profiles" / kind).glob("*.json")):
            try:
                ref = _module(kind, {"profile": f"{kind}/{path.stem}"})
            except (ValueError, OSError, AttributeError):
                continue
            result[kind].append(ref)
    return result


def _number(value, maximum=3.4028234663852886e38):
    if type(value) not in (int, float) or not 0 <= value <= maximum or not math.isfinite(value):
        raise ValueError(f"invalid mix value {value!r}")


def validate_profile(config, gid):
    if (config["schemaVersion"] not in (2, 3) or config["id"] != gid
            or not isinstance(config["runtime"], dict)):
        raise ValueError(f"wrong schema, ID or routing for game {gid}")
    refs = []
    for pair in ("grip", "trigger"):
        mix = config[pair]["mix"]
        _number(mix["handoverMs"], 1000)
        for key in (pair, "fusion"):
            source = mix[key]
            if source["enabled"] is False:
                continue
            if source["enabled"] is not True:
                raise ValueError(f"invalid {pair} source switch")
            _number(source["gain"])
            if pair == "trigger" and key == "fusion":
                _number(source["leftWeight"])
                _number(source["rightWeight"])
            refs.append(_module(key + "_dsp", source))
    if not refs:
        raise ValueError("no enabled motor sources")
    for key, kind in (("autoGain", "auto_gain"), ("voiceVad", "voice_vad")):
        source = config.get(key, {})
        if source.get("enabled", key == "autoGain" and bool(source.get("profile"))):
            refs.append(_module(kind, source))
    return list(dict.fromkeys(refs))


def install(package):
    """Verify the published archive before replacing the active game JSON."""
    default = json.loads(presets.game_profile("default").read_bytes())
    blob = _download(package.url, MAX_PACKAGE)
    if hashlib.sha256(blob).hexdigest() != package.digest:
        raise ValueError(f"SHA-256 mismatch for game {package.gid}")
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            if archive.namelist() != ["config.json"] or archive.getinfo("config.json").file_size > MAX_PACKAGE:
                raise ValueError("expected a single bounded config.json")
            raw = archive.read("config.json")
        config = json.loads(raw)
        refs = validate_profile(config, package.gid)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"invalid xHaptics package for {package.gid}: {exc}") from exc
    # Keep one shared baseline. A refresh may also retire a previous override.
    if config == dict(default, id=package.gid):
        package.override.unlink(missing_ok=True)
    else:
        games.write_download(package.override, raw)
    return refs
