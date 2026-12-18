# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""XGameMonitor-equivalent engine: read game memory, drive trigger effects.

Flydigi's XGameMonitor.exe is a generic engine -- all 31 games it supports are
just different JSON configs. The per-game logic is a set of pointer chains into
the game's memory plus conditions on the values read.

On Windows that needs OpenProcess + ReadProcessMemory (their XHelper.dll). On
Linux the equivalent is pread on /proc/<pid>/mem, with the module base taken
from /proc/<pid>/maps -- no injection and no Wine-side helper, so the game runs
untouched under Proton.

Chain semantics, decompiled from XHelper.dll!readXData:

    addr  = module_base + offsets[0]
    value = read_u64(addr)                        # always an 8-byte read
    if value == 0: return 0                       # hard fail, first hop only
    for off in offsets[1:]:
        base  = value if value else module_base   # zero falls back to base
        value = read_u64(base + off)              # read failure -> 0
    return value & 0xFFFFFFFF                     # truncated to uint32

The declared `type` in vDefines is not used for the read size; every hop reads
8 bytes and the result is truncated.

Requires kernel.yama.ptrace_scope = 0 (or CAP_SYS_PTRACE) to read another
process's memory as the same user.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import struct
import time

from .codecs import game_rules
from .effects import common_effect_payload
from .runtime.processes import command_names, executable, has_executable_mapped
from .storage import files

SIDE_LEFT = 1
SIDE_RIGHT = 2
UINT32_MASK = 0xFFFFFFFF


class ProcessNotFound(Exception):
    pass


class ModuleNotFound(Exception):
    pass


def config_text(raw: bytes) -> str:
    """Newtonsoft tolerates trailing commas and BOMs. Some configs need both."""
    return re.sub(r",(\s*[}\]])", r"\1", raw.decode("utf-8-sig"))


def _trigger(trigger: object, *, default: bool = False) -> None:
    if trigger is None:
        return
    if (not isinstance(trigger, dict) or type(trigger.get("use_default", False)) is not bool
            or (default and trigger.get("use_default"))):
        raise ValueError("invalid XGameMonitor trigger")
    for side in ("left", "right"):
        if trigger.get(side) is not None:
            game_rules.validate_effect(trigger[side], "param")


def _match_type(condition: dict) -> str:
    mode = condition.get("match_type", "and")
    if mode not in ("and", "or"):
        raise ValueError("invalid XGameMonitor match_type")
    return mode


def _comparison(item: dict) -> tuple[str, int]:
    op = item.get("op")
    value = item.get("value")
    if (not isinstance(op, str) or op not in game_rules.COMPARISONS
            or not isinstance(value, (str, int)) or isinstance(value, bool)):
        raise ValueError("invalid XGameMonitor comparison")
    return op, int(value)


def _validate_condition(condition: object) -> None:
    if (not isinstance(condition, dict)
            or not isinstance(condition.get("items"), list) or not condition["items"]):
        raise ValueError("invalid XGameMonitor condition")
    _match_type(condition)
    for item in condition["items"]:
        if (not isinstance(item, dict) or not isinstance(item.get("use_define"), str)
                or type(item.get("modNum", 0)) is not int):
            raise ValueError("invalid XGameMonitor condition item")
        if item.get("op") == "in":
            values = item.get("values")
            if not isinstance(values, list) or not all(type(v) in (str, int) for v in values):
                raise ValueError("invalid XGameMonitor comparison list")
        else:
            _comparison(item)


