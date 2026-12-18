# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Control and outcome of a renderer invocation, independent of packet timing."""
from __future__ import annotations

from contextlib import contextmanager
import os
import select
import subprocess
import threading
import time
from typing import Any, IO, Iterator

from .. import games, xhaptics_desktop as desktop, xhaptics_diagnostics as diagnostics
from ..codecs import renderer
from .processes import Scanner


def game_exited(process: str, aliases: tuple[str, ...] = ()) -> bool:
    """Proton can close audio before the executable exits. Ignore launcher wrappers."""
    scanner = Scanner(games.process_index([dict(processGameName=process, processGameNames=aliases)]))
    deadline = time.monotonic() + desktop.GAME_EXIT_GRACE
    while True:
        if not any(confidence for _, confidence in scanner.refresh().values()):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(.25, remaining))


class Control:
    """One reader drains stderr, leaving the HID loop free of log and JSON work."""

    def __init__(self, stream: str = "", process: str | None = None,
                 recorder: diagnostics.Recorder | None = None, *, aliases: tuple[str, ...] = ()) -> None:
        self.stream = stream
        self.process = process
        self.aliases = aliases
        self.recorder = recorder
        self.structured = False
        self.started = False
        self.invalid = False
        self.driving: bool | None = None
        self.ready = False
        self.capture_ended = False
        self.failed = False
        self.exit_status: int | None = None
        self.forward = os.environ.get(renderer.EVENTS) == "1"
        self.done = threading.Event()
        self.thread: threading.Thread | None = None

    def event(self, line: str) -> None:
        if self.recorder:
            self.recorder.event(line)

    def receive(self, line: str) -> None:
        machine = line.startswith(renderer.PREFIX)
        if machine:
            self.structured = True
        try:
            event = renderer.decode(line)
        except ValueError:
            self.invalid = True
            self.event("Invalid renderer control record")
            return
        if event is None:
            if not self.structured and line.startswith((
                    "xhaptics-render: pw-record:", "xhaptics-render: playback stream ended")):
                self.capture_ended = True
            self.event(line)
            diagnostics.report(line)
            return
        if machine and self.forward:
            diagnostics.report(line)
        if machine:
            first = not self.started
            if self.exit_status is not None or (event.name == "startup") != first:
                self.invalid = True
        if event.name == "startup":
            self.started = True
            self.ready = self.capture_ended = False
        elif event.name == "capture_ready":
            if self.failed or self.ready or event.serial != self.stream:
                self.invalid = True
            self.ready = not self.invalid
        elif event.name == "waiting" and self.stream.isdecimal():
            self.invalid = True
        elif event.levels:
            if not self.structured:
                self.ready = True
            if self.recorder:
                self.recorder.sample(event.levels)
        elif event.name == "failure":
            if self.failed:
                self.invalid = True
            self.failed = True
            self.capture_ended = event.code == "capture_ended"
        elif event.name == "exit":
            self.exit_status = event.status

    def result(self, status: int) -> int:
        """Only Auto may turn a failed capture into a verified normal game exit."""
        if status == 0 and (self.failed or self.exit_status):
            return self.exit_status or 1
        if (status != 1 or not self.process or not self.ready or not self.capture_ended
                or self.invalid or (self.structured and self.exit_status != status)):
            return status
        try:
            nodes = desktop.playback_nodes(running_only=False)
            if any(str(n["object.serial"]) == self.stream for n in nodes):
                return status
            if game_exited(self.process, self.aliases):
                self.event("Game exited after audio stream closed")
                return 0
            self.event("Audio stream disappeared while the game was still running")
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            self.event(f"Could not verify game exit: {exc}")
        return status

    def _monitor(self, pipe: IO[bytes]) -> None:
        lines = renderer.Lines()
        publish_at = time.monotonic() + 1
        last_phase = None
        try:
            while True:
                phase = self.driving
                if phase != last_phase:
                    diagnostics.report("Playing Horizon Data Out" if phase else "Waiting for Horizon Data Out")
                    last_phase = phase
                if time.monotonic() >= publish_at:
                    if self.recorder:
                        self.recorder.publish()
                    publish_at = time.monotonic() + 1
                if not select.select([pipe], [], [], .1)[0]:
                    if self.done.is_set():
                        break
                    continue
                chunk = os.read(pipe.fileno(), 8192)
                for line in lines.feed(chunk, final=not chunk):
                    self.receive(line)
                if not chunk:
                    break
        except (OSError, ValueError) as exc:
            diagnostics.report(f"Renderer control stream unavailable: {exc}")

    def start(self, output: Any, pipe: IO[bytes]) -> None:
        if self.recorder:
            self.recorder.attach(output)
        self.thread = threading.Thread(target=self._monitor, args=(pipe,), daemon=True,
                                       name="renderer-control")
        self.thread.start()

    def drain(self) -> None:
        self.done.set()
        if self.thread and self.thread.ident is not None:
            self.thread.join(timeout=2)
            if self.thread.is_alive():
                self.recorder = None
                raise OSError("Renderer control reader did not finish")

    def finish(self, summary: str) -> None:
        diagnostics.report(summary)
        self.event(summary)

    def complete(self, status: int) -> int:
        result = self.result(status)
        if self.recorder:
            self.recorder.result = result
        return result


@contextmanager
def control(selector: str, mode: str | None, game: str, stream: str | None, *,
            preset: str | None = None) -> Iterator[Control]:
    title = None
    if mode:
        try:
            titles, _ = desktop.titles()
            title = next((t for t in titles if t["key"] == game), None)
        except (OSError, ValueError, TypeError, KeyError):
            pass
    process = title.get("process") if title and mode == "Auto" and not preset else None
    with diagnostics.record(selector, mode, game, stream, preset=preset,
                            label=title["label"] if title else None) as recorder:
        yield Control(stream or "", process, recorder, aliases=title.get("processGameNames", ()) if title else ())


@contextmanager
def child(command: list[str], output: Any, monitor: Control, *, stdin: bool,
          pass_fds: tuple[int, ...] = ()) -> Iterator[subprocess.Popen[bytes]]:
    """Stop outputs before waiting for a stalled subprocess or its logging pipe."""
    env = {**os.environ, renderer.EVENTS: "1", "OPENFLYDIGI_XHAPTICS_STATS": "1"}
    with subprocess.Popen(command, pass_fds=pass_fds, env=env, stdin=subprocess.PIPE if stdin else None,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as worker:
        try:
            assert worker.stderr is not None
            monitor.start(output, worker.stderr)
            yield worker
        except subprocess.TimeoutExpired as exc:
            raise OSError("renderer did not exit after closing stdout") from exc
        finally:
            try:
                output.stop()
            finally:
                if worker.poll() is None:
                    worker.terminate()
                    try:
                        worker.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        worker.kill()
                        worker.wait()
                monitor.drain()
