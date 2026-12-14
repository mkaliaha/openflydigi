# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex 5 adaptive-trigger engine: detect a running game, apply its trigger config, reset on exit.

Mirrors Flydigi's own AdapterTriggerRunner.CheckGameRunning (1 s poll on process
names). Covers launchers the Steam wrapper cannot -- Heroic, umu, standalone.

Detection indexes primary process names and aliases. The Steam wrapper
can apply vibration presets immediately, even for a renamed executable.
"""
import argparse
import os
import subprocess
import signal
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Optional

from . import device, effects, games, identity, monitor, prefs, registry
from .auto_engines import apex5_options
from .auto_mode import stop_on_signal
from .device import DeviceNotFound
from .domain.devices import Operation
from .drivers import access, bus


def log(msg):
    print(f"[apex5] {msg}", flush=True)


def candidate_names(pid):
    """Names a process might be known by, lowercased and extension-stripped.

    Proton games appear as a Windows path inside cmdline, so the basename of
    every argument is checked, not just comm.
    """
    out = set()
    try:
        with open(f"/proc/{pid}/comm") as fh:
            out.add(fh.read().strip().lower())
    except OSError:
        return out
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            parts = fh.read().split(b"\0")
    except OSError:
        parts = []
    for raw in parts:
        if not raw:
            continue
        token = raw.decode("utf-8", "replace").replace("\\", "/")
        base = os.path.basename(token).strip().lower()
        if base:
            out.add(base)
            if base.endswith(".exe"):
                out.add(base[:-4])
    return out


class Scanner:
    """Which known games are running, examining each process only once.

    The first version re-read /proc/<pid>/comm and /proc/<pid>/cmdline for
    every process every second. Measured on an idle desktop of ~590 processes
    that cost 15.4s of CPU over 10 minutes -- about 2.5% of a core, spent
    almost entirely re-reading processes already ruled out. It hardly mattered
    when the daemon was something you started for a session; it matters once it
    starts at login and never stops.

    So processes are examined when they first appear and remembered after that.
    Steady state is one readdir of /proc per second.

    Recycled pids are not a hazard here: a pid is only skipped while it is
    continuously present, so missing one would need the kernel to wrap all of
    pid_max inside a single poll interval.
    """

    def __init__(self, index):
        self.index = index
        self.seen = set()
        self.matches = {}

    def _match(self, entry):
        """Return the strongest game match among this process's name and arguments."""
        best = None
        for name in candidate_names(entry):
            game = self.index.get(name)
            if game is None:
                continue
            confidence = self._confidence(entry, name)
            if confidence == 2:
                return game, confidence
            if best is None or confidence > best[1]:
                best = game, confidence
        return best

    @staticmethod
    def _confidence(entry, matched):
        """2 = it is the game, 1 = it calls itself that, 0 = it just mentions it."""
        if monitor.has_executable_mapped(entry, matched):
            return 2
        try:
            with open(f"/proc/{entry}/comm") as fh:
                comm = fh.read().strip().lower()
        except OSError:
            return 0
        # Linux can truncate comm to 15 bytes, including part of the .exe suffix.
        stem = matched[:-4] if matched.endswith(".exe") else matched
        if comm.removesuffix(".exe") == stem or os.fsencode(comm) == os.fsencode(stem + ".exe")[:15]:
            return 1
        return 0

    def refresh(self):
        """Return {pid: (game, confidence)} for every known game running."""
        current = {e for e in os.listdir("/proc") if e.isdigit()}
        for entry in current - self.seen:
            found = self._match(entry)
            if found is not None:
                self.matches[int(entry)] = found
        # A process can be in /proc before Wine has mapped the PE, so a match
        # filed as weak is asked again. Only matched pids are re-examined --
        # a handful, against the hundreds the first sweep looks at.
        for pid, (game, confidence) in list(self.matches.items()):
            if confidence < 2:
                found = self._match(str(pid))
                if found is not None:
                    self.matches[pid] = found
        for entry in self.seen - current:
            self.matches.pop(int(entry), None)
        self.seen = current
        return self.matches

    def candidate(self):
        """Select a running game. The monitor needs a PID with the executable mapped."""
        if not self.matches:
            return None, None
        pid, (game, confidence) = max(self.matches.items(),
                                      key=lambda kv: (kv[1][1], kv[0]))
        if confidence == 0:
            return None, None
        return game, (pid if confidence >= 2 else None)

    def is_running(self, game):
        """A reloaded catalog supplies new objects for the same game IDs."""
        game_id = game.get("id")
        return any(confidence > 0 and
                   (found is game or (game_id is not None and found.get("id") == game_id))
                   for found, confidence in self.matches.values())

    def reset(self):
        """Re-examine every process on the next refresh.

        Needed after a preferences change: turning auto on for a game that is
        already running has to take effect now, and that process was examined
        and filed away long ago.
        """
        self.seen.clear()
        self.matches.clear()