def parse_config(raw: bytes, *, expected_process: str | None = None) -> dict:
    """Decode and check the same rules for installation and playback."""
    config = files.decode(config_text(raw), maximum=game_rules.MAX_CONFIG, label="XGameMonitor config")
    if not isinstance(config, dict):
        raise ValueError("expected an XGameMonitor config object")
    name = config.get("process_name")
    defines = config.get("vDefines")
    filters = config.get("vFilters")
    if (not isinstance(name, str) or not executable(name)
            or (expected_process is not None and executable(name) != expected_process)
            or not isinstance(config.get("module_name"), (str, type(None)))
            or not game_rules.valid_duration(config.get("period", 1000), milliseconds=True)
            or not isinstance(defines, list) or not defines or not isinstance(filters, list)):
        raise ValueError("invalid or mismatched XGameMonitor config")
    for define in defines:
        if (not isinstance(define, dict) or not isinstance(define.get("name", ""), str)
                or not isinstance(define.get("offset"), list) or not define["offset"]
                or not all(type(offset) is int for offset in define["offset"])):
            raise ValueError("invalid XGameMonitor definition")
    _trigger(config.get("trigger_default"), default=True)
    for rule in filters:
        if not isinstance(rule, dict) or type(rule.get("priority", 0)) is not int:
            raise ValueError("invalid XGameMonitor filter")
        watch = rule.get("watch_change_define", [])
        if not isinstance(watch, list) or not all(isinstance(key, str) for key in watch):
            raise ValueError("invalid XGameMonitor watch list")
        _validate_condition(rule.get("vCondition"))
        _trigger(rule.get("trigger"))
        after = rule.get("trigger_after")
        if after is not None:
            if not isinstance(after, dict) or not game_rules.valid_duration(after.get("duration", 0), milliseconds=True):
                raise ValueError("invalid delayed XGameMonitor trigger")
            _trigger(after.get("trigger"))
    return config


def load_config(path: Path | str) -> dict:
    return parse_config(files.read(path, maximum=game_rules.MAX_CONFIG, label="XGameMonitor config"))


def find_process(process_name):
    """Find a running game by its configured process name.

    Matching on the command line alone is not enough: under Steam and Proton a
    whole chain of wrappers (reaper, pressure-vessel, pv-adverb, steam.exe)
    carries the game's path in its cmdline. Those match by name but have no PE
    mapped, so require the candidate to have actually mapped the executable.
    """
    stem = executable(process_name)
    exe_name = stem + ".exe"
    wanted = {stem, exe_name}

    fallback = None
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        if not (command_names(entry) & wanted):
            continue
        if has_executable_mapped(entry, exe_name):
            return int(entry)
        if fallback is None:
            fallback = int(entry)
    if fallback is not None:
        raise ProcessNotFound(
            f"found processes matching {process_name!r} but none had "
            f"{exe_name} mapped -- they are probably Steam/Proton wrappers")
    raise ProcessNotFound(f"no process matching {process_name!r}")


def find_module_base(pid, module_name):
    """Lowest mapped address of the module's image in the target process.

    With module_name unset (true for every shipped config) this resolves the
    main executable, matching xHelperInit's Module32Next behaviour.
    """
    wanted = module_name.lower() if module_name else None
    if wanted and not wanted.endswith(".exe"):
        wanted += ".exe"
    best = None
    best_path = None
    # Wine maps the PE at its image base (typically 0x140000000 for a 64-bit
    # game), so the lowest mapping of the executable is the module base.
    with open(f"/proc/{pid}/maps") as fh:
        for line in fh:
            parts = line.split(None, 5)
            if len(parts) < 6:
                continue
            path = parts[5].strip()
            base = os.path.basename(path).lower()
            if wanted:
                if base != wanted:
                    continue
            elif not base.endswith(".exe"):
                continue
            start = int(parts[0].split("-")[0], 16)
            if best is None or start < best:
                best, best_path = start, path
    if best is None:
        raise ModuleNotFound(f"no module mapping found in pid {pid}")
    return best, best_path


class MemoryReader:
    """Reads another process's memory via /proc/<pid>/mem."""

    def __init__(self, pid):
        self.pid = pid
        self.fd = os.open(f"/proc/{pid}/mem", os.O_RDONLY)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def read_u64(self, address):
        """Return an 8-byte little-endian value, or None if unreadable."""
        if address <= 0 or address > 0x7FFFFFFFFFFF:
            return None
        try:
            data = os.pread(self.fd, 8, address)
        except OSError:
            return None
        if len(data) != 8:
            return None
        return struct.unpack("<Q", data)[0]


