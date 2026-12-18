# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Process matching shared by Auto, game launch checks and audio discovery."""
from __future__ import annotations

import os
from typing import Any, Iterable, Mapping

Game = dict[str, Any]
Matches = dict[int, tuple[Game, int]]


def _basename(name: str) -> str:
    return os.path.basename(name.replace("\\", "/")).strip().lower()


def executable(name: str) -> str:
    """Compare native process names and Windows paths on the same basis."""
    return _basename(name).removesuffix(".exe")


def executable_names(names: Iterable[str]) -> set[str]:
    return {executable(name) for name in names} - {""}


def command_names(pid: str) -> set[str]:
    names: set[str] = set()
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            parts = fh.read().split(b"\0")
    except OSError:
        return names
    for raw in parts:
        if not raw:
            continue
        base = _basename(raw.decode("utf-8", "replace"))
        if base:
            names.add(base)
    return names


def candidate_names(pid: str) -> set[str]:
    """Include comm and arguments, since Proton can pass the game as a path."""
    try:
        with open(f"/proc/{pid}/comm") as stream:
            comm = stream.read().strip().lower()
    except (OSError, UnicodeError):
        return set()
    names = command_names(pid)
    return {comm, *names, *(executable(name) for name in names if name.endswith(".exe"))}


def has_executable_mapped(pid: str, exe_name: str) -> bool:
    """A launcher can pass the game on the command line without running it."""
    wanted = executable(exe_name) + ".exe"
    try:
        with open(f"/proc/{pid}/maps") as stream:
            for line in stream:
                parts = line.split(None, 5)
                if len(parts) == 6 and os.path.basename(parts[5].strip()).lower() == wanted:
                    return True
    except (OSError, UnicodeError):
        return False
    return False


class Scanner:
    """Which known games are running, examining each process only once.

    The first version re-read /proc/<pid>/comm and /proc/<pid>/cmdline for
    every process every second. Measured on an idle desktop of ~590 processes
    that cost 15.4s of CPU over 10 minutes -- about 2.5% of a core, spent
    almost entirely re-reading processes already ruled out. It hardly mattered
    when the daemon was something you started for a session; it matters once it
    starts at login and never stops.

    So processes are examined when they first appear and remembered after that.
    Steady state is one readdir of /proc per second.

    Recycled pids are not a hazard here: a pid is only skipped while it is
    continuously present, so missing one would need the kernel to wrap all of
    pid_max inside a single poll interval.
    """

    def __init__(self, index: Mapping[str, Game]) -> None:
        self.index = index
        self.seen: set[str] = set()
        self.matches: Matches = {}

    def _match(self, entry: str) -> tuple[Game, int] | None:
        """Return the strongest game match among this process's name and arguments."""
        best = None
        for name in candidate_names(entry):
            game = self.index.get(name)
            if game is None:
                continue
            confidence = self._confidence(entry, name)
            if confidence == 2:
                return game, confidence
            if best is None or confidence > best[1]:
                best = game, confidence
        return best

    @staticmethod
    def _confidence(entry: str, matched: str) -> int:
        """2 = it is the game, 1 = it calls itself that, 0 = it just mentions it."""
        if has_executable_mapped(entry, matched):
            return 2
        try:
            with open(f"/proc/{entry}/comm") as fh:
                comm = fh.read().strip().lower()
        except (OSError, UnicodeError):
            return 0
        # Linux can truncate comm to 15 bytes, including part of the .exe suffix.
        stem = executable(matched)
        if executable(comm) == stem or os.fsencode(comm) == os.fsencode(stem + ".exe")[:15]:
            return 1
        return 0

    def refresh(self) -> Matches:
        """Return {pid: (game, confidence)} for every known game running."""
        current = {e for e in os.listdir("/proc") if e.isdigit()}
        for entry in current - self.seen:
            found = self._match(entry)
            if found is not None:
                self.matches[int(entry)] = found
        # A process can be in /proc before Wine has mapped the PE, so a match
        # filed as weak is asked again. Only matched pids are re-examined --
        # a handful, against the hundreds the first sweep looks at.
        for pid, (game, confidence) in list(self.matches.items()):
            if confidence < 2:
                found = self._match(str(pid))
                if found is None:
                    del self.matches[pid]
                else:
                    self.matches[pid] = found
        for entry in self.seen - current:
            self.matches.pop(int(entry), None)
        self.seen = current
        return self.matches

    def reset(self) -> None:
        """Re-examine every process on the next refresh.

        Needed after a preferences change: turning auto on for a game that is
        already running has to take effect now, and that process was examined
        and filed away long ago.
        """
        self.seen.clear()
        self.matches.clear()
