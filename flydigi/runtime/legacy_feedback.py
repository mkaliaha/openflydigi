# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Legacy DualSense feedback for either transport.

The host callbacks never claim a controller, run audio DSP, log or block on a
full queue. HID and PCM levels are independent. Trigger edges keep wire order
until overload, when only the last release and final mapped state of each
side matter. The output worker alone translates and writes a batch. Closing
the worker abandons pending output before PadLink restores the controller.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import threading
import time
from typing import Callable

from .. import ds5, effects, haptics, relay
from .relay_workers import RelayWorker

MAX_EDGES = 32
MAX_LATENCY = 0.040
PCM_FRAME = 2 * haptics.CHANNELS
MAX_BYTES = int(MAX_LATENCY * haptics.RATE) * PCM_FRAME
PERIOD = 1.0 / haptics.RUMBLE_HZ

Level = tuple[int, int]
Audio = tuple[float, bytes]
Edge = tuple[ds5.TriggerEffect, int]  # the left motor at the time of this edge
SILENCE: Level = (0, 0)


def _compact(edges: list[Edge]) -> list[Edge]:
    """Bound a burst without losing a release before a re-arm.

    An unknown effect leaves its side alone. It cannot displace the most
    recent valid state, even in a flood of unrecognized reports.
    """
    retained: list[Edge] = []
    final: set[str] = set()
    released: set[str] = set()
    for effect, left in reversed(edges):
        side = effect.side
        if side in released or (side in final and effect.type != 5):
            continue
        if relay.translate_ds5(effect, left) is None:
            continue
        retained.append((effect, left))
        final.add(side)
        if effect.type == 5:
            released.add(side)
    retained.reverse()
    return retained


@dataclass(frozen=True)
class Levels:
    hid: Level
    audio: Audio | None
    disconnected: bool


