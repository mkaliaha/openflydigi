# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Process boundary for the synchronous command-line adapters."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
import signal
import sys
from typing import Any, Callable, Iterator, Sequence, TextIO, Union


def warn_download() -> None:
    from ..downloads import WARNING
    print(f"Warning! {WARNING}", file=sys.stderr, flush=True)


class Effect(Enum):
    """What a parsed command can attempt, independent of live device support."""
    OFFLINE = "offline"
    FILE = "file change"
    INSPECT = "device inspection"
    SELECT = "profile selection"
    WRITE = "device change"
    SAVE = "request persistence"
    FACTORY_RESET = "controller-wide factory reset"
    LIVE = "live output"
    HOST = "host integration"


@dataclass
class Context:
    stdout: TextIO = field(default_factory=lambda: sys.stdout)
    stderr: TextIO = field(default_factory=lambda: sys.stderr)
    stdin: TextIO = field(default_factory=lambda: sys.stdin)
    root: Path = Path(__file__).resolve().parents[2]

    def prompt(self, text: str) -> str:
        if self.stdin is sys.stdin:
            return input(text)
        print(text, end="", file=self.stdout, flush=True)
        line = self.stdin.readline()
        if not line:
            raise EOFError
        return line.rstrip("\r\n")


Intent = Union[Effect, Callable[[argparse.Namespace], Effect]]
Command = Callable[[list[str], Context], Union[int, None]]


def register(parser: argparse.ArgumentParser, handler: Callable[..., Any], effect: Intent) -> None:
    parser.set_defaults(handler=handler, effect=effect)


def resolve(parser: argparse.ArgumentParser, args: argparse.Namespace) -> Effect:
    """Reject incomplete registrations before device selection or file changes."""
    if not callable(getattr(args, "handler", None)):
        parser.error("missing command handler")
    intent = getattr(args, "effect", None)
    effect = intent(args) if callable(intent) else intent
    if not isinstance(effect, Effect):
        parser.error("missing command effect")
    return effect


def run(argv: Sequence[str] | None, context: Context | None, command: Command, *,
        errors: tuple[type[Exception], ...] = (), interrupt: int | None = None) -> int:
    """Adapt argparse, streams and process errors at the outermost CLI boundary.

    Like argparse help, redirection is process-wide. Use application operations
    directly in threads and GUI code.
    """
    context = context or Context()
    with redirect_stdout(context.stdout), redirect_stderr(context.stderr):
        try:
            status = command(list(sys.argv[1:] if argv is None else argv), context)
            return 0 if status is None else status
        except SystemExit as exc:
            if isinstance(exc.code, int):
                return exc.code
            if exc.code is None:
                return 0
            print(exc.code, file=context.stderr)
            return 1
        except errors as exc:
            print(exc, file=context.stderr)
            return 1
        except KeyboardInterrupt:
            if interrupt is None:
                raise
            return interrupt


@contextmanager
def signal_handlers(handler: Callable[..., None], *signals: int) -> Iterator[None]:
    """Restore embedding applications' signal handlers, even on a failed start."""
    with ExitStack() as cleanup:
        for sig in signals:
            previous = signal.signal(sig, handler)
            if previous is not None:
                cleanup.callback(signal.signal, sig, previous)
        yield


@contextmanager
def interrupt_on_stop() -> Iterator[None]:
    def interrupt(*args: object) -> None:
        raise KeyboardInterrupt

    with signal_handlers(interrupt, signal.SIGTERM, signal.SIGHUP):
        yield
