# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Adjustable Apex 5 triggers on the shared feedback queue and writer."""
from __future__ import annotations

from argparse import Namespace
import time
from typing import Callable

from .. import ds5, ds5_trigger_apex5, effects, relay
from ..domain.trigger_tuning import BANDED_VIBRATION, DEFAULTS, Tuning
from ..storage import trigger_tuning
from .legacy_feedback import MAX_EDGES, Command, Inbox, LegacyFeedback, Trigger, writer

# A game's Off and restore can arrive in adjacent USB callbacks.
REFRESH_WINDOW = 0.001


def _travel_key(cmd: Trigger) -> tuple[int, bytes] | None:
    """Keep the original endpoints even when K5 presets are byte-identical."""
    if cmd.mode == effects.MODE_RECOIL or (
            cmd.mode == effects.MODE_SNIPER and cmd.source.type in BANDED_VIBRATION):
        return cmd.source.type, cmd.source.params[:2]
    return None


class TravelAssist:
    """Track presets handed to the writer independently of queued changes."""

    def __init__(self) -> None:
        self.active: dict[int, tuple[Trigger, tuple[int, int] | None]] = {}
        self.withdrawn: set[int] = set()
        self.moves: dict[int, bool] = {}

    def move(self, before: tuple[int, int], after: tuple[int, int]) -> bool:
        for side, (_, bounds) in self.active.items():
            if not bounds:
                continue
            reset, cutoff = bounds
            old, new = before[side - 1], after[side - 1]
            if old < cutoff <= new:
                self.moves[side] = True
            elif new <= reset < old:
                self.moves[side] = False
        return bool(self.moves)

    def continues(self, cmd: Trigger) -> bool:
        return cmd.side in self.active and _travel_key(self.active[cmd.side][0]) == _travel_key(cmd)

    def select(self, cmd: Trigger, tuning: Tuning, position: int) -> Trigger | None:
        """Select the program at its deadline, using the current travel."""
        side = cmd.side
        previous = self.active.get(side)
        continuing = self.continues(cmd)
        bounds = ds5_trigger_apex5.release_limits(cmd.source, tuning) if cmd.mode else None
        self.active[side] = cmd, bounds
        if not continuing:
            self.moves.pop(side, None)
        was_withdrawn = side in self.withdrawn
        # A pull can cross the cutoff and come partway back in one read.
        # Respect that crossing even if a strength change is due now.
        past_cutoff = self.moves.get(side, False) or (continuing and was_withdrawn)
        if bounds and (past_cutoff or position >= bounds[1]):
            self.withdrawn.add(side)
            if was_withdrawn or (previous and previous[0].mode == effects.MODE_NORMAL):
                return None
            return Trigger(side, effects.MODE_NORMAL, bytes(5), cmd.source)
        self.withdrawn.discard(side)
        if was_withdrawn:
            return cmd if cmd.mode else None
        # Updating the travel limits alone must not restart a running preset.
        return None if previous and previous[0] == cmd else cmd

    def transitions(self, blocked: set[int]) -> list[Trigger]:
        result: list[Trigger] = []
        for side, withdraw in list(self.moves.items()):
            # An upcoming change can supersede a restore. It must not
            # prevent withdrawal of a program already driving the motor.
            if not withdraw and side in blocked:
                continue
            del self.moves[side]
            if withdraw == (side in self.withdrawn):
                continue
            cmd = self.active[side][0]
            if withdraw:
                self.withdrawn.add(side)
                result.append(Trigger(side, effects.MODE_NORMAL, bytes(5), cmd.source))
            else:
                self.withdrawn.remove(side)
                result.append(cmd)
        return result


