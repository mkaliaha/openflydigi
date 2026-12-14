# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Loader acceptance independent of structural validity and predicted playback."""
from . import macros as macro_codec, targets
from .actions import ACTIVATORS, BUTTONS, MAX_TURBO_110, ONBOARD_OUTPUTS, decode_activators
from .issues import Handling, Issue, freeze
from .layout import legacy_extension_error
from .rules import Loader


def activation_issues(parsed, decoded, rules):
    """Report every occurrence. A4 and readback can succeed despite these errors."""
    modern = decoded["version"] == "1.10"
    if not modern:
        if rules.loader is Loader.VADER and (error := legacy_extension_error(parsed.extensions)):
            kinds = tuple(k for k, _, _ in parsed.extensions if k in (33, 34, 35))
            yield Issue("legacy_extension", ("extensions",), kinds, Handling.BLOCK, error)
        if not targets.has_restrictions(rules.loader):
            return
    layers = {layer.number for layer in parsed.layers}
    sources = {value: key for key, value in BUTTONS.items()}
    for record, layer in zip(parsed.layers, decoded["layers"]):
        number = record.number
        macros = layer["macros"]
        macro_ids = {macro["macro_id"] for macro in macros} if isinstance(macros, list) else set()
        for entry in record.entries:
            source = sources[entry.source]
            label = f"Layer {number} {source}"
            if modern and not entry.actions:
                yield Issue("empty_override", ("binding", number, source), (), Handling.BLOCK,
                            f"{label} has an empty override")
            for index, action in enumerate(decode_activators(entry.actions)):
                where = ("binding", number, source, index)
                if modern and action["type"] not in ACTIVATORS:
                    yield Issue("unknown_activator", where, (freeze(action),), Handling.BLOCK,
                                f"{label} has an unknown activator")
                yield from _target(where, label, action["target"], layers, macro_ids, rules, modern)
        if isinstance(macros, list):
            for macro in macros:
                label = f"Layer {number} macro {macro['macro_id']}"
                for index, step in enumerate(macro["steps"]):
                    where = ("macro", number, macro["macro_id"], index)
                    if type(step["event"]) is not int:
                        if modern:
                            yield Issue("unknown_macro_event", where, (freeze(step),), Handling.BLOCK,
                                        f"{label} uses an unknown action target")
                        # Do not validate opaque events as new macro steps. A
                        # decoded target still has its own model restrictions.
                        target = step.get("target")
                        if target is not None:
                            yield from _target(where, label, target, layers, macro_ids, rules, modern=False)
                        continue
                    target = macro_codec.step_target(step)
                    if isinstance(target, str):
                        target = {"type": "btn_gamepad", "id": target}
                    yield from _target(where, label, target, layers, macro_ids, rules, modern)
        elif modern:
            yield Issue("unreadable_macros", ("macros", number), (), Handling.BLOCK,
                        f"Layer {number} has unreadable macros")
        for control in ("trigger", "stick"):
            for side, section in layer[f"{control}_zones"].items():
                zones = section if control == "trigger" else (section["zones"] if section else ())
                for index, zone in enumerate(zones):
                    where = ("zone", number, side, control, index)
                    yield from _target(where, f"Layer {number} {side} {control}", zone["target"],
                                       layers, macro_ids, rules, modern)


def _target(where, label, target, layers, macro_ids, rules, modern):
    def refusal(code, explanation):
        return Issue(code, where, (freeze(target),), Handling.BLOCK, f"{label} {explanation}")

    kind = target["type"]
    spec = targets.CATALOG.get(kind)
    if spec and not spec.available(rules.loader):
        yield refusal(targets.UNSUPPORTED, f"uses {kind}, unavailable on {rules.loader.value}")
        return
    if not modern:
        return
    if kind in ("btn_gamepad", "turbo_gamepad"):
        output = target.get("id", target.get("button_id"))
        disabled = rules.accepts_disabled_button and output == "none" and kind == "btn_gamepad"
        if output not in ONBOARD_OUTPUTS and not disabled:
            yield refusal("unsupported_output", f"uses unsupported onboard output {output}")
        if kind == "turbo_gamepad" and not 1 <= target["turbo_interval_10ms"] <= MAX_TURBO_110:
            yield refusal("turbo_interval", "has an invalid turbo interval")
    elif kind == "btn_keyboard" and target["key_id"] == 255 and not target["modifier"]:
        yield refusal("reserved_keyboard", "uses keyboard usage 255 without a modifier")
    elif kind == "btn_mouse" and target["mouse_id"] > 7:
        yield refusal("unsupported_mouse", f"uses unsupported mouse button {target['mouse_id']}")
    elif kind in ("layer_hold", "layer_toggle") and target["layer_id"] not in layers:
        yield refusal("missing_layer", "references a missing layer")
    elif kind == "macro" and target["macro_id"] not in macro_ids:
        yield refusal("missing_macro", "references a missing macro")
    elif kind == "unknown":
        yield refusal("unknown_target", "uses an unknown action target")
