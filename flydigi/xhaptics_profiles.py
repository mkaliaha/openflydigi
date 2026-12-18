# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""User-owned xHaptics settings, independent of downloads and controller slots."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re

from . import xhaptics_games as catalog, xhaptics_presets as presets
from .storage import files


def directory():
    root = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(root) / "flydigi" / "xhaptics"


def _named(folder, name):
    if not re.fullmatch(r"[\w-][\w .-]{0,79}", name) or name.endswith((".", " ")):
        raise ValueError("use a name of up to 80 letters, numbers, spaces, dots, underscores or hyphens")
    return directory() / folder / (name.casefold() + ".json")


def _read(path):
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("settings"), dict):
        raise ValueError(f"invalid or unsupported xHaptics settings in {path}")
    return data


def _write(path, data):
    raw = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode() + b"\n"
    if not path.exists() or path.read_bytes() != raw:
        files.write_atomic(path, raw)


@contextmanager
def editing():
    """Serialize read-modify-write commands. Playback only reads atomic files."""
    root = directory()
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def add(name, process=None):
    path = _named("custom", name)
    if name.casefold() == "default" or name.isdecimal() or name.lower().endswith(".json") or path.exists():
        raise ValueError("reserved or existing custom game name")
    if process is not None and (not process.strip() or "/" in process or "\\" in process):
        raise ValueError("use an executable name for --process")
    _write(path, dict(version=1, name=name, process=process, settings={}))


def inventory():
    root = directory()
    return {
        "custom": [{"name": d["name"], "process": d.get("process")}
                   for d in (_read(p) for p in sorted((root / "custom").glob("*.json")))],
        "games": [p.stem for p in sorted((root / "games").glob("*.json")) if _read(p)["settings"]],
        "saved": [_read(p)["name"] for p in sorted((root / "saved").glob("*.json"))],
    }


def resolve(name, *, packages=None):
    """Return a base profile and the ordered files that override it."""
    layers = [directory() / "global.json"]
    if name == "default":
        return presets.default_profile(), layers
    if Path(name).name != name or name.endswith(".json"):
        return presets.profile_file(Path(name)), []
    try:
        custom = _named("custom", name)
    except ValueError:
        custom = None  # Catalog titles can contain punctuation.
    if custom and custom.is_file():
        return presets.default_profile(), layers + [custom]
    local = presets.directory() / "game_profiles" / (name + ".json")
    if local.is_file():
        return local, []
    if packages is None:
        packages = catalog.catalog(include_telemetry=True)
    if not packages:
        raise ValueError("run tools/fetch-configs --xhaptics-list or add a custom game with tools/xhaptics-profiles add")
    package = catalog.select(packages, name)
    return package.path, layers + [directory() / "games" / (package.gid + ".json")]


# Only expose settings consumed by the renderer. Keep identifiers, schema,
# translations and module internals in the downloaded profile.
_FIELDS = {
    "voiceVad.enabled": bool, "voiceVad.profile": str,
    "autoGain.enabled": bool, "autoGain.profile": str,
    "runtime.triggerMixStartPct": (0, 99.9), "runtime.triggerMixFullPct": (.1, 100),
    "runtime.triggerMixCurve": (.1, 8), "runtime.triggerDuckGripPct": (0, 100),
    "runtime.gripActiveHoldSec": (1, 1800), "runtime.fusionReleaseMs": (0, 5000),
    "trigger.mix.fusion.leftWeight": (0, 3.4028234e38),
    "trigger.mix.fusion.rightWeight": (0, 3.4028234e38),
}
for _pair in ("grip", "trigger"):
    _FIELDS[f"{_pair}.mix.handoverMs"] = (0, 1000)
    for _source in (_pair, "fusion"):
        _prefix = f"{_pair}.mix.{_source}."
        _FIELDS.update({_prefix + "enabled": bool, _prefix + "profile": str, _prefix + "gain": (0, 3.4028234e38)})


def _flatten(data, prefix=""):
    result = {}
    for key, value in data.items():
        field = prefix + key
        if "." in key:
            raise ValueError(f"expected nested JSON at {field}")
        if isinstance(value, dict):
            result.update(_flatten(value, field + "."))
        else:
            result[field] = value
    return result


