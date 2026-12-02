# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Supervise independent foreground game engines. Each owns its process group."""
from contextlib import contextmanager, suppress
import os
import signal
import subprocess
from threading import Event
import time


RESTART_DELAY = 5.0
STOP_TIMEOUT = 15.0


def log(message):
    print(f"[flydigid] {message}", flush=True)


@contextmanager
def stop_on_signal():
    stopped = Event()

    def request_stop(_signum, _frame):
        stopped.set()

    previous = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield stopped
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _kill_group(proc):
    # A crashed or stuck engine may still have a helper holding its controller.
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)


def supervise(commands, stopped, *, cwd):
    """Keep each named command running until stopped. Give engines SIGTERM to clean up."""
    running = {}
    retry_at = {}
    try:
        while not stopped.is_set():
            now = time.monotonic()
            for name, argv in commands.items():
                proc = running.get(name)
                if proc is not None:
                    code = proc.poll()
                    if code is None:
                        continue
                    _kill_group(proc)
                    del running[name]
                    log(f"{name} exited with status {code}, retrying in {RESTART_DELAY:g}s")
                    retry_at[name] = now + RESTART_DELAY
                elif now >= retry_at.get(name, 0):
                    try:
                        running[name] = subprocess.Popen(argv, cwd=cwd, start_new_session=True)
                    except OSError as exc:
                        log(f"could not start {name}: {exc}, retrying in {RESTART_DELAY:g}s")
                        retry_at[name] = now + RESTART_DELAY
                    else:
                        log(f"started {name} (pid {running[name].pid})")
            stopped.wait(1.0)
    finally:
        for proc in running.values():
            proc.terminate()
        deadline = time.monotonic() + STOP_TIMEOUT
        for name, proc in running.items():
            try:
                proc.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                log(f"{name} did not stop in time, killing its process group")
            finally:
                _kill_group(proc)
                proc.wait()