# Routes whose driver looks the game up itself, so starting it before the game
# has really launched makes it exit rather than wait.
NEEDS_GAME_PROCESS = ("monitor",)

# How often a driver may be restarted for one game before the daemon stops
# trying, and how long it has to survive for that count to be forgiven.
#
# **Neither extreme is right, which is why there is a budget at all.** Never
# restarting -- what the log line here used to claim, while the loop restarted
# anyway -- leaves the route dead for the rest of the session the first time
# anything disturbs it, and the thing that disturbs it most is the pad going to
# sleep, which is ordinary and recovers by itself. Restarting forever respawns
# a driver whose config a game patch broke once every poll for as long as the
# game runs.
#
# `SETTLED` is what tells those apart without knowing why the driver exited: a
# driver that ran for a minute and then stopped was working, so its failure is
# a fresh one and the budget resets. A config that cannot work fails in the
# same second every time and spends the budget in three polls.
DRIVER_RESTARTS = 3
DRIVER_SETTLED_SECONDS = 60.0


def spend_restart(deaths, key, game, ran_for):
    """Account for one driver death. Returns (attempts spent, start it again?).

    `deaths` maps a game key to `(attempts, game)` and is updated in place. The
    game is kept so the caller can drop the entry once that game stops running,
    which is what gives a later launch a fresh budget.

    A separate function because it is the only judgement in the loop, and a
    policy nobody can run is a policy nobody can check.
    """
    spent, _ = deaths.get(key, (0, game))
    if ran_for >= DRIVER_SETTLED_SECONDS:
        spent = 0
    spent += 1
    deaths[key] = (spent, game)
    return spent, spent <= DRIVER_RESTARTS


def refused(deaths, key):
    """Whether this game's driver has spent its restart budget."""
    return deaths.get(key, (0, None))[0] > DRIVER_RESTARTS

TOOLS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools")


def monitor_config(game):
    """The XGameMonitor config for a game, by process name.

    `tools/fetch-configs --monitor-configs` keeps each archive member's
    basename. Match the process stem followed by a dot, ignoring case.
    """
    name = (game.get("processGameName") or "").strip().lower()
    if not name:
        return None
    if name.endswith(".exe"):
        name = name[:-4]
    directory = games.data_path("configs/monitor")
    try:
        entries = os.listdir(directory)
    except OSError:
        return None
    for entry in entries:
        if entry.lower().startswith(name + "."):
            return os.path.join(directory, entry)
    return None


