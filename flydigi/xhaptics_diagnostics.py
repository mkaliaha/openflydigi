# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Per-controller Fusion diagnostics, shared by manual playback and Auto."""
from collections import deque
from contextlib import contextmanager
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import time

from . import ds5_session
from .storage import files


def report(line: str) -> None:
    try:
        print(line, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        # A detached terminal cannot change the playback outcome.
        pass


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
        self.last_sample = 0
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
            files.write_atomic(self.path, json.dumps(self.data).encode())
        except OSError as exc:
            if "error" not in self.data:
                self.data["error"] = str(exc)
                report(f"xHaptics diagnostics: {exc}")

    def sample(self, levels):
        if self.data.get("voice") != levels.voice:
            self.event("Speech filter " + ("on" if levels.voice else "off"))
        self.last_sample = time.monotonic()
        self.data.update(input=levels.input, gripPeak=levels.grip_peak,
                         triggerPeak=levels.trigger_peak, voice=levels.voice)

    def attach(self, session):
        self.session = session
        self.event(f"Outputs · grips={session.stream_grips} triggers={session.stream_triggers}")


@contextmanager
def record(selector, mode, game, stream, *, preset=None, label=None):
    if not mode or not ds5_session.full_selector(selector):
        yield None
        return
    try:
        log = Recorder(selector, mode, game, stream, label=label, preset=preset)
    except OSError as exc:
        report(f"xHaptics diagnostics unavailable: {exc}")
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