class Inbox:
    """One HID level, one PCM block for output, and a short diagnostic window."""

    def __init__(self, *, meter: bool = False, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.changed = threading.Event()
        self._lock = threading.Lock()
        self._edges: list[Edge] = []
        self._keys: dict[str, tuple] = {}
        self._left = 0
        self._hid = SILENCE
        self._latest: Audio | None = None
        self._meter: deque[Audio] = deque(maxlen=8 if meter else 0)
        self._disconnected = False
        self.reports = self.peak_edges = self.peak_audio = 0
        self.dropped_edges = self.dropped_audio = 0

    def on_output(self, data: bytes) -> None:
        parsed = ds5.parse_output(data)
        with self._lock:
            self.reports += 1
            if parsed["rumble"] is not None:
                self._hid = parsed["rumble"]
                self._left = self._hid[0]
            for effect in parsed["effects"]:
                key = effect.key()
                if self._keys.get(effect.side) == key:
                    continue
                self._keys[effect.side] = key
                if len(self._edges) >= MAX_EDGES:
                    self._edges = _compact(self._edges)
                    self.dropped_edges += MAX_EDGES - len(self._edges)
                self._edges.append((effect, self._left))
                self.peak_edges = max(self.peak_edges, len(self._edges))
        if not self.changed.is_set():
            self.changed.set()

    def on_haptics(self, data: bytes, _packets: object) -> None:
        if not data or len(data) % PCM_FRAME:
            return
        block = self.clock(), data[-MAX_BYTES:]
        with self._lock:
            if self._latest is not None:
                self.dropped_audio += 1
            self._latest = block
            self._meter.append(block)
            self.peak_audio = max(self.peak_audio, len(self._meter), 1)
        if not self.changed.is_set():
            self.changed.set()

    def meter_blocks(self) -> list[bytes]:
        with self._lock:
            now = self.clock()
            fresh = [data for stamp, data in self._meter if now - stamp <= MAX_LATENCY]
            self._meter.clear()
            return fresh

    def disconnect(self) -> None:
        """Invalidate old motor levels. Trigger state intentionally survives."""
        with self._lock:
            self._hid = SILENCE
            self._latest = None
            self._meter.clear()
            self._disconnected = True
        self.changed.set()

    def take_edges(self) -> list[Edge]:
        with self._lock:
            self.changed.clear()
            edges, self._edges = self._edges, []
            return edges

    def current_hid(self) -> Level:
        with self._lock:
            return self._hid

    def take_levels(self) -> Levels:
        with self._lock:
            audio = self._latest
            if audio is not None and self.clock() - audio[0] > MAX_LATENCY:
                self.dropped_audio += 1
                audio = None
            batch = Levels(self._hid, audio, self._disconnected)
            self._latest = None
            self._disconnected = False
            return batch


class LegacyFeedback:
    """One physical writer. The input owner alone opens and closes descriptors."""

    def __init__(self, pad: relay.PadLink, inbox: Inbox, *, log: Callable[[str], None] | None = None,
                 audio: haptics.UsbRumble | None = None, period: float = PERIOD,
                 idle_timeout: float | None = 0.1) -> None:
        self.pad = pad
        self.inbox = inbox
        self.log = log
        self.audio = audio
        self.period = period
        self.idle_timeout = idle_timeout
        self.worker = RelayWorker("feedback worker", self._run, unblock=inbox.changed.set)
        self._generation: int | None = None
        self._effects: dict[str, bytes] = {}
        self._last: Level | None = None
        self._last_hid: Level = SILENCE
        self._audio_until = 0.0
        self.motors: Level = SILENCE
        self.dsp_seconds = 0.0

    def _translate(self, edges: list[Edge], replay: bool) -> list[bytes]:
        packets = []
        for effect, left in edges:
            mapped = relay.translate(effect, left)
            if mapped is None:
                if self.log:
                    self.log(f"{effect} -> unmapped, trigger unchanged")
                continue
            side, mode, params = mapped
            if self.log:
                self.log(f"{effect} -> mode={mode} params={params}")
            payload = bytes(effects.common_effect_payload(side, mode, params))
            self._effects.pop(effect.side, None)  # replay in last-transition order
            self._effects[effect.side] = payload
            packets.append(payload)
        # A returning pad gets only the final state, including changes while
        # asleep. Never drain an old generation's transition history onto it.
        return list(self._effects.values()) if replay else packets

    def _process_levels(self, batch: Levels) -> None:
        if self.log and batch.hid != self._last_hid:
            self.log(f"rumble {batch.hid}")
        self._last_hid = batch.hid
        now = self.inbox.clock()
        if self.audio is not None:
            if batch.disconnected or now >= self._audio_until:
                self.audio.reset()
                self.motors = SILENCE
                self._audio_until = 0.0
            if batch.audio is not None:
                stamp, pcm = batch.audio
                if now - stamp < MAX_LATENCY:
                    started = time.monotonic()
                    self.motors = self.audio.update(pcm)
                    self.dsp_seconds += time.monotonic() - started
                    self._audio_until = stamp + MAX_LATENCY

    def _current(self, generation: int) -> bool:
        return (not self.worker.cancelled.is_set() and self.pad.generation == generation
                and not self.pad.broken)

    def step(self) -> None:
        """Send ordered trigger transitions before the newest mixed level."""
        with self.pad.lock:
            generation = self.pad.generation
            edges = self.inbox.take_edges()
        changed = self._generation is not None and generation != self._generation
        self._generation = generation
        packets = self._translate(edges, changed)
        # Release the physical lock between writes. A disconnect or stop
        # during the first exchange cancels the rest of the batch.
        for payload in packets:
            with self.pad.lock:
                ctrl = self.pad.ctrl
                if ctrl is None or not self._current(generation) or not self.pad.has_triggers:
                    break
                try:
                    ctrl.send(payload, wait=0.0)
                except OSError:
                    self.pad.broken = True
                    return
        # A stop level received while a trigger write blocked supersedes
        # the previous level before it can reach the controller.
        batch = self.inbox.take_levels()
        if changed or batch.disconnected:
            self._last = None
        self._process_levels(batch)
        with self.pad.lock:
            ctrl = self.pad.ctrl
            if ctrl is None or not self._current(generation):
                return
            # Either DSP or the physical lock may have stalled. Mix the
            # current HID level without consuming any newer PCM block.
            if self.inbox.clock() >= self._audio_until:
                self.motors = SILENCE
            value = haptics.mix_rumble(self.inbox.current_hid(), self.motors)
            if value == self._last:
                return
            try:
                effects.rumble(ctrl, value[0], value[1], wait=0.0)
                self._last = value
            except OSError:
                self.pad.broken = True

    def _run(self) -> None:
        # USB establishes a neutral baseline after 100 ms of silence.
        # UHID waits for an explicit output event.
        self.inbox.changed.wait(self.idle_timeout)
        while not self.worker.cancelled.is_set():
            self.step()
            # Audio alone must fall silent even if the host stops sending
            # buffers. No periodic controller writes when the pad is idle.
            until = self._audio_until
            delay = min(self.period, max(0.0, until - self.inbox.clock())) if until else self.period
            if self.worker.cancelled.wait(delay):
                return
            self.inbox.changed.wait(max(0.0, until - self.inbox.clock()) if until else None)
