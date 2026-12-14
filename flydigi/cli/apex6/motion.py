# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Motion mappings and analog response options."""
import json
import sys

from ... import gpa6_profile
from .profile import mapping_config, report_write
from .session import Invocation


def motion_mapping_changes(args):
    changes = {key: getattr(args, key) for key in ("axis_x", "axis_y", "source", "output")
               if getattr(args, key, None) is not None}
    for key in ("invert_x", "invert_y", "suspend_native_output"):
        if getattr(args, key, None) is not None:
            changes[key] = getattr(args, key) == "on"
    if getattr(args, "activation", None):
        changes["activation_slots"] = [dict(activation=mode, button=button) for mode, button in args.activation]
    elif getattr(args, "clear_activation", False) or getattr(args, "default_activation", False):
        changes["activation_slots"] = [] if args.clear_activation else None
    curve = {key: value for key, value in (("start", args.curve_start), ("end", args.curve_end),
            ("points", [] if args.clear_points else args.point)) if value is not None}
    if curve:
        changes["curve"] = curve
    return changes


def mapping(job: Invocation) -> int:
    args = job.args
    motion_module = args.command in ("tilt-stick", "stick-mouse")
    changes = motion_mapping_changes(args) if motion_module else {}
    if motion_module and args.state == "off" and changes:
        job.parser.error("off cannot be combined with mapping settings")
    feature = args.command.replace("-", "_")

    def edit_feature(data):
        config = gpa6_profile.MappingConfig(data)
        if motion_module and (args.state is not None or changes):
            config.set_motion_mapping(feature, None if args.state == "off" else changes)
        elif not motion_module and args.state is not None:
            value = {"keep": False, "suppress": True, "default": None}[args.state]
            config.set_zone_suspend(args.control, args.side, value, layer=args.layer)
        return config.blob

    config = mapping_config(job, edit_feature, require_v110=True)
    features = config.mapping_features()
    if motion_module:
        result = features.get(feature)
    else:
        if args.layer not in config.layer_ids():
            raise ValueError("selected mapping layer does not exist")
        value = features.get("zone_suspend", {}).get(args.layer, {}).get(f"{args.control}_{args.side}")
        result = {None: "default", False: "keep", True: "suppress"}[value]
    print(json.dumps(result, indent=2))
    return 0


def gyro(job: Invocation) -> int:
    args = job.args

    def edit_gyro(data):
        config = gpa6_profile.MappingConfig(data)
        keys = None
        if args.key is not None or args.key2 is not None:
            first, second = config.motion()["keys"]
            keys = (args.key if args.key is not None else first,
                    second if args.key2 is None else None if args.key2 == "none" else args.key2)
        target = {"left": "left stick", "right": "right stick"}.get(args.target, args.target)
        config.set_motion(target=target, enable_type="click" if args.enable == "toggle" else args.enable,
            keys=keys, mouse_window_radius=args.mouse_window_radius,
            **{key: None if getattr(args, key) is None else getattr(args, key) == "on"
               for key in ("invert_x", "invert_y")})
        config.set_motion_curve(start=args.curve_start, end=args.curve_end,
                                points=[] if args.clear_points else args.point)
        return config.blob

    config = mapping_config(job, edit_gyro)
    report_write(job)
    print(json.dumps({**config.motion(), "curve": config.motion_curve()}, indent=2))
    return 0


def response(job: Invocation) -> int:
    args, parser = job.args, job.parser
    native = any(getattr(args, key) is not None for key in ("curve_start", "curve_end", "point")) or args.clear_points
    facade = ("preset", "center", "edge") if args.command == "stick" else ("zero", "end")
    facade_write = any(getattr(args, key) is not None for key in facade)
    if args.point and args.clear_points:
        parser.error("--point and --clear-points cannot be combined")
    if native and facade_write:
        parser.error("edit either exact curve coordinates or preset/deadzone/travel controls in one command")
    protocol = job.device.protocol
    limits = gpa6_profile.has_press_limits(protocol.info())

    def edit_response(data):
        config = gpa6_profile.MappingConfig(data)
        if args.command == "stick":
            flags = {key: None if getattr(args, key) is None else getattr(args, key) == "on"
                     for key in ("circular", "invert_x", "invert_y")}
            preset = ("default", "instant", "delay", "custom").index(args.preset) if args.preset else None
            config.set_stick(args.side, curve_type=preset, center=args.center, edge=args.edge, **flags)
        else:
            config.set_trigger_curve(args.side, zero=args.zero, end=args.end)
        config.set_response_curve(args.command, args.side, start=args.curve_start,
            end=args.curve_end, points=[] if args.clear_points else args.point)
        if limits:
            warnings = gpa6_profile.zone_playback_warnings(config, previous=gpa6_profile.MappingConfig(data))
            if warnings:
                raise ValueError(warnings[0])
        return config.blob

    config = mapping_config(job, edit_response, prepare_analog=True)
    result = config.stick(args.side) if args.command == "stick" else config.trigger_curve(args.side)
    if limits:
        for warning in gpa6_profile.zone_playback_warnings(config):
            print(warning, file=sys.stderr)
    report_write(job)
    print(json.dumps(result, indent=2))
    return 0