def driver_argv(game, route, pad=None):
    """The helper to run beside a game, or None when there is nothing to run.

    These are the same drivers `tools/` already ships and that were each
    validated by hand; the daemon only starts and stops them.

    Pass an explicit or saved selector straight through as `--device`.
    Without one, the helper opens the first pad with adaptive triggers.
    """
    where = ["--device", pad] if pad else []
    if route == "monitor":
        config = monitor_config(game)
        if config is None:
            return None
        return [sys.executable, os.path.join(TOOLS, "flydigi-monitor"),
                config, "--quiet"] + where
    if route == "telemetry":
        return [sys.executable, os.path.join(TOOLS, "flydigi-forza"),
                "--quiet"] + where
    if route == "bespoke":
        return [sys.executable, os.path.join(TOOLS, "flydigi-dsx"),
                "--quiet"] + where
    # DualSense mode is not here, and is not a route at all. It is a switch for
    # each controller (flydigi/dsmode.py, and the app's DualSense page): the
    # virtual pad has to exist *before* a game enumerates pads, so acting on
    # detection is already too late, and its attach needs an authentication that
    # a daemon must not be able to perform unattended.
    return None


def _binding_succeeded(results):
    """Whether every side that was attempted acknowledged its bind."""
    attempted = [ok for _side, ok in results if ok is not None]
    return bool(attempted) and all(ok is True for ok in attempted)


@contextmanager
def _trigger_pad(entry):
    """Keep verification and both trigger commands under one device claim."""
    with registry.open_device(entry["path"], registry.KIND_PAD) as ctrl, ctrl.claim():
        found = registry.verify_legacy(ctrl, capability="adaptive_triggers",
                                       expected_uid=entry.get("uid"))
        # Shallow discovery often has only a MAC. Some receivers report
        # none, so the claimed handle always supplies the binding identity.
        mac = entry.get("mac")
        if mac and mac.lower() != (found["info"].get("mac") or "").lower():
            raise identity.WrongDevice("controller MAC changed after discovery")
        target = access.verified_legacy_target(ctrl, found, Operation.LIVE)
        yield ctrl, target.selector


def _apply_bindings(game, pads, attempted=None):
    """Return whether any bind succeeded and the verified identity per bound path."""
    name = game.get("enGameName")
    acknowledged = False
    bound = {}
    for entry in pads:
        # The node too: with two pads and no nicknames set, "Apex 5" twice
        # is a log nobody can act on.
        label = f"{registry.label(entry)} ({entry['path']})"
        try:
            with _trigger_pad(entry) as (ctrl, key):
                # Even the first call can lose its reply after a change.
                if attempted is not None:
                    attempted.add((entry["path"], key))
                results = effects.apply_game(ctrl, game)
        except (DeviceNotFound, device.DeviceBusy, identity.WrongDevice, OSError) as exc:
            log(f"could not apply to {label}: {exc}")
            continue
        complete = _binding_succeeded(results)
        acknowledged = acknowledged or complete
        if complete:
            bound[entry["path"]] = key
        outcome = "applied" if complete else "bind incomplete"
        log(f"{outcome} for {name} on {label}: " + ", ".join(
            f"{s}={'ok' if ok else 'no-ack' if ok is False else 'skip'}"
            for s, ok in results))
    return acknowledged, bound


def apply_for(game, tier=None):
    """Write a game's rumble-to-trigger bind into **every** pad that takes one.

    Tier 1 is the one route that scales for free. The bind is command 82 and
    nothing else: a pad-side setting, driven by the pad's own rumble, with no
    host process in the loop once it is written. So two pads in a local co-op
    game both get adaptive triggers, and neither has to be chosen. Every other
    route holds one pad -- a driver rewriting effects at 20 Hz, a relay
    presenting one DualSense -- and acts on the primary one instead.

    True when at least one pad acknowledged every side attempted for it. A
    skipped side is not a failure, but a game with no configured sides did not
    apply anything. A desk with two pads where one is asleep is the ordinary
    case, not a failure, so a pad that is not there is simply not written to;
    `registry.drivable_pads` only lists what answered.

    One pad refusing does not stop the others: they are separate devices, and
    the failure worth avoiding is the second pad going unbound because the
    first one had gone to sleep between the enumeration and the write.
    """
    tier = tier or games.tier(game)
    if tier != "vibration":
        return False
    # Named, not implied: this writes command 82, which binds the pad's own
    # rumble to its force triggers. A pad without them acknowledges it and does
    # nothing, so the filter is the only thing that would ever say so.
    pads = registry.drivable_pads(capability="adaptive_triggers")
    if not pads:
        log("could not apply: no controller this project drives is attached")
        return False
    applied, _bound = _apply_bindings(game, pads)
    return applied


