# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One-shot relay workers with selectable completion and synchronous teardown."""
from __future__ import annotations

from contextlib import contextmanager
import os
import signal
import threading
from typing import Callable, Iterator


class Wakeup:
    """Wake a select-based owner on any terminal event.

    All producers must be joined before closing the pipe. There is no need to
    drain it: completion always ends the session, even on an unexpected return.
    """

    def __init__(self) -> None:
        self.fd, self._writer = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)

    def notify(self) -> None:
        try:
            os.write(self._writer, b"\0")
        except BlockingIOError:
            pass  # The owner already has a readable byte.

    def __enter__(self) -> Wakeup:
        return self

    def __exit__(self, *exc: object) -> None:
        os.close(self._writer)
        os.close(self.fd)


@contextmanager
def _defer_stop() -> Iterator[None]:
    # The CLI translates these signals to KeyboardInterrupt. Do not lose the
    # child between creating it and recording ownership, or escape from join
    # while that child still owns a controller. Children inherit the blocked
    # set, leaving the owner responsible for cancellation.
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGHUP, signal.SIGTERM})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


class RelayWorker:
    """A relay worker runs until cancelled. An early return is a failure."""

    def __init__(self, name: str, run: Callable[[], None], *,
                 unblock: Callable[[], None] | None = None) -> None:
        self.name = name
        self._run = run
        self._unblock = unblock
        self._thread: threading.Thread | None = None
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.failed: BaseException | None = None
        self.on_exit: Callable[[], None] | None = None

    @property
    def started(self) -> bool:
        return self._thread is not None

    def start(self) -> None:
        if self.started or self.cancelled.is_set():
            raise RuntimeError(f"{self.name} is a one-shot worker")
        with _defer_stop():
            thread = threading.Thread(target=self._execute, name=self.name, daemon=False)
            thread.start()
            self._thread = thread

    def _execute(self) -> None:
        try:
            self._run()
            if not self.cancelled.is_set():
                self.failed = RuntimeError("exited without a stop request")
        except BaseException as exc:
            self.failed = exc
        finally:
            self.done.set()
            if self.on_exit:
                self.on_exit()

    def check(self) -> None:
        if self.failed is not None:
            raise RuntimeError(f"{self.name} failed: {self.failed}") from self.failed

    def close(self) -> None:
        with _defer_stop():
            self.cancelled.set()
            if self._thread is not None:
                try:
                    if self._unblock and not self.done.is_set():
                        self._unblock()
                finally:
                    self._thread.join()
