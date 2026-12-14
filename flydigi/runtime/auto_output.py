# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Legacy Auto adapters. Hardware access is confined to verified claims."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Any, Callable, Iterator, Sequence

from .. import device, effects, games, identity, registry
from ..domain.devices import (
    LEGACY_FEEDBACK_CAPABILITY, Driver as Family, Operation, OperationCancelled, feedback_driver,
)
from ..drivers import access, bus
from ..host import commands
from .auto import Cleanup, Node, Session, Target
from .processes import Game
from .supervisor import report


TOOLS = str(Path(__file__).resolve().parents[2] / "tools")
_UNAVAILABLE = (device.DeviceNotFound, device.DeviceBusy, identity.WrongDevice, OSError)


def log(msg: str) -> None:
    report("apex5", msg)


def monitor_config(game: Game) -> str | None:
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


def driver_argv(game: Game, route: str) -> list[str] | None:
    """The helper to run beside a game, or None when there is nothing to run.

    These are the same drivers `tools/` already ships and that were each
    validated by hand; the daemon only starts and stops them.

    The session appends the verified full device selector at dispatch.
    """
    if route == "monitor":
        config = monitor_config(game)
        if config is None:
            return None
        return [sys.executable, os.path.join(TOOLS, commands.MONITOR),
                config, "--quiet"]
    if route == "telemetry":
        return [sys.executable, os.path.join(TOOLS, commands.FORZA),
                "--quiet"]
    if route == "bespoke":
        return [sys.executable, os.path.join(TOOLS, commands.DSX),
                "--quiet"]
    # DualSense mode is not here, and is not a route at all. It is a switch for
    # each controller (flydigi/dsmode.py, and the app's DualSense page): the
    # virtual pad has to exist *before* a game enumerates pads, so acting on
    # detection is already too late, and its attach needs an authentication that
    # a daemon must not be able to perform unattended.
    return None


class Driver:
    """The helper process running beside a game, if the route needs one.

    The drivers hold the pad for the whole session -- the memory one rewrites
    the trigger effects every 50ms -- so this is a lifetime to manage, not a
    command to fire. Stopping is polite first: the drivers put the triggers
    back on SIGINT, and killing outright would leave whatever was last written
    on the pad.
    """

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.name = ""
        self.started_at = 0.0
        # How long the last driver to exit had been running. What separates a
        # config that cannot work -- which fails in the same second every time
        # -- from a session that was fine until something disturbed it.
        self.last_run_seconds = 0.0

    def start(self, game: Game, argv: Sequence[str]) -> bool:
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

    def stop(self) -> None:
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

    def died(self) -> bool:
        """True once, when the driver has exited on its own."""
        if self.proc is not None and self.proc.poll() is not None:
            code = self.proc.returncode
            self.last_run_seconds = time.monotonic() - self.started_at
            log(f"{self.name}: driver exited on its own (status {code}) "
                f"after {self.last_run_seconds:.0f}s")
            self.proc = None
            return True
        return False


def node_key(path: str) -> Node:
    """A recreated hidraw node can reuse the old name and device number."""
    if bus.is_mock(path):
        return Node(path)
    st = os.stat(path)
    return Node(path, (st.st_dev, st.st_ino, st.st_ctime_ns))


def attached_nodes() -> tuple[Node, ...]:
    found = []
    for path in registry.nodes():
        try:
            found.append(node_key(path))
        except OSError:
            continue
    return tuple(found)


@contextmanager
def _trigger_pad(entry: dict) -> Iterator[tuple[Any, Target, Callable[[], None]]]:
    """Bind the first complete identity under claim and recheck each side."""
    with registry.open_device(entry["path"], registry.KIND_PAD) as ctrl, ctrl.claim():
        found = registry.verify_legacy(ctrl, capability=LEGACY_FEEDBACK_CAPABILITY,
                                       expected_uid=entry.get("uid"))
        mac = entry.get("mac")
        if mac and mac.lower() != (found["info"].get("mac") or "").lower():
            raise identity.WrongDevice("controller MAC changed after discovery")
        target = access.verified_legacy_target(ctrl, found, Operation.LIVE)

        def guard() -> None:
            access.verify_handle(ctrl, expected_uid=target.uid, driver=Family.LEGACY, operation=Operation.LIVE)

        yield ctrl, Target(entry["path"], target.selector), guard


