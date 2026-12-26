# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Apex 5 DualSense feedback over USB/IP.

Match Space Station 4.2.3.1 from PS5DataManager through ControllerSdk.
Callbacks translate small HID records and schedule changes. The single
writer owns controller I/O, logging and optional grip audio processing.
"""
from __future__ import annotations

from argparse import Namespace
from dataclasses import dataclass, field
import heapq
import itertools
import threading
import time
from typing import Callable, Union

from .. import ds5, effects, haptics, relay
from .relay_protocol import MAX_LATENCY
from .relay_workers import RelayWorker

RIGHT_DELAY = 0.100
# Allow a full delay window even at one changed R2 report per millisecond.
MAX_EDGES = 128
PERIOD = 1.0 / haptics.RUMBLE_HZ

Level = tuple[int, int]
Audio = tuple[float, bytes]
SILENCE: Level = (0, 0)


@dataclass(frozen=True)
class Trigger:
    """ControllerBusinessService compares mode and all five translated bytes."""

    side: int
    mode: int
    params: bytes
    source: ds5.TriggerEffect = field(compare=False)


Command = Union[Trigger, Level]
# Serial numbers preserve arrival order when deadlines coincide.
Pending = tuple[float, int, Command]


def _compact(pending: list[Pending]) -> list[Pending]:
    """On overload keep the last release and final state per side, and latest rumble."""
    retained = []
    final: set[int] = set()
    released: set[int] = set()
    motor = False
    for item in sorted(pending, reverse=True):
        command = item[2]
        if isinstance(command, Trigger):
            if command.side in released or (command.side in final and command.mode != 0):
                continue
            final.add(command.side)
            if command.mode == 0:
                released.add(command.side)
        elif motor:
            continue
        else:
            motor = True
        retained.append(item)
    retained.reverse()
    return retained


@dataclass(frozen=True)
class Levels:
    hid: Level
    audio: Audio | None
    disconnected: bool


class Inbox:
    """Space Station trigger deadlines, HID rumble and the newest audio block."""

    _trigger_delays = (0.0, RIGHT_DELAY)
    _max_edges = MAX_EDGES

    def __init__(self, *, play_audio: bool = True, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.changed = threading.Event()
        self._lock = threading.Lock()
        self._pending: list[Pending] = []
        self._overflow_until: float | None = None
        self._serial = itertools.count()
        self._effects: dict[int, Trigger] = {}
        self._unmapped: dict[str, ds5.TriggerEffect] = {}
        self._left = 0
        self._hid = SILENCE
        self._grip_since = 0.0
        self.play_audio = play_audio
        self._latest: Audio | None = None
        self._disconnected = False
        self.peak_edges = 0
        self.dropped_edges = self.dropped_audio = 0

    def _trim(self) -> None:
        retained = _compact(self._pending)
        self.dropped_edges += len(self._pending) - len(retained)
        self._pending = retained

    def _enqueue(self, due: float, command: Command) -> None:
        if len(self._pending) >= self._max_edges:
            self._trim()
            self._overflow_until = max(item[0] for item in self._pending)
        earlier = not self._pending or due < self._pending[0][0]
        heapq.heappush(self._pending, (due, next(self._serial), command))
        self.peak_edges = max(self.peak_edges, len(self._pending))
        if earlier:
            self.changed.set()

    def on_output(self, data: bytes, received_at: float | None = None) -> None:
        with self._lock:
            if not (33 <= len(data) <= 64 and data[0] == ds5.DS_OUTPUT_REPORT_USB):
                return
            now = self.clock() if received_at is None else received_at
            # The vendor uses exact flag values for two independent decisions.
            # Only the cached left motor participates in trigger translation.
            flags = data[1]
            if now >= self._grip_since:
                if flags in (1, 2, 3):
                    self._hid = (data[4], data[3])
                    self._enqueue(now, self._hid)
                if flags in (1, 64):
                    self._left = data[4]
            self._triggers(data, now)

    def _triggers(self, data: bytes, now: float) -> None:
        # PS5DataManager's trigger guard is always true, even on a
        # motor-only report. Inspect both blocks independently of flags.
        for side, offset in (("left", 22), ("right", 11)):
            if not data[offset]:
                continue
            effect = ds5.TriggerEffect(side, data[offset], data[offset + 1:offset + 11])
            mapped = relay.translate(effect, self._left)
            if mapped is None:
                # Preserve --dump diagnostics without displacing valid commands.
                self._unmapped[side] = effect
                self.changed.set()
                continue
            target, mode, params = mapped
            command = Trigger(target, mode, bytes(params), effect)
            if self._effects.get(target) == command:
                continue
            self._effects[target] = command
            self._enqueue_trigger(now, command)

    def _enqueue_trigger(self, now: float, command: Trigger) -> None:
        # Each changed program, including Off, keeps its USB receipt time.
        self._enqueue(now + self._trigger_delays[command.side - 1], command)

    def on_audio(self, pcm: bytes, received_at: float) -> None:
        with self._lock:
            if not self.play_audio or received_at < self._grip_since:
                return
            if self._latest is not None:
                self.dropped_audio += 1
            else:
                self.changed.set()
            self._latest = received_at, pcm

    def _reset_levels(self) -> None:
        # Also discard grip reports still in transit on the USB socket.
        self._grip_since = self.clock()
        self._hid = SILENCE
        self._left = 0
        self._latest = None
        self._disconnected = True

    def _reset_queue(self, *, disconnected: bool) -> None:
        self._pending.clear()
        self._overflow_until = None
        if disconnected:
            self._unmapped.clear()
        self._reset_levels()

    def disconnect(self) -> None:
        with self._lock:
            self._reset_queue(disconnected=True)
        self.changed.set()

    def take_unmapped(self) -> list[ds5.TriggerEffect]:
        with self._lock:
            unknown = list(self._unmapped.values())
            self._unmapped.clear()
            return unknown

    def take_due(self, replay: bool) -> list[Command]:
        with self._lock:
            self.changed.clear()
            return self._take_due(replay, self.clock())

    def _take_due(self, replay: bool, now: float) -> list[Command]:
        if replay:
            # The input owner verified a new handle. Include effects that
            # changed while asleep, without replaying a burst of old shots.
            self._reset_queue(disconnected=False)
            return [self._effects[k] for k in sorted(self._effects)]
        if self._overflow_until is not None and self._pending[0][0] <= now:
            # Draining one side must not end overload handling while
            # the other side of the same burst is still waiting.
            self._trim()
            if now >= self._overflow_until:
                self._overflow_until = None
        ready = []
        while self._pending and self._pending[0][0] <= now:
            ready.append(heapq.heappop(self._pending)[2])
        return ready

    def _deadlines(self) -> list[float]:
        return [self._pending[0][0]] if self._pending else []

    def timeout(self, next_pcm: float | None, expires: float) -> float | None:
        with self._lock:
            deadlines = self._deadlines()
            if next_pcm is not None and self._latest is not None:
                deadlines.append(next_pcm)
            if expires:
                deadlines.append(expires)
            return max(0.0, min(deadlines) - self.clock()) if deadlines else None

    def current_hid(self) -> Level:
        with self._lock:
            return self._hid

    def trigger_due(self) -> bool:
        with self._lock:
            now = self.clock()
            return any(due <= now and isinstance(cmd, Trigger) for due, _, cmd in self._pending)

    def take_levels(self, next_pcm: float = 0.0) -> Levels:
        with self._lock:
            now = self.clock()
            audio = None
            if self._disconnected or now >= next_pcm:
                audio, self._latest = self._latest, None
                if audio is not None and now - audio[0] > MAX_LATENCY:
                    self.dropped_audio += 1
                    audio = None
            batch = Levels(self._hid, audio, self._disconnected)
            self._disconnected = False
            return batch


class LegacyFeedback:
    """Space Station translation, scheduling and optional grip audio."""

    def __init__(self, pad: relay.PadLink, inbox: Inbox, *, log: Callable[[str], None] | None = None,
                 audio: haptics.UsbRumble | None = None) -> None:
        self.pad = pad
        self.inbox = inbox
        self.log = log
        self.audio = audio
        self._generation: int | None = None
        self._last: Level | None = None
        self._last_hid: Level = SILENCE
        self._audio_until = self._next_pcm = 0.0
        self.motors: Level = SILENCE
        self.dsp_seconds = self._reported_dsp = 0.0
        self._lock = threading.Lock()
        self.worker = RelayWorker("feedback worker", self._run, unblock=inbox.changed.set)

    def connected(self, connected: bool) -> None:
        with self._lock:
            if connected:
                self.inbox.changed.set()
            else:
                self.inbox.disconnect()

    def _run(self) -> None:
        while not self.worker.cancelled.is_set():
            with self._lock:
                self.step(self.worker.cancelled)
                timeout = self.timeout()
            if not self.worker.cancelled.is_set():
                self.inbox.changed.wait(timeout)

    def _process_levels(self, batch: Levels) -> None:
        if self.log and batch.hid != self._last_hid:
            self.log(f"rumble {batch.hid}")
        self._last_hid = batch.hid
        now = self.inbox.clock()
        if self.audio is not None:
            if batch.disconnected or (self._audio_until and now >= self._audio_until):
                self.audio.reset()
                self.motors = SILENCE
                self._audio_until = self._next_pcm = 0.0
            if batch.audio is not None:
                stamp, pcm = batch.audio
                if now - stamp < MAX_LATENCY:
                    started = time.monotonic()
                    self.motors = self.audio.update(pcm)
                    self.dsp_seconds += time.monotonic() - started
                    self._audio_until = stamp + MAX_LATENCY
                    self._next_pcm = now + PERIOD

    def _current(self, generation: int, cancelled: threading.Event | None) -> bool:
        return (not (cancelled and cancelled.is_set()) and self.pad.generation == generation
                and not self.pad.broken)

    def step(self, cancelled: threading.Event | None = None) -> None:
        with self.pad.lock:
            generation = self.pad.generation
            changed = self._generation is not None and generation != self._generation
            self._generation = generation
            commands = self.inbox.take_due(changed)
        # Release the physical lock between writes. A disconnect or stop
        # during the first exchange cancels the rest of the batch.
        for command in commands:
            if isinstance(command, Trigger):
                if self.log:
                    self.log(f"{command.source} -> mode={command.mode} params={list(command.params)}")
            elif self.audio is not None:
                continue  # Mix only the newest HID level with PCM below.
            elif self.log:
                self.log(f"rumble {command}")
            with self.pad.lock:
                ctrl = self.pad.ctrl
                if not self._current(generation, cancelled):
                    return
                if ctrl is None:
                    continue
                try:
                    if isinstance(command, Trigger):
                        packet = effects.common_effect_payload(
                            command.side, command.mode, command.params, preview=True)
                        ctrl.send(packet, wait=0.0)
                    else:
                        effects.rumble(ctrl, *command, wait=0.0)
                except OSError:
                    self.pad.broken = True
                    return
        if self.log:
            for effect in self.inbox.take_unmapped():
                self.log(f"{effect} -> unmapped, trigger unchanged")
        # A second timer can expire during the first write. Drain it
        # before mixing PCM or sending any grip update.
        if self.audio is None or self.inbox.trigger_due():
            return
        # A stop level received while a trigger write blocked supersedes
        # the previous level before it can reach the controller.
        batch = self.inbox.take_levels(self._next_pcm)
        if changed or batch.disconnected:
            self._last = None
        self._process_levels(batch)
        with self.pad.lock:
            ctrl = self.pad.ctrl
            if ctrl is None or not self._current(generation, cancelled):
                return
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

    def timeout(self) -> float | None:
        return self.inbox.timeout(self._next_pcm if self.audio is not None else None, self._audio_until)

    def status(self) -> str:
        line = f"motors={self.motors} stale_dropped={self.inbox.dropped_audio} " if self.audio else ""
        dsp = self.dsp_seconds
        line += (f"dsp={(dsp - self._reported_dsp) * 1000:.0f}ms "
                 f"edge_peak={self.inbox.peak_edges} edge_dropped={self.inbox.dropped_edges}")
        self._reported_dsp = dsp
        return line


def space_station(pad: relay.PadLink, args: Namespace, log: Callable[[str], None]) -> LegacyFeedback:
    return writer(pad, args, log, inbox=Inbox(play_audio=args.motors))


def writer(pad: relay.PadLink, args: Namespace, log: Callable[[str], None], *, inbox: Inbox) -> LegacyFeedback:
    audio = None
    if args.motors:
        audio = haptics.UsbRumble(gain=args.gain, crossover=args.crossover, gate=args.gate, curve=args.curve)
    return LegacyFeedback(pad, inbox, log=None if args.quiet else log, audio=audio)
