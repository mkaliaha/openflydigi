# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Control records only. Binary motor output never passes through this decoder."""
from __future__ import annotations

import ast
from dataclasses import dataclass
import json
import math
from typing import Any, Iterator

EVENTS = "OPENFLYDIGI_XHAPTICS_EVENTS"
PREFIX = "XH_EVENT "
VERSION = 1
LINE_LIMIT = 16384


def _versioned(data: object) -> dict:
    if (not isinstance(data, dict) or type(data.get("version")) is not int
            or data["version"] != VERSION):
        raise ValueError("Unsupported renderer protocol version")
    return data


def _serial(value: object) -> str:
    if type(value) is not int or not 0 < value < 2**64:
        raise ValueError("Invalid playback stream serial")
    return str(value)


def stream_row(serial: str, fields: list[str]) -> dict[str, str]:
    if not all(isinstance(s, str) for s in fields):
        raise ValueError("Invalid playback stream label")
    labels = dict.fromkeys(filter(None, fields))
    return dict(serial=serial, label=" · ".join([*labels, "#" + serial]))


def listing(text: str) -> list[dict[str, str]]:
    """New listings are one JSON document. Old versions printed Go %q columns."""
    rows: list[dict[str, str]] = []
    if text.lstrip().startswith("{"):
        streams = _versioned(json.loads(text)).get("streams")
        if not isinstance(streams, list):
            raise ValueError("Invalid renderer stream listing")
        for props in streams:
            if not isinstance(props, dict) or props.get("media.class") != "Stream/Output/Audio":
                raise ValueError("Expected a playback stream")
            rows.append(stream_row(_serial(props.get("object.serial")),
                                   [props.get(k, "") for k in ("application.name", "node.name", "media.name")]))
    else:
        for line in text.splitlines():
            if not line:
                continue
            serial, *fields = line.split("\t")
            if not serial.isascii() or not serial.isdecimal() or len(fields) != 3:
                raise ValueError("Invalid legacy renderer listing")
            try:
                labels = [ast.literal_eval(s) for s in fields]
            except (SyntaxError, ValueError, RecursionError) as exc:
                raise ValueError("Invalid legacy renderer label") from exc
            rows.append(stream_row(_serial(int(serial)), labels))
    if len({r["serial"] for r in rows}) != len(rows):
        raise ValueError("Duplicate playback stream serial")
    return rows


@dataclass(frozen=True)
class Levels:
    input: float
    grip_peak: float
    trigger_peak: float
    voice: bool


@dataclass(frozen=True)
class Event:
    name: str
    serial: str = ""
    levels: Levels | None = None
    code: str = ""
    message: str = ""
    status: int | None = None


def _levels(data: dict[str, Any]) -> Levels:
    def number(key: str) -> float:
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("Invalid renderer level")
        return float(value)
    voice = data.get("voice")
    if type(voice) is not bool:
        raise ValueError("Invalid speech filter state")
    return Levels(number("input"), number("gripPeak"), number("triggerPeak"), voice)


def _decode(line: str) -> Event | None:
    if line.startswith("XH_STATS "):
        raw = json.loads(line[9:])
        if not isinstance(raw, dict):
            raise ValueError("Invalid renderer level report")
        return Event("levels", levels=_levels(raw))
    if not line.startswith(PREFIX):
        return None
    data = _versioned(json.loads(line[len(PREFIX):]))
    name = data.get("event")
    if name in ("startup", "waiting"):
        return Event(name)
    if name == "capture_ready":
        return Event(name, serial=_serial(data.get("serial")))
    if name == "levels":
        return Event(name, levels=_levels(data))
    if name == "failure":
        code, message = data.get("code"), data.get("message")
        if isinstance(code, str) and isinstance(message, str):
            return Event(name, code=code, message=message)
    if name == "exit" and type(data.get("status")) is int:
        return Event(name, status=data["status"])
    raise ValueError("Unknown or invalid renderer event")


def decode(line: str) -> Event | None:
    """Human messages return None. Refuse malformed machine events as a unit."""
    try:
        return _decode(line)
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ValueError("Invalid renderer control record") from exc


class Lines:
    """Retain partial UTF-8 bytes and discard an entire oversized line."""
    def __init__(self) -> None:
        self.pending = b""
        self.skipping = False

    def feed(self, chunk: bytes, *, final: bool = False) -> Iterator[str]:
        pieces = chunk.split(b"\n")
        for i, piece in enumerate(pieces):
            if not self.skipping:
                if len(self.pending) + len(piece) > LINE_LIMIT:
                    self.skipping = True
                    self.pending = b""
                else:
                    self.pending += piece
            if final or i < len(pieces) - 1:
                if self.skipping:
                    yield "Discarded oversized renderer message"
                elif self.pending:
                    yield self.pending.decode(errors="replace").rstrip("\r")
                self.pending = b""
                self.skipping = False
