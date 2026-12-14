# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""XMUL compatibility report and loader checks for offline and connected tools."""
from dataclasses import dataclass
from typing import Any

from ...domain import controls
from . import layout, loader, playback
from .actions import BUTTONS, decode_activators
from .blocks import inspect_block, mapping_header
from .motors import MotorConfig, SIDES
from .issues import Handling, Issue
from .profile import MappingConfig
from .rules import APEX, BuildRules
from .wire import ProtocolError


@dataclass
class Inspection:
    """Decoded fields and distinct loader and playback evidence."""
    decoded: dict[str, Any]
    activation: tuple[Issue, ...]
    playback: tuple[Issue, ...]


def _decode(parsed, config, protocol_version, rules):
    data, layers = parsed.data, parsed.layers
    modules = parsed.modules()
    result = mapping_header(data, protocol_version=protocol_version, build=rules)
    result.update(modules)
    names = {value: key for key, value in BUTTONS.items()}
    result["decoded_scope"] = "button activators, macros, zones, gyro, tilt, stick mouse, timing and stick/trigger response"
    result["layers"] = []
    for layer_id, _, _, entries in layers:
        mappings = {}
        for source, _, _, activators in entries:
            if len(activators) == 5 and activators[0:2] == b"\0\0" and activators[3:] == b"\0\0":
                mappings[names[source]] = names.get(activators[2], f"button:{activators[2]}")
            else:
                mappings[names[source]] = {"activators_hex": activators.hex(),
                                           "activators": decode_activators(activators)}
        try:
            macros = config.macros(layer=layer_id)
        except ProtocolError as exc:
            macros = {"decode_error": str(exc)}
        result["layers"].append({"id": layer_id, "overrides": mappings,
            "macros": macros,
            "trigger_zones": {side: config.trigger_zones(side, layer=layer_id) for side in controls.SIDES},
            "stick_zones": {side: config.stick_zones(side, layer=layer_id) for side in controls.SIDES}})
    result["response"] = {}
    for control in ("stick", "trigger"):
        result["response"][control] = {}
        for side in controls.SIDES:
            try:
                value = config.stick(side) if control == "stick" else config.trigger_curve(side)
            except ProtocolError as exc:
                value = {"decode_error": str(exc)}
            result["response"][control][side] = value
    try:
        result["motion"] = {**config.motion(), "curve": config.motion_curve()}
    except ProtocolError as exc:
        result["motion"] = {"decode_error": str(exc)}
    return result


def inspect_mapping(blob, *, protocol_version=None, rules: BuildRules = APEX) -> Inspection:
    parsed = layout.parse(blob)
    config = MappingConfig(blob)
    decoded = _decode(parsed, config, protocol_version, rules)
    activation = tuple(loader.activation_issues(parsed, decoded, rules))
    predicted = ()
    if rules.measured:
        decoded["effective_long_press_ms"] = rules.long_press_ms
        predicted = tuple(_playback(config, decoded, rules))
    return Inspection(decoded, activation, predicted)


def activation_issues(blob, *, rules: BuildRules = APEX) -> tuple[Issue, ...]:
    parsed = layout.parse(blob)
    decoded = _decode(parsed, MappingConfig(blob), None, rules)
    return tuple(loader.activation_issues(parsed, decoded, rules))


def playback_issues(blob, *, rules: BuildRules) -> tuple[Issue, ...]:
    return inspect_mapping(blob, rules=rules).playback


def _playback(config, decoded, rules):
    yield from playback.zone_issues(config, rules=rules)
    if decoded.get("tilt_stick", {}).get("activation_slots") == []:
        yield Issue("tilt_empty", ("tilt_stick",), (), Handling.REVIEW,
                    "Tilt cannot activate with an empty button list. Choose a button or use firmware default.")
    for layer in decoded["layers"]:
        number = layer["id"]
        macros = layer["macros"] if isinstance(layer["macros"], list) else ()
        for source, binding in layer["overrides"].items():
            if isinstance(binding, dict):
                yield from playback.button_issues(binding["activators"], source=source,
                                                  layer=number, macros=macros, rules=rules)
        for macro in macros:
            yield from playback.macro_issues(macro, layer=number)


def describe(blob, *, protocol_version=None, rules: BuildRules = APEX, count_conflicts=False):
    """Preserve CLI diagnostics without using rendered labels for decisions."""
    report = inspect_mapping(blob, protocol_version=protocol_version, rules=rules)
    result = report.decoded
    if report.activation:
        warnings = [issue.message for issue in report.activation]
        result["activation_warnings"] = warnings if count_conflicts else list(dict.fromkeys(warnings))
    if report.playback:
        result["playback_warnings"] = [issue.message for issue in report.playback]
    return result


def _diagnostic_value(value):
    """Keep the in-memory snapshot identical to its JSON representation."""
    if isinstance(value, dict):
        return {str(key): _diagnostic_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_diagnostic_value(item) for item in value]
    return value


def describe_block(ram_id, data, versions, *, rules: BuildRules):
    """Report what was read without granting authority to write any of it."""
    if ram_id == 5:
        # The stored layout can predate the advertised authoring protocol.
        return _diagnostic_value(describe(data, rules=rules))
    result = inspect_block(ram_id, data, versions)
    if ram_id == 6:
        motors = MotorConfig(data)
        result["decoded_scope"] = "persistent grip and trigger motors"
        result["triggers"] = {}
        for side in SIDES:
            trigger = motors.trigger(side)
            result["triggers"][side] = {"mode": trigger["mode"], "params_hex": trigger["params"].hex()}
    return result
