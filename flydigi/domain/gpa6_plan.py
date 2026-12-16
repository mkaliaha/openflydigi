# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Plan reversible changes between validated, destination-bound GPA6 snapshots."""
from __future__ import annotations

from ..codecs.gpa6 import blocks, feedback, rules
from ..codecs.gpa6.motors import MotorConfig, SIDES
from ..codecs.gpa6.rules import Triggers as Triggers
from ..codecs.gpa6.wire import ProtocolError
from .gpa6_profile import Plan, Snapshot, Step


def _globals(current: bytes, wanted: bytes) -> list[Step]:
    steps = []
    for name in blocks.GLOBAL_FIELDS:
        _, region = blocks.global_field(name)
        if current[region] != wanted[region]:
            blocks.restorable_global(current, name)
            data = blocks.restorable_global(wanted, name)
            after = current[:region.start] + data + current[region.stop:]
            steps.append(Step(1, current, after, name))
            current = after
    if current != wanted:
        raise ProtocolError("backup differs in non-writable global bytes")
    return steps


def plan_blocks(before: Snapshot, wanted: Snapshot, *, triggers: Triggers | None = None,
                save: bool, allow_globals: bool = False) -> Plan:
    """Reject opaque changes and prove each intermediate step can be reversed."""
    if triggers is None:
        info = before.source()
        triggers = rules.from_info(info).triggers(info["features_raw"])
    old, new = before.blocks(), wanted.blocks()
    steps: list[Step] = []
    if allow_globals:
        steps.extend(_globals(old[1], new[1]))
    elif old.get(1) != new.get(1):
        raise ProtocolError("a profile edit cannot replace global settings")

    motors, destination = MotorConfig(old[6]), MotorConfig(new[6])

    def motor(side: str, mode: int, params: bytes = b"") -> None:
        previous = bytes(motors.blob)
        motors.set_trigger(side, mode, params)
        after = bytes(motors.blob)
        if previous != after:
            steps.append(Step(6, previous, after, side))

    for side in SIDES:
        src, dst = motors.trigger(side), destination.trigger(side)
        if src["record"] == dst["record"]:
            continue
        if triggers is Triggers.HAPTIC:
            # One area-0 command replaces a complete scene record. Keep the
            # off step for mode transitions and changes spanning a remap.
            if src["mode"] == dst["mode"] == 1 and old[5] == new[5]:
                continue
            motor(side, 0)
        elif triggers is Triggers.VIBRATION:
            for entry in (src, dst):
                if entry["mode"] != 0 and (entry["mode"] != 2 or entry["params"] not in
                                            (b"\x00\x40\x01", feedback.BIND_PARAMS)):
                    raise ProtocolError(f"unsupported {side} trigger binding")
        else:
            raise ProtocolError("controller does not report trigger haptics")

    # Both qualified firmwares retain lighting across the mapping commit.
    for ram in (4, 5):
        if old[ram] != new[ram]:
            steps.append(Step(ram, old[ram], new[ram]))
    for side in SIDES:
        entry = destination.trigger(side)
        if motors.trigger(side)["record"] != entry["record"]:
            motor(side, entry["mode"], entry["params"])
    if motors.blob != new[6]:
        raise ProtocolError("backup differs in non-writable motor bytes or has a non-restorable trigger record")
    return Plan(before, wanted, tuple(steps), save, (1, 4, 5, 6))
