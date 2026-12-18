# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Opt-in Apex 6 playback. Keep each launcher pinned to one UUID and stream."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import subprocess
import time
from typing import Callable, Iterable

from . import ds5_session, games, xhaptics_desktop as desktop, xhaptics_games
from .domain.devices import Driver
from .runtime.auto_playback import Owners, Poll, Process, Routes, Sessions, Sources
from .runtime.processes import Game, Matches, Scanner, executable_names
from .runtime.supervisor import report, stop_on_signal


def log(message: str) -> None:
    report("apex6", message)


def matching_streams(matches: Matches, nodes: Iterable[dict]) -> dict[str, list[str]]:
    """Prefer a process ID. Wine/Pulse can also publish the Windows executable."""
    result: dict[str, list[str]] = {}
    running = {game["key"]: executable_names((game["process"], *game.get("processGameNames", ())))
               for game, confidence in matches.values() if confidence}
    for props in nodes:
        pid = str(props.get("application.process.id", ""))
        match = matches.get(int(pid)) if pid.isdecimal() else None
        if match and match[1]:
            key = match[0]["key"]
        else:
            names = desktop.stream_names(props)
            keys = [k for k, processes in running.items() if not processes.isdisjoint(names)]
            if len(keys) != 1:
                continue
            key = keys[0]
        result.setdefault(key, []).append(str(props["object.serial"]))
    return result


def audible(serial: str) -> bool:
    """A running node can be silent. Probe only matching game playback, never a fallback input."""
    argv = ["pw-record", "--target", serial, "-P",
            "{ node.dont-fallback = true node.dont-reconnect = true stream.capture.sink = true }",
            "--latency", "256", "--rate", "48000", "--channels", "2", "--format", "s16", "--raw", "-"]
    try:
        result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=.35)
    except subprocess.TimeoutExpired as exc:
        data = exc.stdout or b""
    else:
        data = result.stdout
    return any(abs(v) > 8 for v in memoryview(data[:len(data) // 2 * 2]).cast("h"))


class Launcher:
    def owners(self, selectors: set[str]) -> Owners:
        players = ds5_session.playback_sessions()
        busy = {selector for selector in selectors if selector in players or ds5_session.current(selector)}
        return Owners(frozenset(busy), any(p.get("stream") == "UDP 5300" for p in players.values()))

    def audible(self, streams: set[str]) -> set[str]:
        serials = sorted(streams)
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                return {s for s, sound in zip(serials, pool.map(audible, serials)) if sound}
        except (OSError, subprocess.SubprocessError) as exc:
            log(f"Audio stream probe failed: {exc}")
            return set()

    def start(self, selector: str, game: str, mode: str, source: str) -> Process | None:
        # The CLI resolves this full UUID and claims its playback lease before
        # enabling any motor pair. Discovery alone cannot confer ownership.
        try:
            argv = desktop.command(selector, game, source, True, True, automatic=True)
            label = f"stream {source}" if mode == "audio" else f"{mode} on UDP 5300"
            log(f"Starting {game} on {selector}, {label}")
            return subprocess.Popen(argv)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            log(f"Could not start {game} on {selector}: {exc}")
            return None

    def stop(self, process: Process) -> None:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


class Engine:
    def __init__(self, stopping: Callable[[], bool] = lambda: False) -> None:
        self.sessions = Sessions(Launcher(), grace=desktop.GAME_EXIT_GRACE + 1, stopping=stopping)
        self.titles: list[Game] = []
        self.running: set[str] = set()
        self.index: dict[str, Game] | None = None
        self.scanner: Scanner | None = None

    def candidates(self, enabled: Routes) -> Sources:
        self.running.clear()
        if not any(enabled.values()):
            self.index = self.scanner = None
            self.titles = []
            return {}
        keys = {key for routes in enabled.values() for key in routes}

        def index_for(titles: list[Game]) -> dict[str, Game]:
            return games.process_index([dict(t, processGameName=t["process"]) for t in titles
                                        if t["key"] in keys and t["process"]])

        # Catalog data only identifies games. Recompute authorization from
        # this poll even when a transient catalog read fails.
        try:
            titles, _ = desktop.titles()
            index = index_for(titles)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log(f"keeping previous game list: {exc}")
            index = index_for(self.titles)
        else:
            self.titles = titles
        if not index:
            return {}
        if index != self.index or self.scanner is None:
            self.index = index
            self.scanner = Scanner(index)
        matches = self.scanner.refresh()
        self.running.update(g["key"] for g, confidence in matches.values() if confidence)
        audio_keys = {game for routes in enabled.values() for game, mode in routes.items() if mode == "audio"}
        audio_matches = {pid: (g, c) for pid, (g, c) in matches.items() if c and g["key"] in audio_keys}
        result: Sources = {}
        if audio_matches:
            try:
                streams = matching_streams(audio_matches, desktop.playback_nodes())
                result.update({(key, "audio"): serials for key, serials in streams.items()})
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                log(f"Audio stream discovery failed: {exc}")
        for game in self.titles:
            key = game["key"]
            if game.get("racingReady") and key in self.running:
                for preset in xhaptics_games.RACING_PRESETS:
                    result[key, preset] = [preset]
        return result

    def tick(self) -> None:
        # Enabling a listener publishes its mode before its grant. Read
        # grants first so a new one cannot inherit a pre-publication mode.
        grants = desktop.automatic()
        modes = desktop.racing_modes()
        enabled = {s: {k: modes.get(s, {}).get(k, "audio") for k in keys}
                   for s, keys in grants.items() if ds5_session.full_selector(s, driver=Driver.APEX6)}
        candidates = self.candidates(enabled)
        self.sessions.tick(Poll(time.monotonic(), enabled, frozenset(self.running), candidates))


def main() -> None:
    with stop_on_signal() as stopped:
        engine = Engine(stopped.is_set)
        try:
            while not stopped.is_set():
                try:
                    engine.tick()
                except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
                    engine.sessions.close()
                    log(str(exc))
                    stopped.wait(4)
                stopped.wait(1)
        finally:
            engine.sessions.close()


if __name__ == "__main__":
    main()