class AdjustableInbox(Inbox):
    """Filter refreshes before scheduling and handle travel-based release.

    The inherited lock protects the queue and positions. Only the
    feedback worker writes to the controller.
    """

    def __init__(self, *, play_audio: bool = True, clock: Callable[[], float] = time.monotonic,
                 tuning: Tuning = DEFAULTS) -> None:
        super().__init__(play_audio=play_audio, clock=clock)
        self._trigger_delays = (tuning.l2_delay_ms / 1000, tuning.r2_delay_ms / 1000)
        # The base queue covers one 100 ms delay at 1 kHz. Reserve room
        # for the other side while both sets of commands are waiting.
        self._max_edges = MAX_EDGES + min(tuning.l2_delay_ms, tuning.r2_delay_ms)
        self._positions = (0, 0)
        self._tuning = tuning
        self._assist = TravelAssist()
        # A Weapon stays past its break on the return stroke until reset.
        self._held: dict[int, tuple[int, int]] = {}
        # At most one tentative Off and one replacement strength per side.
        # _effects still describes the last scheduled hardware presets.
        self._off: dict[int, tuple[float, Trigger]] = {}
        # A None reset means the axis already crossed it. Keep the strength
        # cancellable until the writer runs, even if the player repulls.
        self._deferred: dict[int, tuple[int | None, Trigger]] = {}
        self.refreshes = self.deferrals = self.rearms = 0

    def _triggers(self, data: bytes, now: float) -> None:
        if self._off:
            self._flush_off(now)
        # parse_output honors the enable bits, including explicit Stop (00).
        # Process L2 first so a companion refresh sees the prior R2 preset.
        for effect in reversed(ds5.parse_output(data)["effects"]):
            mapped = ds5_trigger_apex5.translate(effect, tuning=self._tuning)
            if mapped is None:
                self._unmapped[effect.side] = effect
                self.changed.set()
            else:
                self._filter(now, Trigger(*mapped, effect))

    def _schedule(self, now: float, command: Trigger) -> None:
        side = command.side
        previous = self._effects.get(side)
        # An equivalent preset can have a different source (e.g. Bow and
        # Weapon). Keep the source current for the next eligibility check.
        self._effects[side] = command
        self._track_weapon(command)
        if previous != command or _travel_key(previous) != _travel_key(command):
            self._enqueue_trigger(now, command)

    def _limits(self, command: Trigger) -> tuple[int, int] | None:
        if command.mode != effects.MODE_RECOIL:
            return None
        limits = ds5_trigger_apex5.weapon_limits(command.source)
        if limits:
            # The physical restore may precede the end of the game's
            # refresh band. Keep filtering strength churn in that band.
            bounds = ds5_trigger_apex5.release_limits(command.source, self._tuning)
            if bounds:
                return min(limits[0], bounds[0]), bounds[1]
        return limits

    def _track_weapon(self, command: Trigger) -> None:
        side = command.side
        position = self._positions[side - 1]
        limits = self._limits(command)
        if limits and position >= limits[1]:
            self._held[side] = limits
        elif not limits or position <= limits[0] or self._held.get(side) != limits:
            self._held.pop(side, None)

    def _can_refresh(self, side: int) -> bool:
        # A redundant preview can kick a held trigger. Companion Feedback
        # also resets both motors on K5.
        old = self._effects.get(side)
        if not old or not old.mode:
            return False
        weapon = self._effects.get(3 - side) if old.source.type == 0x21 else old
        return bool(weapon and weapon.mode and ds5_trigger_apex5.weapon_limits(weapon.source))

    def _flush_off(self, now: float) -> None:
        for side, (start, command) in list(self._off.items()):
            if now >= start + REFRESH_WINDOW:
                del self._off[side]
                self._deferred.pop(side, None)
                self._schedule(start, command)

    def _filter(self, now: float, command: Trigger) -> None:
        side = command.side
        old = self._effects.get(side)
        pending = self._off.pop(side, None)
        deferred = self._deferred.get(side)
        repeat = deferred and deferred[1].source.key() == command.source.key()
        limits = self._limits(command)
        held_weapon = (limits is not None and self._held.get(side) == limits and old is not None
                       and _travel_key(old) == _travel_key(command))
        if pending:
            # Cancelling Off also cancels its timer. Wake the writer if
            # the return stroke was waiting for this decision.
            if side in self._assist.moves:
                self.changed.set()
            # At any travel, ignore an exact replay of the active block.
            # Only a held Weapon can defer a change in strength.
            if held_weapon or repeat or (old and old.source.key() == command.source.key()):
                self.refreshes += 1
            else:
                self._deferred.pop(side, None)
                self._schedule(*pending)
                self._schedule(now, command)
                return
        elif command.source.type == 0x05 and self._can_refresh(side):
            self._off[side] = now, command
            self.changed.set()
            return
        if repeat:
            # A release between Off and this refresh may already have
            # crossed the reset point while the decision was pending.
            self._release_strength(side)
            return
        self._deferred.pop(side, None)
        if held_weapon and limits and old != command:
            self._deferred[side] = limits[0], command
            self.deferrals += 1
            return
        self._schedule(now, command)

    def _rearm(self, side: int) -> Trigger | None:
        """Restore the latest strength without replaying an older queued value."""
        _, command = self._deferred.pop(side)
        self._effects[side] = command
        self.rearms += 1
        # A deferred strength belongs to the last scheduled Weapon on
        # this side. If still queued, replace just that strength, keeping
        # the heap key and every other program change intact.
        last = max(((due, serial, i) for i, (due, serial, item) in enumerate(self._pending)
                    if isinstance(item, Trigger) and item.side == side), default=None)
        if last is None:
            return command
        due, serial, index = last
        self._pending[index] = due, serial, command
        return None

    def _release_strength(self, side: int) -> None:
        reset, command = self._deferred[side]
        if side not in self._off and (reset is None or self._positions[side - 1] <= reset):
            self._deferred[side] = None, command
            self.changed.set()

    def positions(self, left: int, right: int) -> None:
        """Publish input only. The feedback worker owns every hardware write."""
        with self._lock:
            if self._positions == (left, right) and not self._off:
                return
            if self._assist.move(self._positions, (left, right)):
                self.changed.set()
            self._positions = left, right
            if self._off:
                self._flush_off(self.clock())
            for current in self._effects.values():
                self._track_weapon(current)
            for side in tuple(self._deferred):
                self._release_strength(side)

    def _reset_queue(self, *, disconnected: bool) -> None:
        super()._reset_queue(disconnected=disconnected)
        if disconnected:
            self._positions = (0, 0)
        for _, command in (*self._deferred.values(), *self._off.values()):
            self._effects[command.side] = command
        self._deferred.clear()
        self._off.clear()
        self._held.clear()
        self._assist = TravelAssist()
        if not disconnected:
            for current in self._effects.values():
                self._track_weapon(current)

    def _deadlines(self) -> list[float]:
        return super()._deadlines() + [start + REFRESH_WINDOW for start, _ in self._off.values()]

    def _take_due(self, replay: bool, now: float) -> list[Command]:
        if self._off and not replay:
            self._flush_off(now)
        # Resolve local returns before draining the USB queue so a strength
        # can still replace its queued preset without changing the deadline.
        commands: list[Command] = []
        if self._deferred and not replay:
            for side, (reset, _) in tuple(self._deferred.items()):
                if reset is None and side not in self._off:
                    replacement = self._rearm(side)
                    if replacement:
                        commands.append(replacement)
        commands.extend(super()._take_due(replay, now))
        ready: list[Command] = []
        for cmd in commands:
            if isinstance(cmd, Trigger):
                selected = self._assist.select(cmd, self._tuning, self._positions[cmd.side - 1])
                if selected:
                    ready.append(selected)
            else:
                ready.append(cmd)
        if self._assist.moves:
            # A future change of strength alone must not block rearming
            # the installed preset for a rapid repull.
            blocked = {c.side for _, _, c in self._pending if isinstance(c, Trigger) and not self._assist.continues(c)}
            for transition in self._assist.transitions(blocked.union(self._off)):
                side = transition.side
                if transition.mode and side in self._deferred:
                    replacement = self._rearm(side)
                    if replacement:
                        transition = replacement
                        self._assist.select(transition, self._tuning, self._positions[side - 1])
                ready.append(transition)
        return ready


def adjustable(pad: relay.PadLink, args: Namespace, log: Callable[[str], None]) -> LegacyFeedback:
    """One immutable tuning snapshot per controller client, including reconnects."""
    try:
        tuning = trigger_tuning.load()
    except (OSError, ValueError) as exc:
        log(f"Ignoring invalid Apex 5 tuning in {trigger_tuning.path()}: {exc}")
        tuning = DEFAULTS
    return writer(pad, args, log, inbox=AdjustableInbox(play_audio=args.motors, tuning=tuning))
