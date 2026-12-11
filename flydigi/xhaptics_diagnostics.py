# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Per-controller Fusion diagnostics, shared by manual playback and Auto."""
from collections import deque
from contextlib import contextmanager
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import select
import subprocess
import sys
import threading
import time

from . import ds5_session, games, xhaptics_desktop
from .auto_apex5 import Scanner


def game_exited(process):
    """Proton can close audio before the executable exits. Ignore launcher wrappers."""
    scanner = Scanner(games.process_index([dict(processGameName=process)]))
    deadline = time.monotonic() + xhaptics_desktop.GAME_EXIT_GRACE
    while True:
        if not any(confidence for _, confidence in scanner.refresh().values()):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(.25, remaining))


def directory():
    root = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    return Path(root) / "openflydigi/xhaptics"


def latest(selector):
    if not ds5_session.full_selector(selector):
        return {}
    path = directory() / (selector[4:].lower() + ".json")
    try:
        with path.open("rb") as stream:
            data = json.load(stream)
            modified = os.fstat(stream.fileno()).st_mtime
        if not isinstance(data, dict) or data.get("controller") != selector.lower():
            return {}
        if "startedAt" not in data:
            data["updatedAt"] = modified  # Older helpers publish only an elapsed time.
        if data.get("status") == "Running" and time.time() - modified > 5:
            data["status"] = "Interrupted"
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        return {"error": str(exc)}


class Recorder:
    def __init__(self, selector, mode, game, stream, *, label=None, preset=None):
        self.started = time.monotonic()
        self.path = directory() / (selector[4:].lower() + ".json")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.handler = RotatingFileHandler(self.path.with_suffix(".log"), maxBytes=1024**2,
                                           backupCount=3, encoding="utf-8")
        self.handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S"))
        self.lines = deque(maxlen=100)
        self.session = None
        self.result = 0
        self.process = None
        self.capture_ended = False
        self.last_sample = 0
        self.done = threading.Event()
        self.thread = None
        label = label or game
        self.data = dict(mode=mode, controller=selector.lower(), game=label, gameKey=game,
                         stream=stream, status="Running", startedAt=time.time())
        if preset:
            self.data["preset"] = preset
        self.event(f"{mode} start · {label} · stream {stream} · {selector}")
        self.publish()

    def event(self, line):
        record = logging.LogRecord("xhaptics", logging.INFO, "", 0, line[:2048], (), None)
        self.lines.append(self.handler.format(record))
        self.handler.handle(record)

    def publish(self):
        s = self.session
        if s is not None and "preset" in self.data:
            phase = "Driving" if s.driving else "Waiting for Data Out"
            if self.data["status"] == "Running" and phase != self.data.get("phase"):
                self.event(phase)
            self.data.update(packets=s.sent, dropped=s.dropped, phase=phase)
        elif s is not None:
            self.data.update(packets=s.sent, idle=s.idle, dropped=s.dropped, underruns=s.underruns,
                             resyncs=s.resyncs, grips=s.stream_grips, triggers=s.stream_triggers)
        now = time.monotonic()
        if self.last_sample and now - self.last_sample > 2.5:
            self.data.update(input=0, gripPeak=0, triggerPeak=0)
        self.data.update(elapsed=int(now - self.started), log="\n".join(self.lines))
        try:
            games.write_download(self.path, json.dumps(self.data).encode())
        except OSError as exc:
            if "error" not in self.data:
                self.data["error"] = str(exc)
                print(f"xHaptics diagnostics: {exc}", file=sys.stderr)

    def receive(self, raw):
        line = raw.decode(errors="replace").rstrip()
        if line.startswith("XH_STATS "):
            try:
                sample = json.loads(line[9:])
                levels = {key: float(sample[key]) for key in ("input", "gripPeak", "triggerPeak")}
                if not all(math.isfinite(v) for v in levels.values()) or type(sample["voice"]) is not bool:
                    raise ValueError
            except (ValueError, KeyError, TypeError, OverflowError):
                self.event("Invalid renderer level report")
                return
            if self.data.get("voice") != sample["voice"]:
                self.event("Speech filter " + ("on" if sample["voice"] else "off"))
            self.last_sample = time.monotonic()
            self.data.update(levels, voice=sample["voice"])
        elif line:
            if line.startswith(("xhaptics-render: pw-record:", "xhaptics-render: playback stream ended")):
                self.capture_ended = True
            self.event(line)
            print(line, file=sys.stderr)

    def monitor(self, pipe):
        # Drain renderer stderr and publish independently of HID packet deadlines.
        pending = b""
        deadline = time.monotonic() + 1
        while True:
            if time.monotonic() >= deadline:
                self.publish()
                deadline = time.monotonic() + 1
            if not select.select([pipe], [], [], max(0, deadline - time.monotonic()))[0]:
                if self.done.is_set():
                    break
                continue
            chunk = os.read(pipe.fileno(), 8192)
            if not chunk:
                break
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                self.receive(line)
            pending = pending[-4096:]
        if pending:
            self.receive(pending)

    def start(self, session, pipe):
        self.session = session
        self.event(f"Outputs · grips={session.stream_grips} triggers={session.stream_triggers}")
        self.thread = threading.Thread(target=self.monitor, args=(pipe,), daemon=True)
        self.thread.start()

    def finish(self, summary):
        self.done.set()
        if self.thread and self.thread.ident is not None:
            self.thread.join()
        self.event(summary)

    def renderer_result(self, result):
        """A lost capture is a normal exit only if both stream and game went away."""
        if not (result == 1 and self.capture_ended and self.process and self.last_sample):
            return result
        try:
            nodes = xhaptics_desktop.playback_nodes(running_only=False)
            if any(str(n["object.serial"]) == self.data["stream"] for n in nodes):
                return result
            if game_exited(self.process):
                self.event("Game exited after audio stream closed")
                return 0
            self.event("Audio stream disappeared while the game was still running")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.event(f"Could not verify game exit: {exc}")
        return result


@contextmanager
def record(selector, mode, game, stream, *, preset=None):
    if not mode or not ds5_session.full_selector(selector):
        yield None
        return
    title = None
    try:
        titles, _ = xhaptics_desktop.titles()
        title = next((t for t in titles if t["key"] == game), None)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    try:
        log = Recorder(selector, mode, game, stream, label=title["label"] if title else None, preset=preset)
        if mode == "Auto" and title:
            log.process = title.get("process")
    except OSError as exc:
        print(f"xHaptics diagnostics unavailable: {exc}", file=sys.stderr)
        yield None
        return
    try:
        yield log
    except BaseException as exc:
        if not isinstance(exc, KeyboardInterrupt) and not (isinstance(exc, SystemExit) and not exc.code):
            log.result = 1
            log.event(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        log.data["status"] = "Failed" if log.result else "Stopped"
        log.event(f"{log.data['status']} after {int(time.monotonic() - log.started)} s (exit {log.result})")
        log.publish()
        log.handler.close()