def read_chain(reader, module_base, offsets):
    """Walk a pointer chain. See module docstring for the exact semantics."""
    if not offsets:
        return 0
    value = reader.read_u64(module_base + offsets[0])
    if not value:
        return 0
    for offset in offsets[1:]:
        base = value if value else module_base
        value = reader.read_u64(base + offset) or 0
    return value & UINT32_MASK


def _condition_ok(item, values):
    """Evaluate one condition item against the current define values."""
    current = values.get(item.get("use_define"))
    if current is None:
        return False
    mod_num = item.get("modNum") or 0
    if mod_num > 0:
        current = current // mod_num * mod_num
    op = item.get("op")
    if op == "in":
        return str(current) in [str(v) for v in (item.get("values") or [])]
    try:
        op, expected = _comparison(item)
    except ValueError:
        return False
    return game_rules.COMPARISONS[op](current, expected)


def _filter_matches(vfilter, values):
    condition = vfilter.get("vCondition") or {}
    items = condition.get("items") or []
    combine = all if _match_type(condition) == "and" else any
    return bool(items) and combine(_condition_ok(item, values) for item in items)


class Engine:
    """Polls game memory and applies trigger effects.

    Mirrors TriggerHelper: only re-evaluate when a define's value changes, walk
    filters in priority order, first match wins, fall back to trigger_default
    when nothing matches.
    """

    def __init__(self, config, controller, verbose=False):
        self.config = config
        self.ctrl = controller
        self.verbose = verbose
        self.period = (config.get("period") or 1000) / 1000.0
        self.defines = config.get("vDefines") or []
        # Higher priority first, preserving order within a priority.
        self.filters = sorted(config.get("vFilters") or [],
                              key=lambda f: -(f.get("priority") or 0))
        self.default = config.get("trigger_default")
        self.values = {}
        self.applied = {}
        self.pending = None      # (due_time, triggers) from trigger_after
        self.game_version = ""

    def poll(self, reader, module_base):
        """Read all defines; returns the names whose value changed."""
        changed = []
        for define in self.defines:
            version = define.get("game_version")
            if version not in (None, "", "0") and version != self.game_version:
                continue
            name = define.get("name")
            value = read_chain(reader, module_base, define.get("offset") or [])
            if self.values.get(name) != value:
                self.values[name] = value
                changed.append(name)
                if self.verbose:
                    print(f"  {name} = {value}", flush=True)
        return changed

    def evaluate(self, changed):
        """Apply the first matching filter, else the default."""
        # A new reading cancels any scheduled trigger_after, as _cts.Cancel does.
        self.pending = None
        for vfilter in self.filters:
            items = (vfilter.get("vCondition") or {}).get("items") or []
            if not any(item.get("use_define") in changed for item in items):
                continue
            if not _filter_matches(vfilter, self.values):
                continue
            if self.verbose:
                print(f"  -> {vfilter.get('name')}", flush=True)
            self.apply(vfilter.get("trigger"))
            after = vfilter.get("trigger_after")
            if after:
                self.pending = (time.time() + (after.get("duration") or 0) / 1000.0,
                                after.get("trigger"))
            nested = vfilter.get("watch_change_define") or []
            if nested:
                self.evaluate(nested)
            return True
        if self.default:
            self.apply(self.default)
        return False

    def apply(self, triggers):
        if not triggers:
            return
        if triggers.get("use_default") and self.default:
            self.apply(self.default)
            return
        for key, side in (("left", SIDE_LEFT), ("right", SIDE_RIGHT)):
            spec = triggers.get(key)
            if not spec:
                continue
            params = list(spec.get("param") or [])[:5]
            mode = spec.get("mode", 0)
            state = (mode, tuple(params))
            if self.applied.get(side) == state:
                continue
            self.ctrl.send(common_effect_payload(side, mode, params), wait=0.0)
            self.applied[side] = state

    def flush_pending(self):
        if self.pending and time.time() >= self.pending[0]:
            _due, triggers = self.pending
            self.pending = None
            if self.verbose:
                print("  -> trigger_after", flush=True)
            self.apply(triggers)