def _node_key(path):
    """A recreated hidraw node can reuse the old name and device number."""
    if bus.is_mock(path):
        return (path,)
    st = os.stat(path)
    return path, st.st_dev, st.st_ino, st.st_ctime_ns


def refresh_bindings(game, known, reassert=False, *, attempted=None):
    """Reconcile one game's bindings without querying unchanged nodes.

    Remember the UID after a successful bind, or None for a known
    incompatible device. Failed probes and incomplete binds are retried.
    A new node always gets a fresh capability check, even for the same pad.
    """
    current = {}
    for path in registry.nodes():
        try:
            node = _node_key(path)
        except OSError:
            continue
        if not reassert and node in known:
            current[node] = known[node]
            continue
        entry = registry.probe(path, registry.KIND_PAD, skip_busy=True)
        if entry.get("error"):
            continue
        if not entry["supported"] or not identity.can(entry["code"], "adaptive_triggers"):
            current[node] = None
            continue
        _, bound = _apply_bindings(game, [entry], attempted)
        if path in bound:
            current[node] = bound[path]
    known.clear()
    known.update(current)
    return any(known.values())


class Driver:
    """The helper process running beside a game, if the route needs one.

    The drivers hold the pad for the whole session -- the memory one rewrites
    the trigger effects every 50ms -- so this is a lifetime to manage, not a
    command to fire. Stopping is polite first: the drivers put the triggers
    back on SIGINT, and killing outright would leave whatever was last written
    on the pad.
    """

    def __init__(self):
        self.proc = None
        self.name = ""
        self.started_at = 0.0
        # How long the last driver to exit had been running. What separates a
        # config that cannot work -- which fails in the same second every time
        # -- from a session that was fine until something disturbed it.
        self.last_run_seconds = 0.0

    def start(self, game, argv):
        self.stop()
        self.name = game.get("enGameName") or "?"
        try:
            self.proc = subprocess.Popen(argv)
        except OSError as exc:
            log(f"{self.name}: could not start {os.path.basename(argv[1])}: {exc}")
            self.proc = None
            return False
        self.started_at = time.monotonic()
        log(f"{self.name}: started {os.path.basename(argv[1])} (pid {self.proc.pid})")
        return True

    def stop(self):
        if self.proc is None:
            return
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                log(f"{self.name}: driver did not stop, killing it")
                self.proc.kill()
                self.proc.wait(timeout=5)
            log(f"{self.name}: driver stopped")
        self.proc = None

    def died(self):
        """True once, when the driver has exited on its own."""
        if self.proc is not None and self.proc.poll() is not None:
            code = self.proc.returncode
            self.last_run_seconds = time.monotonic() - self.started_at
            log(f"{self.name}: driver exited on its own (status {code}) "
                f"after {self.last_run_seconds:.0f}s")
            self.proc = None
            return True
        return False

    @property
    def running(self):
        return self.proc is not None and self.proc.poll() is None


def pad_present():
    """Whether any pad is on the bus at all.

    A sleeping Apex 5 leaves USB entirely, so this is also how "the pad went
    to sleep mid-game" looks. Costs two small reads per hidraw node and opens
    nothing. Reconnect binding uses `refresh_bindings`, which needs the stable
    identity of each compatible pad instead.
    """
    # `find_nodes` is a generator: truth-testing it would be true even for an
    # empty bus, which reads as "the pad is always here" and would have quietly
    # disabled the whole reconnect path.
    return next(iter(bus.find_nodes(device.FAMILY_PAD)), None) is not None