def _nested(values):
    result = {}
    for field, value in values.items():
        *parents, key = field.split(".")
        branch = result
        for parent in parents:
            branch = branch.setdefault(parent, {})
        branch[key] = value
    return result


def _check(values):
    for key, value in values.items():
        rule = _FIELDS.get(key)
        if isinstance(rule, tuple):
            if (type(value) in (float, int) and rule[0] <= value <= rule[1]
                    and (key != "runtime.triggerDuckGripPct" or type(value) is int)):
                continue
        elif rule is not None and type(value) is rule:
            continue
        raise ValueError(f"unknown setting or invalid value for {key}: {value!r}")


def _base_values(path):
    profile = json.loads(path.read_bytes())
    sections = {k: profile[k] for k in ("autoGain", "voiceVad", "runtime", "grip", "trigger") if k in profile}
    values = {k: v for k, v in _flatten(sections).items() if k in _FIELDS}
    values.setdefault("autoGain.enabled", bool(values.get("autoGain.profile")))
    return values


def _validate(values):
    _check(values)
    config = _nested(values)
    runtime = config.get("runtime", {})
    if runtime.get("triggerMixStartPct", 0) + .1 > runtime.get("triggerMixFullPct", 100):
        raise ValueError("trigger mix start must be at least 0.1 percentage points below full pressure")
    for pair in ("grip", "trigger"):
        mix = config[pair]["mix"]
        if not (mix[pair]["enabled"] or mix["fusion"]["enabled"]):
            raise ValueError(f"keep at least one {pair} source enabled")
    catalog.validate_profile(dict(config, id="user", schemaVersion=3), "user")


class Profile:
    def __init__(self, name, *, packages=None):
        base, layers = resolve(name, packages=packages)
        if not layers:
            raise ValueError("choose default, a catalog game or a registered custom game")
        self.inherited = _base_values(base)
        for path in layers[:-1]:
            if path.exists():
                self.inherited.update(_flatten(_read(path)["settings"]))
        self.path = layers[-1]

    def _data(self):
        return _read(self.path) if self.path.exists() else dict(version=1, settings={})

    def show(self, overrides=False):
        changes = _flatten(self._data()["settings"])
        values = changes if overrides else {**self.inherited, **changes}
        _check(values)
        return _nested(values)

    def editor_values(self):
        changes = _flatten(self.show(overrides=True))
        values = {**self.inherited, **changes}
        _validate(values)
        return values, list(changes)

    def _replace(self, data, changes):
        effective = {**self.inherited, **changes}
        _validate(effective)
        data["settings"] = _nested({k: v for k, v in changes.items() if v != self.inherited.get(k)})
        if self.path == directory() / "global.json":
            self._check_dependents(data["settings"])
        _write(self.path, data)

    def _check_dependents(self, settings):
        # A global edit can disable the only source left in a per-game mix.
        root = directory()
        changes = _flatten(settings)
        for folder in ("games", "custom"):
            for path in (root / folder).glob("*.json"):
                local = _flatten(_read(path)["settings"])
                if not local:
                    continue
                base = self.inherited
                if folder == "games":
                    package = presets.directory() / "packages" / path.name
                    if package.is_file():
                        base = _base_values(package)
                try:
                    _validate({**base, **changes, **local})
                except ValueError as exc:
                    raise ValueError(f"conflict with {path.stem}: {exc}") from exc

    def set(self, changes):
        data = self._data()
        self._replace(data, {**_flatten(data["settings"]), **changes})

    def reset(self, keys):
        data = self._data()
        changes = _flatten(data["settings"]) if keys else {}
        for key in keys:
            if key not in _FIELDS:
                raise ValueError(f"unknown setting {key}")
            changes.pop(key, None)
        self._replace(data, changes)

    def save(self, name):
        path = _named("saved", name)
        settings = self.show()
        _validate(_flatten(settings))
        _write(path, dict(version=1, name=name, settings=settings))

    def restore(self, name):
        snapshot = _read(_named("saved", name))
        values = _flatten(snapshot["settings"])
        _validate(values)
        self._replace(self._data(), values)
