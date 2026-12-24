# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""DualSense trigger renderers for an already claimed GPA6 controller."""
from __future__ import annotations

from typing import Callable, Protocol

from .. import ds5, ds5_trigger_waveform, gpa6, waveform

MODE_ACK_TIMEOUT = 0.016  # two grip frames, below the audio queue limit
MODE_RETRY_DELAY = 0.125  # allow the firmware's 100 ms duplicate window to expire


class TriggerRenderer(Protocol):
    """The writer renders one tick. Input reads the current preset pair."""

    @property
    def presets(self) -> tuple[bytes | None, bytes | None]: ...

    def observe_releases(self, lows: list[tuple[int, float] | None]) -> None: ...

    def render(self, effects: dict[int, ds5.TriggerEffect], travel: tuple[int, int],
               now: float) -> tuple[tuple[float, ...], int]: ...

    def status(self, raw_travel: bool, active_frames: list[int]) -> str: ...


def renderer(fusion: bool, protocol: gpa6.Protocol, clock: Callable[[], float],
             log: Callable[[str], None]) -> TriggerRenderer:
    """Select a fresh trigger renderer when the controller session starts."""
    if fusion:
        return FusionTriggers()
    return IndependentTriggers(protocol, clock, log)


class FusionTriggers(ds5_trigger_waveform.TriggerWaveforms):
    """Stream a single trigger column, using normal gamepad travel."""

    presets = (None, None)

    def status(self, raw_travel: bool, active_frames: list[int]) -> str:
        left, right = active_frames
        return f"nonneutral_trigger_frames left={left} right={right}"


class IndependentTriggers:
    """Render a latched effect pair as volatile mode 4 presets on the writer."""

    def __init__(self, protocol: gpa6.Protocol, clock: Callable[[], float], log: Callable[[str], None]) -> None:
        self.protocol, self.clock, self.log = protocol, clock, log
        self.presets: tuple[bytes | None, bytes | None] = (None, None)
        self.requested: list[bytes | None] = [None, None]
        self.retry_at: list[float | None] = [None, None]
        self.next_mode = 0.0
        self.deferred_side: int | None = None

    def observe_releases(self, lows: list[tuple[int, float] | None]) -> None:
        """The firmware tracks crossings for each preset."""

    def status(self, raw_travel: bool, active_frames: list[int]) -> str:
        return (f"mode4_requested left={bool(self.requested[0])} "
                f"right={bool(self.requested[1])} raw_travel={raw_travel}")

    def render(self, effects: dict[int, ds5.TriggerEffect], travel: tuple[int, int],
               now: float) -> tuple[tuple[float, ...], int]:
        # The pad gates these effects using its own travel sensors. Leave
        # the waveform column disabled even when an effect is playing.
        self._update_presets(effects, now)
        return (), 0

    def _set_preset(self, side: int, params: bytes | None) -> None:
        # Publish one snapshot for the input thread.
        left, right = self.presets
        self.presets = (params, right) if side == 0 else (left, params)

    def _update_presets(self, effects: dict[int, ds5.TriggerEffect], now: float) -> None:
        if now + 1e-9 < self.next_mode:
            return
        # Only one 0x53 exchange per output tick. Its status reply carries
        # neither the side nor the mode. Keep playing grips between changes.
        pending: dict[int, bytes | None] = {}
        for side in (0, 1):
            params = ds5_trigger_waveform.preset(effects.get(side))
            retry = self.retry_at[side]
            if params != self.requested[side] or (retry is not None and now >= retry):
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

        # A lost ACK does not mean the write failed. Use raw input for
        # the affected side until a clear is confirmed. A new effect or
        # release supersedes any outstanding retry for this side.
        retrying = self.retry_at[side] is not None and params == self.requested[side]
        self.requested[side] = params
        self.retry_at[side] = None
        mode = 4 if params else 0
        if params:
            self._set_preset(side, params)
        label = f"0x53 target={side} mode={mode} params={(params or b'').hex()}"
        try:
            self.protocol.mode(side, mode, params or b"", timeout=MODE_ACK_TIMEOUT)
        except gpa6.ProtocolError as exc:
            if not retrying and (isinstance(exc, gpa6.ReplyTimeout) or not params):
                self.retry_at[side] = self.clock() + MODE_RETRY_DELAY
                self.log(f"Apex 6 {label} failed, retrying after 125 ms: {exc}")
            elif not params:
                # A failed clear could leave the motor armed. Let session
                # cleanup restore the profile before reopening this same mode.
                raise gpa6.ReplyTimeout(f"could not clear {label}: {exc}") from exc
            else:
                self.log(f"Apex 6 {label} unconfirmed, waiting for a new effect: {exc}")
        else:
            if retrying:
                self.log(f"Apex 6 acknowledged {label} after retry")
            if not params:
                self._set_preset(side, None)
        self.next_mode = self.clock() + waveform.PERIOD
