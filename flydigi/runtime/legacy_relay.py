# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Apex 5 input and physical controller ownership for USB/IP."""
from __future__ import annotations

import time
from typing import Callable, Protocol

from .. import ds5, motion, relay
from . import controller_relay
from .relay_client import FeedbackSink


class LegacyWriter(controller_relay.PadOutput, Protocol):
    @property
    def inbox(self) -> FeedbackSink: ...

    def connected(self, connected: bool) -> None: ...


def run(args, log, meter, client, publish, *, renderer: Callable[..., LegacyWriter]):
    pad = input_link(args, client.selector, publish, client.nodes, log)
    writer = renderer(pad, args, log)
    with controller_relay.receive(client, pad, writer.inbox, log):
        if pad.ctrl is not None:
            log(f"controller: {pad.ctrl.path}")
            if not args.no_motion:
                log(f"motion stream: {'enabled' if pad.motion_on else 'FAILED to enable'}")
        source = LegacyInput(pad, args, writer)
        controller_relay.serve(source, client, meter, log, publish)


def input_link(args, selector, publish, nodes, log):
    """The owner registers cleanup before opening either physical handle."""
    return relay.PadLink(want_ctrl=not args.dump, want_motion=not args.no_motion,
                         log=log, pad=selector, identified=publish, nodes=nodes)


class LegacyInput(controller_relay.PadInput):
    """Fold evdev, motion and battery events into a single virtual pad."""

    def __init__(self, pad, args, feedback: LegacyWriter):
        super().__init__(pad, args, feedback)
        positions = getattr(feedback.inbox, "positions", None)
        if positions:
            # A release and repull can share one evdev read. USB still
            # samples only the final state on its common input deadline.
            pad.on_frame = lambda reader: positions(*relay.trigger_axes(reader))
        self._next_info = 0.0
        if pad.reader is not None:
            relay.build_state(pad.reader, self.state)
            if positions:
                positions(self.state.l2, self.state.r2)

    def poll(self):
        if not self.pad.poll():
            return
        if self.pad.connected:
            relay.build_state(self.pad.reader, self.state)
        else:
            relay.release(self.state)
        self.feedback.connected(self.pad.connected)

    def read(self, ready):
        """Update the state sampled by the USB host every 4 ms."""
        pad = self.pad
        if pad.motion_fd in ready:
            _, report = self.read_motion()
            if report and report[0] == "motion":
                _, gyro, accel = report
                self.state.gyro = [v * self.args.gyro_scale for v in gyro]
                self.state.accel = [v * self.args.accel_scale for v in accel]
                self.state.sensor_timestamp += 188
                self.motion_frames += 1
            elif report and report[0] == "info":
                self._battery(report[1])
        if pad.motion_on and time.monotonic() >= self._next_info:
            self._next_info = time.monotonic() + 30.0
            pad.request_info()
        if pad.reader is not None and pad.reader.fileno() in ready and pad.read_input():
            relay.build_state(pad.reader, self.state)
            self.frames += 1

    def _battery(self, info):
        level = info["battery_level"]
        if info["charging"]:
            self.state.battery_status = ds5.BATTERY_CHARGING
            self.state.battery_charge = 10
        else:
            self.state.battery_charge = min(10, level * 2)
            self.state.battery_status = (
                ds5.BATTERY_FULL if level >= motion.MAX_LEVEL else ds5.BATTERY_DISCHARGING)
