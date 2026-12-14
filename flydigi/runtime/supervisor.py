# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Supervise independent foreground game engines. Each owns its process group."""
from __future__ import annotations

from contextlib import contextmanager, suppress
import os
from pathlib import Path
import signal
import subprocess
from threading import Event
import time
from types import FrameType
from typing import Callable, Iterator, Mapping, Protocol, Sequence


RESTART_DELAY = 5.0
STOP_TIMEOUT = 15.0


def report(source: str, message: str) -> None:
    """Losing a log consumer must never interrupt process or controller cleanup."""
    with suppress(OSError, ValueError):
        print(f"[{source}] {message}", flush=True)


def log(message: str) -> None:
    report("flydigid", message)


@contextmanager
def stop_on_signal() -> Iterator[Event]:
    stopped = Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stopped.set()

    previous = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield stopped
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


class Process(Protocol):
    pid: int

    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


class Groups(Protocol):
    def start(self, argv: Sequence[str], cwd: str | Path) -> Process: ...
    def kill(self, proc: Process) -> None: ...


class PosixGroups:
    def start(self, argv: Sequence[str], cwd: str | Path) -> Process:
        return subprocess.Popen(argv, cwd=cwd, start_new_session=True)

    def kill(self, proc: Process) -> None:
        # A crashed or stuck engine may still have a helper holding its controller.
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


def supervise(commands: Mapping[str, Sequence[str]], stopped: Event, *, cwd: str | Path,
              clock: Callable[[], float] = time.monotonic, groups: Groups | None = None) -> None:
    """Keep each named command running until stopped. Give engines SIGTERM to clean up."""
    if groups is None:
        groups = PosixGroups()
    running: dict[str, Process] = {}
    retry_at: dict[str, float] = {}
    try:
        while not stopped.is_set():
            now = clock()
            for name, argv in commands.items():
                if stopped.is_set():
                    break
                proc = running.get(name)
                if proc is not None:
                    code = proc.poll()
                    if code is None:
                        continue
                    groups.kill(proc)
                    del running[name]
                    log(f"{name} exited with status {code}, retrying in {RESTART_DELAY:g}s")
                    retry_at[name] = now + RESTART_DELAY
                elif now >= retry_at.get(name, 0):
                    try:
                        running[name] = groups.start(argv, cwd)
                    except OSError as exc:
                        log(f"could not start {name}: {exc}, retrying in {RESTART_DELAY:g}s")
                        retry_at[name] = now + RESTART_DELAY
                    else:
                        log(f"started {name} (pid {running[name].pid})")
            stopped.wait(1.0)
    finally:
        for proc in running.values():
            proc.terminate()
        deadline = clock() + STOP_TIMEOUT
        for name, proc in running.items():
            try:
                proc.wait(timeout=max(0, deadline - clock()))
            except subprocess.TimeoutExpired:
                log(f"{name} did not stop in time, killing its process group")
            finally:
                groups.kill(proc)
                proc.wait()
