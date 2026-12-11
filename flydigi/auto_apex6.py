# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Opt-in Apex 6 playback. Keep each launcher pinned to one UUID and stream."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
import time

from . import ds5_session, games, xhaptics_desktop as desktop, xhaptics_games
from .auto_apex5 import Scanner
from .auto_mode import stop_on_signal


def log(message):
    print(f"[apex6] {message}", flush=True)


def matching_streams(matches, nodes):
    """Prefer a process ID. Wine/Pulse can also publish the Windows executable."""
    result = {}
    running = {game["key"]: game for game, confidence in matches.values() if confidence}
    for props in nodes:
        pid = str(props.get("application.process.id", ""))
        match = matches.get(int(pid)) if pid.isdecimal() else None
        if match and match[1]:
            key = match[0]["key"]
        else:
            names = desktop.stream_names(props)
            keys = [k for k, g in running.items() if desktop.executable(g["process"]) in names]
            if len(keys) != 1:
                continue
            key = keys[0]
        result.setdefault(key, []).append(str(props["object.serial"]))
    return result


def audible(serial):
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


def choose(serials, current, active):
    # Keep a playing game through a quiet scene. Prefer another audible client
    # only if the current one fell silent, or PipeWire recreated its node.
    if current in serials and (len(serials) == 1 or current in active):
        return current
    return next((s for s in serials if s in active), current if current in serials else None)


class Engine:
    def __init__(self):
        self.players = {}
        self.retry = {}
        self.running = set()
        self.missing_since = {}
        self.index = None
        self.scanner = None

    def stop(self, selector):
        self.missing_since.pop(selector, None)
        _, _, proc = self.players.pop(selector)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def close(self):
        for selector in list(self.players):
            self.stop(selector)

    def candidates(self, enabled):
        self.running.clear()
        if not any(enabled.values()):
            self.index = self.scanner = None
            return {}
        titles, _ = desktop.titles()
        keys = set().union(*enabled.values())
        index = games.process_index([dict(t, processGameName=t["process"]) for t in titles
                                     if t["key"] in keys and t["process"]])
        if not index:
            return {}
        if index != self.index:
            self.index = index
            self.scanner = Scanner(index)
        matches = self.scanner.refresh()
        self.running.update(g["key"] for g, confidence in matches.values() if confidence)
        audio_keys = {game for routes in enabled.values() for game, mode in routes.items() if mode == "audio"}
        audio_matches = {pid: (g, c) for pid, (g, c) in matches.items() if c and g["key"] in audio_keys}
        result = {}
        if audio_matches:
            try:
                streams = matching_streams(audio_matches, desktop.playback_nodes())
                result.update({(key, "audio"): serials for key, serials in streams.items()})
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                log(f"Audio stream discovery failed: {exc}")
        for game in titles:
            key = game["key"]
            if game.get("racingReady") and key in self.running:
                for preset in xhaptics_games.RACING_PRESETS:
                    result[key, preset] = [preset]
        return result

    def tick(self):
        modes = desktop.racing_modes()
        enabled = {s: {k: modes.get(s, {}).get(k, "audio") for k in keys}
                   for s, keys in desktop.automatic().items()}
        candidates = self.candidates(enabled)
        now = time.monotonic()
        for selector, (game, serial, proc) in list(self.players.items()):
            mode = enabled.get(selector, {}).get(game)
            available = candidates.get((game, mode), [])
            result = proc.poll()
            if result is not None:
                if result and serial in available:
                    self.retry[selector] = now + 5
                self.stop(selector)
            elif mode != (serial if serial in xhaptics_games.RACING_PRESETS else "audio"):
                self.stop(selector)
            elif serial not in available:
                # Let the launcher distinguish capture loss from game shutdown.
                # SIGTERM would report a clean stop even if the game stayed up.
                if (game not in self.running or
                        now - self.missing_since.setdefault(selector, now) >= desktop.GAME_EXIT_GRACE + 1):
                    self.stop(selector)
            else:
                self.missing_since.pop(selector, None)
        if not candidates:
            return
        probes = set()
        targets = {}
        owners = ds5_session.playback_sessions()
        udp_taken = (any(source in xhaptics_games.RACING_PRESETS for _, source, _ in self.players.values())
                     or any(owner.get("stream") == "UDP 5300" for owner in owners.values()))
        for selector, routes in enabled.items():
            if selector in self.missing_since:
                continue
            current = self.players.get(selector)
            if not current and (selector in owners or ds5_session.current(selector)
                                or now < self.retry.get(selector, 0)):
                continue
            if current:
                game = current[0]
                if len(candidates[game, routes[game]]) == 1:
                    continue
                routes = {game: routes[game]}
            targets[selector] = {}
            for key, mode in routes.items():
                available = candidates.get((key, mode))
                if not available:
                    continue
                targets[selector][key, mode] = available
                if mode == "audio":
                    probes.update(available)
        serials = sorted(probes)
        with ThreadPoolExecutor(max_workers=8) as pool:
            active = {s for s, sound in zip(serials, pool.map(audible, serials)) if sound}
        for selector, choices in targets.items():
            current = self.players.get(selector)
            for (key, mode), available in choices.items():
                if mode == "audio":
                    serial = choose(available, current[1] if current else None, active)
                else:
                    serial = None if udp_taken else mode
                if not serial:
                    continue
                if current and current[1] == serial:
                    break
                if current:
                    self.stop(selector)
                # The CLI resolves this full UUID again and gates each motor
                # pair on live capabilities before enabling output.
                argv = desktop.command(selector, key, serial, True, True, automatic=True)
                source = f"stream {serial}" if mode == "audio" else f"{mode} on UDP 5300"
                log(f"Starting {key} on {selector}, {source}")
                self.players[selector] = key, serial, subprocess.Popen(argv)
                if serial in xhaptics_games.RACING_PRESETS:
                    udp_taken = True
                break


def main():
    engine = Engine()
    with stop_on_signal() as stopped:
        try:
            while not stopped.is_set():
                try:
                    engine.tick()
                except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
                    engine.close()
                    log(str(exc))
                    stopped.wait(4)
                stopped.wait(1)
        finally:
            engine.close()


if __name__ == "__main__":
    main()
