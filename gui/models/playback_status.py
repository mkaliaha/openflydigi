# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One helper invocation's presentation state. No Qt or process ownership."""
from __future__ import annotations

from flydigi.codecs import renderer


class PlaybackStatus:
    def __init__(self, serial: str = "") -> None:
        self.serial = serial
        self.lines = renderer.Lines()
        self.ready = False
        self.structured = False
        self.message = "Starting playback…"
        self.log = ""
        self.failure = ""
        self.terminal = False

    def receive(self, chunk: bytes, *, final: bool = False) -> None:
        for line in self.lines.feed(chunk, final=final):
            if self.terminal:
                continue
            if line.startswith(renderer.PREFIX):
                self.structured = True
            try:
                event = renderer.decode(line)
            except ValueError:
                continue
            if event is None:
                self.log = (self.log + line + "\n")[-3000:]
                if not self.structured:
                    self.message = line
                    if line.startswith(("Capturing ", "Waiting for Horizon Data Out")):
                        self.ready = True
                elif line in ("Playing Horizon Data Out", "Waiting for Horizon Data Out"):
                    self.message = line
            elif event.name == "capture_ready":
                if event.serial != self.serial:
                    self.terminal = True
                    self.failure = self.message = "Renderer reported a different playback stream"
                    self.ready = False
                else:
                    self.ready = True
                    self.message = f"Capturing stream #{event.serial}"
            elif event.name == "waiting" and not self.serial:
                self.ready = True
                self.message = "Waiting for Horizon Data Out"
            elif event.name in ("failure", "exit"):
                self.terminal = True
                self.ready = False
                if event.name == "failure":
                    self.failure = self.message = event.message

    def finished(self, status: int) -> str:
        if status:
            return self.failure or self.log.strip() or f"Playback exited with status {status}"
        return "Playback stopped"
