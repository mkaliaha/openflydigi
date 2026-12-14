# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Native activator, layer, macro and zone edits and their playback diagnostics."""
import json
import sys

from ...codecs.gpa6 import actions as native_actions, edits, layout, playback, profile, rules, wire
from ...domain import controls
from .profile import mapping_config, report_write
from .session import Invocation


def action_target(text):
    """Gamepad shorthand, layer shortcuts, or a native target JSON object."""
    if text.startswith("{"):
        target = json.loads(text)
    elif text.startswith(("layer-hold:", "layer-toggle:")):
        kind, value = text.split(":", 1)
        target = {"type": kind.replace("-", "_"), "layer_id": int(value)}
    else:
        target = text
    native_actions.encode_target(target)
    return target


def bind(job: Invocation) -> int:
    args, parser = job.args, job.parser
    if args.command == "bind":
        try:
            if args.action and len(args.action) > 5:
                raise ValueError("a button supports at most five activators")
            bindings = []
            for kind, target in args.action or ():
                if kind not in native_actions.ACTIVATORS:
                    raise ValueError("unknown activator type: " + kind)
                bindings.append({"type": kind, "target": action_target(target)})
        except ValueError as exc:
            parser.error(str(exc))
    protocol = job.device.protocol
    build = rules.from_info(protocol.info()) if args.command == "bind" else rules.APEX
    policy = edits.EditPolicy(build, edits.Mode.COMMAND)

    def binding_warnings(config, actions):
        try:
            macros = config.macros(layer=args.layer)
        except wire.ProtocolError:
            macros = []  # Opaque definitions should not block unrelated binding repairs.
        return playback.button_playback_warnings(actions, layer=args.layer, macros=macros, rules=build)

    def edit_bindings(data):
        config = profile.MappingConfig(data)
        if args.command == "layer-add":
            config.ensure_layer(args.number)
        elif args.action is not None or args.clear:
            policy.set_activators(config, args.source, None if args.clear else bindings, layer=args.layer)
            if build.measured:
                actions = config.activators(args.source, layer=args.layer)
                for warning in binding_warnings(config, actions):
                    print(warning, file=sys.stderr)
        return config.blob

    config = mapping_config(job, edit_bindings)
    result = ({"source": args.source, "layer": args.layer,
               "activators": config.activators(args.source, layer=args.layer)}
              if args.command == "bind" else {"layers": config.layer_ids()})
    if build.measured:
        warnings = binding_warnings(config, result["activators"])
        if warnings:
            result["playback_warnings"] = warnings
    report_write(job)
    print(json.dumps(result, indent=2))
    return 0


def zones(job: Invocation) -> int:
    args, parser = job.args, job.parser
    zone_mode = getattr(args, "mode", None)
    if args.clear and zone_mode is not None:
        parser.error("--clear and --mode cannot be combined")
    zone_values = None
    if args.zone is not None:
        try:
            maximum = 8 if args.command == "stick-zones" else 4
            if len(args.zone) > maximum:
                raise ValueError(f"at most {maximum} zones are supported")
            zone_values = []
            for parts in args.zone:
                low, high, target = parts[-3:]
                low, high = int(low), int(high)
                if not 0 <= low <= high <= 255:
                    raise ValueError("zone ranges require 0 <= START <= STOP <= 255")
                zone = {"start": low, "stop": high, "target": action_target(target)}
                if args.command == "stick-zones":
                    if parts[0] not in layout.DIRECTIONS:
                        raise ValueError("unknown stick direction: " + parts[0])
                    zone["dir"] = parts[0]
                zone_values.append(zone)
        except ValueError as exc:
            parser.error(str(exc))
    protocol = job.device.protocol
    build = rules.from_info(protocol.info())
    policy = edits.EditPolicy(build, edits.Mode.COMMAND)

    def change_zones(config):
        values = [] if args.clear else zone_values
        if args.command == "trigger-zones":
            config.trigger_zones(args.side, layer=args.layer)
            if values is not None:
                config.set_trigger_zones(args.side, values, layer=args.layer)
        else:
            config.set_stick_zones(args.side, values, angle_mode=zone_mode, layer=args.layer)

    def edit_zones(data):
        config = profile.MappingConfig(data)
        policy.apply_analog(config, change_zones, previous=config)
        return config.blob

    config = mapping_config(job, edit_zones, prepare_analog=True)
    result = (config.trigger_zones(args.side, layer=args.layer) if args.command == "trigger-zones"
              else config.stick_zones(args.side, layer=args.layer))
    report_write(job)
    if build.measured:
        for warning in playback.zone_playback_warnings(config, rules=build):
            print(warning, file=sys.stderr)
    print(json.dumps(result, indent=2))
    return 0


def macro(job: Invocation) -> int:
    args, parser = job.args, job.parser
    if args.command == "macro" and args.clear and any(getattr(args, key) is not None for key in ("mode", "interval", "name", "bind")):
        parser.error("--clear cannot be combined with macro edits or --bind")
    macro_steps = None
    if args.command == "macro":
        if args.steps_file is not None:
            with open(args.steps_file, encoding="utf-8") as stream:
                macro_steps = json.load(stream)
            if not isinstance(macro_steps, list):
                raise ValueError("macro steps file must contain a JSON list")
        elif args.empty:
            macro_steps = []
        elif args.step is not None:
            macro_steps = []
            for delay, event, target in args.step:
                if event not in ("press", "release"):
                    raise ValueError("macro step event must be press or release")
                step = {"delay": int(delay), "event": controls.MACRO_PRESS if event == "press" else controls.MACRO_RELEASE}
                step["target" if target.startswith("{") else "key"] = json.loads(target) if target.startswith("{") else target
                macro_steps.append(step)
    protocol = job.device.protocol
    build = rules.from_info(protocol.info())
    policy = edits.EditPolicy(build, edits.Mode.COMMAND)

    def warn_macro(config, macro):
        if build.measured and macro is not None:
            warnings = playback.macro_playback_warnings(macro["steps"], mode=macro["type"])
            warnings.extend(playback.macro_binding_warnings(config, macro, layer=args.layer, rules=build))
            for warning in warnings:
                print(f"Layer {args.layer} macro {macro['macro_id']}. {warning}", file=sys.stderr)

    def edit_macro(data):
        config = profile.MappingConfig(data)
        if args.clear:
            config.clear_macro(args.id, layer=args.layer)
        else:
            if any(v is not None for v in (macro_steps, args.mode, args.interval, args.name, args.copy_from)):
                policy.set_macro(config, args.id, steps=macro_steps, macro_type=args.mode,
                                 interval=args.interval, name=args.name, layer=args.layer,
                                 copy_of=args.copy_from)
            if args.bind is not None:
                binding = {"type": "simple", "target": {"type": "macro", "macro_id": args.id}}
                policy.set_activators(config, args.bind, [binding], layer=args.layer)
            warn_macro(config, config.macro(args.id, layer=args.layer))
        return config.blob

    config = mapping_config(job, edit_macro)
    result = config.macros(layer=args.layer) if args.command == "macros" else config.macro(args.id, layer=args.layer)
    report_write(job)
    if not job.edited:
        for macro in result if args.command == "macros" else [result]:
            warn_macro(config, macro)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0