def clear_triggers():
    """Put the triggers back, on every pad that was written to.

    The counterpart of `apply_for` and it has to match it: a bind was written
    to each attached pad, so clearing one would leave the others playing a
    trigger effect for a game that has exited.
    """
    cleared = []
    # Same filter as applying: clearing a trigger effect is only meaningful on
    # a pad that has trigger effects to clear.
    for entry in registry.drivable_pads(capability="adaptive_triggers"):
        try:
            with _trigger_pad(entry) as (ctrl, _key):
                result = effects.reset_triggers(ctrl)
            label = f"{registry.label(entry)} ({entry['path']})"
            if result.confirmed:
                cleared.append(f"{label} [left and right acknowledged]")
            else:
                log(f"trigger reset incomplete on {label}: {result.summary()}")
        except (DeviceNotFound, device.DeviceBusy, identity.WrongDevice, OSError) as exc:
            log(f"reset skipped for {registry.label(entry)}: {exc}")
    if cleared:
        log("triggers reset on " + ", ".join(cleared))


def _catalog_stamp(path):
    """Detect atomic replacements and in-place edits without parsing every poll."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns


@dataclass
class ActiveRoute:
    """What actually owns the output, independent of the next preference read."""

    game: dict
    route: str
    attempted: set[tuple[str, str]] = field(default_factory=set)
    bound: dict[tuple, Optional[str]] = field(default_factory=dict)
    last_assert: float = 0.0

    def refresh(self, interval: float = 0.0) -> None:
        now = time.monotonic()
        reassert = bool(interval and now - self.last_assert >= interval)
        refresh_bindings(self.game, self.bound, reassert, attempted=self.attempted)
        if not interval or reassert:
            self.last_assert = now

    def stop(self, driver: Driver) -> None:
        driver.stop()
        # A partial bind or missing reply leaves an obligation even when
        # there are no confirmed bindings. Keep the all-capable-pad policy.
        if self.route != "vibration" or self.attempted:
            clear_triggers()


def watch(args, stopped):
    shared_catalog = games.DATA_DIR / "gamelist.json"
    catalog_path = games.data_path("gamelist.json")
    catalog_stamp = _catalog_stamp(catalog_path)
    try:
        index = games.process_index()
    except FileNotFoundError as exc:
        sys.exit(exc.strerror)
    log(f"watching for {len(index)} process names")

    settings = prefs.Prefs()
    if settings.error:
        log(f"Auto suspended: {settings.error}")

    def primary():
        """Which pad the single-pad routes drive, re-read as the file changes.

        The daemon reloads the saved choice with the per-game rules.
        The desktop's active editor and xHaptics Auto have separate targets.
        """
        return args.device or settings.primary_pad()

    scanner = Scanner(index)
    active = None
    driver = Driver()
    waiting_nodes = {}
    ignored = set()
    unsupported = set()
    waiting = set()
    # key -> (restarts spent, the game) for drivers that exited on their own.
    # The game is kept so the entry can be dropped once it stops running, which
    # is what gives a relaunch a fresh budget instead of a verdict inherited
    # from the last session.
    deaths = {}

    try:
        while not stopped.is_set():
            # A checkout can start with bundled data before the first download.
            # Once the shared file appears, keep its last usable index across
            # a failed replacement or a temporary disappearance.
            stamp = _catalog_stamp(shared_catalog)
            if stamp is not None:
                catalog_path = shared_catalog
            elif catalog_path != shared_catalog:
                stamp = _catalog_stamp(catalog_path)
            if stamp != catalog_stamp:
                catalog_stamp = stamp
                try:
                    index = games.process_index(games.load(catalog_path))
                except (OSError, ValueError) as exc:
                    log(f"keeping previous game list: {exc}")
                else:
                    scanner = Scanner(index)
                    ignored.clear()
                    unsupported.clear()
                    waiting.clear()
                    log(f"game list reloaded: watching for {len(index)} process names")

            # The app edits this file while we run, so a toggle takes effect on the
            # next poll rather than on the next login.
            if settings.changed():
                settings = prefs.Prefs()
                ignored.clear()
                unsupported.clear()
                waiting.clear()
                deaths.clear()
                scanner.reset()
                log(f"Auto suspended: {settings.error}" if settings.error else "preferences reloaded")

            scanner.refresh()

            # A game that has stopped running gets its restart budget back. Without
            # this a driver that spent the budget once would stay refused until the
            # daemon or the preferences file was touched, across every later launch
            # of that game.
            for gone in [k for k, (_, g) in deaths.items() if not scanner.is_running(g)]:
                del deaths[gone]

            if active is not None:
                title = active.game
                if not scanner.is_running(title):
                    reason = "exited"
                elif not settings.auto(title):
                    reason = "disabled in Auto"
                elif settings.route(title) != active.route:
                    reason = "changed route"
                else:
                    reason = None
                if reason:
                    log(f"{title.get('enGameName')} {reason}")
                    active.stop(driver)
                    active = None
                    if stopped.is_set():
                        break

            if active is None:
                game, game_pid = scanner.candidate()
                # Keyed by game rather than pid: the pid is now deliberately absent
                # until the game itself is up, and a set holding None would silence
                # the next game as well.
                key = prefs.key(game) if game is not None else None
                if game is None:
                    pass
                elif not settings.auto(game):
                    # Logged once, or a declined title would say so every second
                    # for as long as it runs.
                    if key not in ignored:
                        ignored.add(key)
                        log(f"{game.get('enGameName')}: auto mode off, leaving it alone")
                elif refused(deaths, key):
                    # Given up on above, and said so there. Silent here, or it
                    # would repeat that line every poll until the game exits.
                    pass
                else:
                    route = settings.route(game)
                    argv = driver_argv(game, route, primary())
                    if route == "vibration":
                        # Own cleanup before dispatch, including partial binds.
                        active = ActiveRoute(game, route, bound=waiting_nodes)
                        active.refresh()
                        if active.attempted:
                            waiting_nodes = {}
                        else:
                            # No capable pad yet. Leave game selection open
                            # while retaining the known incompatible nodes.
                            active = None
                    elif argv is not None:
                        if route in NEEDS_GAME_PROCESS and game_pid is None:
                            # The process name matches. Wait for Wine to map the
                            # executable so the monitor can locate its game data.
                            if key not in waiting:
                                waiting.add(key)
                                log(f"{game.get('enGameName')}: launching — waiting "
                                    f"for the game itself before starting the driver")
                        elif driver.start(game, argv):
                            active = ActiveRoute(game, route)
                            waiting.discard(key)
                    elif key not in unsupported:
                        unsupported.add(key)
                        # Says which part is missing. The drivers themselves are
                        # written and validated; what a route without an argv
                        # lacks is a way to start it *after* the game is up.
                        log(f"{game.get('enGameName')}: nothing to start for the "
                            f"'{route}' route — start it before the game "
                            f"(see tools/flydigi-run)")
            else:
                if driver.died():
                    # The driver is gone but the game is not. Restart it, but not
                    # without end: a config whose offsets a game patch broke fails
                    # the same way every poll, and respawning it for the length of
                    # a session helps nobody. See DRIVER_RESTARTS.
                    # A driver that ran a while before stopping was working, and
                    # the commonest reason for that -- the pad sleeping mid-game --
                    # comes back on its own, so `spend_restart` forgives the count.
                    spent, again = spend_restart(
                        deaths, prefs.key(active.game), active.game, driver.last_run_seconds)
                    name = active.game.get("enGameName")
                    if again:
                        log(f"{name}: restarting its driver "
                            f"({spent} of {DRIVER_RESTARTS})")
                    else:
                        log(f"{name}: driver has died {spent} times without "
                            f"settling — not starting it again this session. Run "
                            f"it by hand to see why")
                    active.stop(driver)
                    active = None
                elif active.route == "vibration":
                    active.refresh(args.reassert)

            stopped.wait(args.interval)
    finally:
        if active is not None:
            active.stop(driver)
        else:
            driver.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    apex5_options(parser)
    args = parser.parse_args()
    with stop_on_signal() as stopped:
        watch(args, stopped)


if __name__ == "__main__":
    main()
