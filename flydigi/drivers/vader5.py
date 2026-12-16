# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 identification, diagnostics and mapping checks for the Vader 5 Pro 7.2.2.8 firmware image.

Restrict the shared GPA6 editor to the qualified controller and commands.
Command 7 advertises mapping protocol 110 even with factory XMUL 1.8 in RAM.
"""
from __future__ import annotations

from threading import Event
from typing import Callable

from .. import device, gpa6, identity
from ..domain.devices import Driver
from ..domain.vader5 import Config, plan, validate
from . import bus, gpa6_capture, gpa6_write
from .gpa6_editor import Gpa6Editor
from .gpa6_capture import ReadOnly
from .gpa6_pad import Gpa6Pad


def snapshot_at(path: str, *, expected_uid: str) -> dict:
    """Open only the discovered pad node, then use the restricted diagnostic reader."""
    if path not in bus.find_nodes(device.FAMILY_PAD):
        raise device.DeviceNotFound("Selected Vader 5 Pro interface is unavailable")
    with bus.open_gpa6_pad(path) as ctrl:
        return snapshot(ctrl, expected_uid=expected_uid)


def snapshot(ctrl, *, expected_uid, operation=None):
    """Capture only active RAM. Never change slots, apply, save or restore."""
    if expected_uid is None:
        raise identity.WrongDevice("Expected the selected Vader 5 Pro UUID")
    data = gpa6_capture.read(ctrl, expected_uid=expected_uid, driver=Driver.VADER5, operation=operation,
                             schema="openflydigi.vader5.snapshot.v1")
    if any(not block["length"] for block in data["blocks"].values()):
        raise gpa6.ProtocolError("empty Vader 5 Pro configuration block")
    return data


def read_config(ctrl, *, expected_uid):
    return Gpa6Vader5(ctrl, expected_uid).read()


class Gpa6Vader5(Gpa6Pad[Config]):
    """Qualify the GPA6 Vader build before lending any write access."""

    driver = Driver.VADER5
    config_type = Config
    recovery_required = True

    def _capture(self, operation):
        return snapshot(self.ctrl, expected_uid=self.uid, operation=operation)

    def _check_switch_review(self, baseline):
        if baseline is None or baseline.uid != self.uid:
            raise identity.WrongDevice("selected Vader UUID differs from the reviewed configuration")
        validate(Config.thaw(baseline))

    def _editor(self, *, check_cancelled, dispatched):
        return Gpa6Editor(_WriteTransport(self.ctrl), self.uid, driver=self.driver,
                          check_cancelled=check_cancelled, dispatched=dispatched)


def switch_slot(ctrl, slot: int, *, expected_uid: str, expected_config: Config,
                publish_recovery: Callable[[Config], object], cancelled: Event | None = None,
                dispatched: Event | None = None) -> Config:
    return Gpa6Vader5(ctrl, expected_uid).switch(
        slot, expected_config=expected_config.freeze(), publish_recovery=publish_recovery,
        check_cancelled=gpa6_write.cancellation(None, cancelled), dispatched=dispatched)


class _WriteTransport(ReadOnly):
    """Keep the editor on the qualified configuration command subset."""

    def send(self, report, wait, until=None):
        command = report[3]
        if command not in (0xa0, 0xa4, 0xa7, 0x53):
            return super().send(report, wait, until)
        if command == 0x53 and (report[5] != 0 or report[6] > 1 or report[7] not in (0, 2)):
            raise gpa6.ProtocolError("only persistent Vader trigger vibration is writable")
        return self._send(report, wait=wait, until=until)


def write_config(ctrl, config: Config, *, expected_uid: str, expected_slot: int, expected_config: Config,
                 publish_recovery: Callable[[Config], object], save: bool = False,
                 cancelled: Event | None = None, dispatched: Event | None = None,
                 check_cancelled: Callable[[], None] | None = None) -> Config:
    """Write only the state the user reviewed, after a fresh recovery backup.

    Verify every command against all four blocks. Reverse only our own exact
    intermediate states. A7 is a separate, deferred operation and cannot be
    undone or safely repeated after a lost acknowledgment.
    """
    if type(expected_slot) is not int or expected_slot not in range(4) or type(save) is not bool:
        raise ValueError("expected an active slot in 0..3 and a boolean save flag")
    proposal = plan(expected_config, config, save=save)
    if proposal.before.slot != expected_slot or proposal.before.uid != expected_uid:
        raise gpa6.ProtocolError("selected Vader UUID or slot differs from the reviewed configuration")
    with ctrl.claim(timeout=0):
        pad = Gpa6Vader5(ctrl, expected_uid)
        return pad._execute(pad.snapshot(), proposal, publish_recovery=publish_recovery,
                            check_cancelled=check_cancelled, cancelled=cancelled, dispatched=dispatched)
