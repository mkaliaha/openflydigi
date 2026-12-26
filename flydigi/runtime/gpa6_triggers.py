# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""DualSense trigger renderers for an already claimed GPA6 controller."""
from __future__ import annotations

from typing import Callable, Protocol

from .. import ds5, ds5_trigger_waveform, gpa6, waveform


class TriggerRenderer(Protocol):
    """The writer renders one tick. Input reads the current preset pair."""

    @property
    def presets(self) -> tuple[bytes | None, bytes | None]: ...

    def observe_releases(self, lows: list[tuple[int, float] | None]) -> None: ...

    def render(self, effects: dict[int, ds5.TriggerEffect], travel: tuple[int, int],
               now: float) -> tuple[tuple[float, ...], int]: ...

    def status(self, raw_travel: bool, active_frames: list[int]) -> str: ...


def renderer(fusion: bool, protocol: gpa6.Protocol, clock: Callable[[], float]) -> TriggerRenderer:
    """Select a fresh trigger renderer when the controller session starts."""
    if fusion:
        return FusionTriggers()
    return IndependentTriggers(protocol, clock)


class FusionTriggers(ds5_trigger_waveform.TriggerWaveforms):
    """Stream a single trigger column, using normal gamepad travel."""

    presets = (None, None)

    def status(self, raw_travel: bool, active_frames: list[int]) -> str:
        left, right = active_frames
        return f"nonneutral_trigger_frames left={left} right={right}"


class IndependentTriggers:
    """Render a latched effect pair as volatile mode 4 presets on the writer."""

    def __init__(self, protocol: gpa6.Protocol, clock: Callable[[], float]) -> None:
        self.protocol, self.clock = protocol, clock
        self.presets: tuple[bytes | None, bytes | None] = (None, None)
        self.next_mode = 0.0
        self.deferred_side: int | None = None

    def observe_releases(self, lows: list[tuple[int, float] | None]) -> None:
        """The firmware tracks crossings for each preset."""

    def status(self, raw_travel: bool, active_frames: list[int]) -> str:
        left, right = self.presets
        return f"mode4_requested left={bool(left)} right={bool(right)} raw_travel={raw_travel}"

    def render(self, effects: dict[int, ds5.TriggerEffect], travel: tuple[int, int],
               now: float) -> tuple[tuple[float, ...], int]:
        # The pad gates these effects using its own travel sensors. Leave
        # the waveform column disabled even when an effect is playing.
        self._update_presets(effects, now)
        return (), 0

    def _update_presets(self, effects: dict[int, ds5.TriggerEffect], now: float) -> None:
        if now + 1e-9 < self.next_mode:
            return
        # Send at most one preset change per tick alongside the grip stream.
        pending: dict[int, bytes | None] = {}
        for side in (0, 1):
            params = ds5_trigger_waveform.preset(effects.get(side))
            if params != self.presets[side]:
                pending[side] = params
        if not pending:
            self.deferred_side = None
            return

        # A one-shot (01) needs a crossing after arming. A loop (00) can
        # start under an existing hold. Give a skipped side the next turn
        # if still due, always using its latest request.
        left, right = pending.get(0), pending.get(1)
        if self.deferred_side is not None and self.deferred_side in pending:
            side = self.deferred_side
        elif left and right and left[0] == 0 and right[0] == 1:
            side = 1
        else:
            side = min(pending)
        params = pending[side]
        self.deferred_side = 1 - side if len(pending) == 2 else None

        # The receiver suppresses identical success replies across both sides.
        # Publish the new travel routing once the HID write completes.
        self.protocol.mode(side, 4 if params else 0, params or b"", wait_for_ack=False)
        left, right = self.presets
        self.presets = (params, right) if side == 0 else (left, params)
        self.next_mode = self.clock() + waveform.PERIOD