def binding_succeeded(results: Sequence[tuple[str, bool | None]]) -> bool:
    """Only mark a pad bound when every requested side acknowledged."""
    attempted = [ok for _side, ok in results if ok is not None]
    return bool(attempted) and all(ok is True for ok in attempted)


class TriggerOutput:
    def __init__(self, stopping: Callable[[], bool]) -> None:
        self.stopping = stopping
        self.last_error = ""

    def command(self, game: Game, route: str) -> Sequence[str] | None:
        return driver_argv(game, route)

    def resolve(self, selector: str | None) -> Target | None:
        try:
            ctrl, found = registry.open_verified_capable_pad(selector, LEGACY_FEEDBACK_CAPABILITY)
        except _UNAVAILABLE as exc:
            if str(exc) != self.last_error:
                self.last_error = str(exc)
                log(f"waiting for controller: {exc}")
            return None
        self.last_error = ""
        with ctrl:
            target = access.verified_legacy_target(ctrl, found, Operation.LIVE)
            return Target(ctrl.path, target.selector)

    def bind(self, session: Session, entry: dict) -> str | None:
        label = f"{registry.label(entry)} ({entry['path']})"
        try:
            with _trigger_pad(entry) as (ctrl, target, verify):
                def before_side() -> None:
                    verify()
                    if self.stopping():
                        raise OperationCancelled("Auto is stopping")
                    # An interrupted first side may have reached the pad.
                    session.attempted.add(target)

                results = effects.apply_game(ctrl, session.selected.game, guard=before_side)
        except (*_UNAVAILABLE, OperationCancelled, ValueError) as exc:
            log(f"could not apply to {label}: {exc}")
            return None
        complete = binding_succeeded(results)
        outcome = "applied" if complete else "bind incomplete"
        log(f"{outcome} for {session.selected.title} on {label}: " + ", ".join(
            f"{s}={'ok' if ok else 'no-ack' if ok is False else 'skip'}" for s, ok in results))
        return target.selector if complete else None

    def refresh(self, session: Session, nodes: tuple[Node, ...], reassert: bool) -> None:
        """Retry failed binds and new nodes without querying unchanged ones."""
        current: dict[Node, str | None] = {}
        for node in nodes:
            if self.stopping():
                break
            if not reassert and node in session.bound:
                current[node] = session.bound[node]
                continue
            entry = registry.probe(node.path, registry.KIND_PAD, skip_busy=True)
            if entry.get("error"):
                continue
            # A shallow probe has no UUID. Bind and verify only candidate
            # legacy nodes, leaving all native nodes at command 1.
            if not entry["supported"] or feedback_driver(entry["code"]) is not Family.LEGACY:
                current[node] = None
                continue
            selector = self.bind(session, entry)
            if selector:
                current[node] = selector
        session.bound.clear()
        session.bound.update(current)

    def clear(self, attempted: set[Target]) -> Cleanup:
        """Keep the all-capable-pad policy, including after a single-pad route."""
        cleared, acknowledged = [], set()
        unresolved = {target.selector for target in attempted}
        for entry in registry.drivable_pads(capability=LEGACY_FEEDBACK_CAPABILITY):
            label = f"{registry.label(entry)} ({entry['path']})"
            try:
                with _trigger_pad(entry) as (ctrl, target, verify):
                    unresolved.add(target.selector)
                    result = effects.reset_triggers(ctrl, guard=verify)
                if result.confirmed:
                    acknowledged.add(target.selector)
                    unresolved.discard(target.selector)
                    cleared.append(f"{label} [left and right acknowledged]")
                else:
                    log(f"trigger reset incomplete on {label}: {result.summary()}")
            except _UNAVAILABLE as exc:
                log(f"reset skipped for {label}: {exc}")
        if cleared:
            log("triggers reset on " + ", ".join(cleared))
        missing = {target.selector for target in attempted} - acknowledged
        if missing:
            log("trigger cleanup unconfirmed for " + ", ".join(sorted(missing)))
        return Cleanup(frozenset(acknowledged), frozenset(unresolved))
