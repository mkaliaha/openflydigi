# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Feedback, trigger scenes and lighting of the active Apex profile."""
import json
import math
import time

from ... import gpa6_config, gpa6_haptics
from .profile import report_write
from .session import Invocation


def scene(job: Invocation) -> int:
    args = job.args
    ctrl, uid = job.device.handle, job.device.uid
    if job.edited or job.save:
        config = gpa6_haptics.edit(ctrl, lambda c: c.set_trigger_scene(args.side, args.scene,
            travel=args.travel, frequency=args.frequency), save=args.save, expected_uid=uid)
    else:
        config = gpa6_haptics.read(ctrl, expected_uid=uid)
    print(json.dumps({s: config.trigger_scene(s) for s in (gpa6_haptics.SIDES if args.side == "both" else (args.side,))}, indent=2))
    return 0


def vibration_test(job: Invocation) -> int:
    args = job.args
    if not math.isfinite(args.duration) or not 0 < args.duration <= 3600:
        job.parser.error("vibration-test duration must be in (0,3600]")
    ctrl, uid = job.device.handle, job.device.uid
    with gpa6_haptics.VibrationTest(ctrl, expected_uid=uid) as test:
        print("Hold either trigger past 20% to request rumble. For trigger feedback, pull the trigger being tested. Release both to stop; Ctrl-C ends the test.", flush=True)
        stop = time.monotonic() + args.duration
        while time.monotonic() < stop:
            test.tick()
            time.sleep(.05)
    return 0


def vibration(job: Invocation) -> int:
    args = job.args
    if (job.edited or job.save) and args.target is None:
        job.parser.error("vibration edits require grips, left or right")
    ctrl, uid = job.device.handle, job.device.uid
    if job.edited or job.save:
        config = gpa6_haptics.edit(ctrl, lambda c: c.set_vibration(args.target,
            enabled=None if args.enabled is None else args.enabled == "on", level=args.level),
            save=args.save, expected_uid=uid)
    else:
        config = gpa6_haptics.read(ctrl, expected_uid=uid)
    print(json.dumps(config.vibration(args.target) if args.target else config.describe(), indent=2))
    return 0


def light(job: Invocation) -> int:
    args = job.args
    ctrl, uid, protocol = job.device.handle, job.device.uid, job.device.protocol

    def edit_light(data):
        current = gpa6_config.lighting_config(data)
        modes = ("off", "solid", "breathing", "gradient", "streaming", "default")
        mode = modes.index(args.mode) if args.mode else current["base"]["mode"]
        values = current["base"].get("config") or {}
        brightness = args.brightness if args.brightness is not None else values.get("brightness", 50)
        speed = args.speed if args.speed is not None else values.get("speed", 50)
        colors = values.get("colors", [values.get("color", {"r": 255, "g": 255, "b": 255})])
        if args.brightness is not None and mode == 0:
            raise ValueError("--brightness requires a lighting mode other than off")
        if args.speed is not None and mode in (0, 1):
            raise ValueError("--speed requires breathing, gradient, streaming or default lighting")
        if args.color:
            if mode not in (1, 2, 3):
                raise ValueError("--color requires solid, breathing or gradient lighting")
            if mode == 1 and len(args.color) != 1:
                raise ValueError("solid lighting requires one color")
            colors = []
            for color in args.color:
                if len(color) != 6 or any(c not in "0123456789abcdefABCDEF" for c in color):
                    raise ValueError("colors must be six hexadecimal digits")
                colors.append(dict(zip(("r", "g", "b"), bytes.fromhex(color))))
        config = (None if mode == 0 else {"color": colors[0], "brightness": brightness} if mode == 1
                  else {"colors": colors, "brightness": brightness, "speed": speed} if mode in (2, 3)
                  else {"brightness": brightness, "speed": speed})
        return gpa6_config.encode_lighting({"base": {"mode": mode, "config": config},
            "vibration": current["vibration"] if args.vibration is None else args.vibration == "on"})
    if job.edited or args.save:
        # Save-only keeps the original bytes and the slot fingerprint
        # that edit_ram verified when reading them.
        transform = edit_light if job.edited else bytes
        data = gpa6_config.edit_ram(ctrl, 4, transform, save=args.save, expected_uid=uid)
    else:
        data = protocol.read_ram(4)
    report_write(job)
    print(json.dumps(gpa6_config.lighting_config(data), indent=2))
    return 0
