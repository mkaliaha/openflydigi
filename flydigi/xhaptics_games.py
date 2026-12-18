# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Realtime audio and Horizon telemetry in Flydigi's Engine catalog."""
from dataclasses import dataclass
import hashlib
import json
import math
import re

from . import downloads, games, xhaptics_presets as presets
from .runtime.processes import executable
from .storage import files

CDN = "https://api-web.cdn.flydigi.com/realtime-audio/"
MAX_PACKAGE = 1024 * 1024
HORIZON_GAMES = ("444", "268", "3230")
RACING_PRESETS = ("balanced", "enhanced")


@dataclass(frozen=True)
class Game:
    gid: str
    name: str
    process: str
    aliases: tuple[str, ...]

    @property
    def path(self):
        return presets.default_profile()


@dataclass(frozen=True)
class _Publication(Game):
    revision: str
    digest: str
    url: str

    def contents(self, *names):
        blob = downloads.read(self.url, MAX_PACKAGE)
        if hashlib.sha256(blob).hexdigest() != self.digest:
            raise ValueError(f"SHA-256 mismatch for game {self.gid}")
        with downloads.archive(blob, maximum=MAX_PACKAGE, members=len(names),
                               label="xHaptics package") as archive:
            if sorted(archive.namelist()) != sorted(names):
                raise ValueError(f"unexpected xHaptics package contents for game {self.gid}")
            return {name: archive.read(name) for name in names}


@dataclass(frozen=True)
class Package(_Publication):
    @property
    def override(self):
        return presets.directory() / "packages" / f"{self.gid}.json"

    @property
    def path(self):
        return self.override if self.override.is_file() else presets.default_profile()


@dataclass(frozen=True)
class RacingPackage(_Publication):
    @property
    def racing_path(self):
        # The inherited path remains the shared mix for audio sessions.
        return presets.directory() / "racing" / f"{self.gid}.json"


def _backends(field):
    if not field:
        return {}
    if isinstance(field, str):
        field = files.decode(field, maximum=games.MAX_CATALOG, label="game packages")
    if not isinstance(field, dict):
        raise ValueError("invalid game packages")
    return field


def _publication(entry, owners):
    # Only V1 has the renderer's single-config audio format. The other
    # field carries StyleSpec audio and the separate racing publication.
    audio = {} if entry.get("isRealtimeAudio") == 0 else _backends(entry.get("profilePackagesV1"))
    racing = "realtime-audio" not in audio
    if racing and entry.get("isRacingTelemetry") != 1:
        return None
    gid = str(entry.get("gid"))
    name = entry.get("enGameName") or entry.get("gameName") or gid
    process = (entry.get("processGameName") or "").strip()
    if (not re.fullmatch(r"[1-9][0-9]{0,15}", gid)
            or not isinstance(name, str)):
        raise ValueError(f"invalid game identity for {gid}")
    aliases = games.owned_aliases(entry, owners)
    if racing:
        name = re.sub(r"^ForzaHorizon *(\d+)$", r"Forza Horizon \1", name)
        backends = _backends(entry.get("profilePackages"))
        if "racing-telemetry" not in backends:
            return Game(gid, name, process, aliases)
        item = backends["racing-telemetry"]
    else:
        item = audio["realtime-audio"]
    if not isinstance(item, dict):
        raise ValueError(f"invalid publication for game {gid}")
    revision = str(item.get("revision"))
    digest = str(item.get("sha256"))
    url = item.get("downloadUrl")
    if not re.fullmatch(r"[0-9]{1,20}", revision) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError(f"invalid publication for game {gid}")
    if racing:
        return RacingPackage(gid, name, process, aliases, revision, digest, downloads.archive_url(url))
    pattern = re.escape(f"{CDN}{gid}/{digest}/") + r"[A-Za-z0-9_.-]+\.zip"
    if not isinstance(url, str) or not re.fullmatch(pattern, url):
        raise ValueError(f"invalid realtime-audio URL for game {gid}")
    return Package(gid, name, process, aliases, revision, digest, url)


def _packages(entries, owners):
    """Check all publications before caching even for audio-only callers."""
    audio, telemetry = [], []
    seen = set()
    for entry in entries:
        game = _publication(entry, owners)
        if game is None:
            continue
        if game.gid in seen:
            raise ValueError(f"duplicate xHaptics game ID {game.gid}")
        seen.add(game.gid)
        (audio if isinstance(game, Package) else telemetry).append(game)
    if not audio:
        raise ValueError("no single-config realtime-audio packages in the catalog")
    return audio + telemetry


def catalog(refresh=False, *, include_telemetry=False):
    path = presets.directory() / "catalog.json"
    if not refresh and not path.is_file():
        return []
    packages = games.catalog(path, refresh=refresh, engine_version=presets.VERSION, parse=_packages)
    return packages if include_telemetry else [p for p in packages if isinstance(p, Package)]


def publications(*, refresh=False):
    """Limit download selection to games with an actual release."""
    return [p for p in catalog(refresh=refresh, include_telemetry=True) if isinstance(p, _Publication)]


def install_racing(package):
    """Replace both Horizon presets together after verifying the whole release."""
    profiles = {}
    names = RACING_PRESETS
    contents = package.contents("manifest.json", *(f"profiles/{name}.json" for name in names))
    try:
        manifest = files.decode(contents["manifest.json"], maximum=MAX_PACKAGE, label="racing manifest")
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
            profile = files.decode(contents[path], maximum=MAX_PACKAGE, label="racing profile")
            algorithm = profile["algorithm"]
            config = algorithm["config"]
            settings = config["settings"]
            if (profile["schemaVersion"] != 1 or algorithm["implementation"] != "forza-haptics-v1"
                    or config["version"] != 53 or not isinstance(settings, dict) or not settings
                    or any(type(v) not in (int, float, bool) or not math.isfinite(v)
                           for v in settings.values())):
                raise ValueError(f"unsupported racing profile {name}")
            profiles[name] = settings
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError(f"invalid racing package for {package.gid}: {exc}") from exc
    payload = dict(gameId=package.gid, revision=package.revision, version=53, profiles=profiles)
    files.write_atomic(package.racing_path, json.dumps(payload, allow_nan=False).encode())
    return names


def select(packages, query):
    needle = query.strip().casefold()
    if not needle:
        raise ValueError("specify a game name, process or game ID")
    stem = executable(query)
    matches = [p for p in packages if needle in (p.gid, p.name.casefold())
               or (stem and stem == executable(p.process))]
    if not matches and not needle.isdecimal():
        matches = [p for p in packages if stem in p.aliases]
    if not matches and not needle.isdecimal():
        matches = [p for p in packages if needle in p.name.casefold() or needle in p.process.casefold()
                   or any(needle in alias for alias in p.aliases)]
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
    default = json.loads(presets.default_profile().read_bytes())
    raw = package.contents("config.json")["config.json"]
    try:
        config = files.decode(raw, maximum=MAX_PACKAGE, label="audio profile")
        refs = validate_profile(config, package.gid)
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError(f"invalid xHaptics package for {package.gid}: {exc}") from exc
    # Keep one shared baseline. A refresh may also retire a previous override.
    if config == dict(default, id=package.gid):
        package.override.unlink(missing_ok=True)
    else:
        files.write_atomic(package.override, raw)
    return refs
