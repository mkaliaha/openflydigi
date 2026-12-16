# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Feedback, trigger scenes and lighting of the active GPA6 profile."""
import json
import math
from threading import Event

from ...application.gpa6_profiles import EditorWrite
from ...drivers import feedback
from ...codecs.gpa6 import blocks, motors
from ...codecs.gpa6.lighting import MODES, LightingConfig, RGB
from .mapping import report_write
from .session import Invocation


def scene(job: Invocation) -> int:
    args = job.args
    ctrl, uid = job.pad.ctrl, job.pad.uid
    if job.edited or job.save:
        config = feedback.edit(ctrl, lambda c: c.set_trigger_scene(args.side, args.scene,
            travel=args.travel, frequency=args.frequency), save=args.save, expected_uid=uid,
            expected_slot=job.expected_slot, publish_recovery=job.publish_recovery)
    else:
        config = feedback.read(ctrl, expected_uid=uid)
    print(json.dumps({s: config.trigger_scene(s) for s in (motors.SIDES if args.side == "both" else (args.side,))}, indent=2))
    return 0


def vibration_test(job: Invocation) -> int:
    args = job.args
    if not math.isfinite(args.duration) or not 0 < args.duration <= 3600:
        job.parser.error("vibration-test duration must be in (0,3600]")
    slot = job.expected_slot
    if slot is None:
        slot = job.pad.status()[0]
    print("Hold either trigger past 20% to request rumble. Release both to stop. Ctrl-C ends the test.", flush=True)
    feedback.test_vibration(job.pad, expected_slot=slot, stop=Event(), seconds=args.duration)
    return 0


def vibration(job: Invocation) -> int:
    args = job.args
    if (job.edited or job.save) and args.target is None:
        job.parser.error("vibration edits require grips, left or right")
    current = job.current
    if job.edited:
        wanted = current.copy()
        wanted.set_vibration(args.target, enabled=None if args.enabled is None else args.enabled == "on",
                             level=args.level)
        current = job.write_profile(wanted)
    elif job.save:
        current = job.save_current(current)
    config = current.feedback()
    print(json.dumps(config.vibration(args.target) if args.target else config.describe(), indent=2))
    return 0


def _colour(value: str) -> RGB:
    if len(value) != 6 or any(c not in "0123456789abcdefABCDEF" for c in value):
        raise ValueError("colors must be six hexadecimal digits")
    r, g, b = bytes.fromhex(value)
    return r, g, b


def light(job: Invocation) -> int:
    args = job.args

    def edit_light(data: bytes) -> bytes:
        light = LightingConfig(data)
        if args.mode is not None:
            light.mode = MODES.index(args.mode)
        if args.brightness is not None:
            if light.mode == 0:
                raise ValueError("--brightness requires a lighting mode other than off")
            light.brightness = args.brightness
        if args.speed is not None:
            if light.mode in (0, 1):
                raise ValueError("--speed requires breathing, gradient, streaming or default lighting")
            light.speed = args.speed
        if args.color:
            if light.mode not in (1, 2, 3):
                raise ValueError("--color requires solid, breathing or gradient lighting")
            if light.mode == 1 and len(args.color) != 1:
                raise ValueError("solid lighting requires one color")
            light.colours = [_colour(value) for value in args.color]
        if args.vibration is not None:
            light.grip_sync = args.vibration == "on"
        return light.encode()

    current = job.current
    data = current.lighting
    if job.edited or job.save:
        wanted = edit_light(data) if job.edited else data
        request = EditorWrite.for_lighting(current.freeze(), wanted, save=job.save)
        data = job.write_config(request).lighting
    report_write(job)
    print(json.dumps(blocks.lighting_config(data), indent=2))
    return 0
