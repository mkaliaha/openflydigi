# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Authoring restrictions shared by commands, incremental drafts and JSON batches."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import Enum

from ...domain import controls
from . import actions, inspection, macros, playback, profile, targets
from .rules import BuildRules


class Mode(Enum):
    DRAFT = "interactive draft"
    COMMAND = "single command"
    BATCH = "complete change document"


@dataclass(frozen=True)
class EditPolicy:
    """An edit may repair an imported mapping that cannot yet be activated.

    This policy checks newly authored fields. The loader independently
    decides whether the resulting complete profile can be written.
    """
    rules: BuildRules
    mode: Mode

    def target_types(self, *, macro=False, zone=False, v110=False):
        """Selectable outputs in editor order. Imported targets remain decodable."""
        names = macros.TARGET_TYPES if macro else targets.CATALOG
        return [name for name in names if targets.CATALOG[name].available(self.rules.loader)
                and (not zone or not v110 or targets.CATALOG[name].v110_zone)]

    def new_target(self, name, entry, *, layer, context):
        """Create a usable encoded target or preserve values when changing sides."""
        spec = targets.CATALOG.get(name)
        if spec is None or not spec.available(self.rules.loader):
            raise ValueError(f"Unsupported action on {self.rules.loader.value}")
        target = {"type": name, **{field: max(0, low) for field, low, _ in spec.fields}}
        if name == "btn_keyboard" and self.rules.measured:
            target["key_id"] = 4  # HID usage A, instead of an empty keystroke.
        if name in ("simulate_linear_left", "simulate_linear_right"):
            # Match the recorder's trigger Press and Release. Zero cancels
            # physical pressure while a button or zone is active.
            if entry.get("event") != controls.MACRO_RELEASE:
                target["linear_value"] = 255
        if name in ("layer_hold", "layer_toggle"):
            layers = context["layers"]
            if self.rules.measured and layer:
                raise ValueError("Shift actions only work on the Base layer.")
            if self.rules.measured and not any(layers):
                raise ValueError("Create a Shift layer before assigning it to a button.")
            target["layer_id"] = next((i for i in layers if i != layer), layer)
        if name == "macro":
            if not context["macros"]:
                raise ValueError("This layer has no macros to bind.")
            target["macro_id"] = context["macros"][0]["macro_id"]
        previous = entry.get("target", {})
        if previous.keys() == target.keys():
            target = dict(previous, type=name)
        return actions.decode_target(actions.encode_target(target))

    def target_fields(self, target, *, v110):
        """Raw field limits, narrowed by layout and the other fields in the record."""
        spec = targets.CATALOG.get(target["type"])
        if spec is None:
            return ()
        fields = []
        for field, low, high in spec.fields:
            if field == "turbo_interval_10ms" and v110:
                high = actions.MAX_TURBO_110
            elif field == "key_id" and not target["modifier"]:
                if v110:
                    high = 254
                if self.rules.measured:
                    low = 1
            elif field == "modifier" and ((v110 and target["key_id"] == 255)
                                           or (self.rules.measured and target["key_id"] == 0)):
                low = 1
            fields.append((field, low, high))
        return tuple(fields)

    def target_choices(self, field, context, *, v110):
        if field in ("id", "button_id"):
            outputs = actions.ONBOARD_OUTPUTS if v110 else tuple(actions.BUTTONS)
            if self.rules.accepts_disabled_button and (not v110 or field == "id"):
                return (*outputs, "none")
            return outputs
        if field == "consumer_id" and self.rules.measured:
            return targets.CONSUMER_IDS
        if field == "layer_id":
            return tuple(i for i in context["layers"] if i or not self.rules.measured)
        if field == "macro_id":
            return tuple(m["macro_id"] for m in context["macros"])
        return ()

    @staticmethod
    def without_activator(entries, index, *, v110):
        """A zero-action override prevents a 1.10 profile from loading."""
        remaining = entries[:index] + entries[index + 1:]
        return remaining if remaining or not v110 else None

    def zone_start_limits(self, control, curve, stop):
        if not self.rules.measured:
            return 0, 255
        if control == "trigger":
            _, _, descending_stop = playback.trigger_zone_limits(curve, rules=self.rules)
            if stop > descending_stop:
                return playback.MIN_TRIGGER_START, playback.MAX_ZONE_START
        return 0, playback.MAX_ZONE_START

    def trigger_range(self, curve, *, repair=None):
        """Find a repeatable trigger range, optionally moving away from a stored one.

        A repair is useful when neither endpoint can be edited in isolation.
        For a usable zone, offer a move across the resting output if possible.
        """
        def reachable(start, stop, *, repeat=False):
            return start < stop and not playback.zone_playback_warning(
                "trigger", {"start": start, "stop": stop}, curve=curve, rules=self.rules, advice=repeat)

        low, high, descending = playback.trigger_zone_limits(curve, rules=self.rules)
        rising = (low, high, 255)
        falling = (playback.MIN_TRIGGER_START, descending - 1, descending)
        candidates = [rising, falling]
        if repair and reachable(repair["start"], repair["stop"]):
            candidates.remove(falling if repair["stop"] <= descending else rising)

        for minimum, maximum, stop in candidates:
            if minimum > maximum:
                continue
            preferred = max(minimum, min(64, maximum))
            starts = (minimum,) if repair or preferred == minimum else (preferred, minimum)
            for start in starts:
                if reachable(start, stop, repeat=True):
                    if repair and (reachable(start, repair["stop"]) or reachable(repair["start"], stop)):
                        return 0, 0
                    return start, stop
        return 0, 0

    def new_zone(self, control, curve):
        zone = dict(start=64, stop=255, target={"type": "btn_gamepad", "id": "a"})
        if control == "stick":
            zone["dir"] = "up"
        elif self.rules.measured:
            start, stop = self.trigger_range(curve)
            if start:
                zone.update(start=start, stop=stop)
        return zone

    def _check_model(self, config, previous):
        """Permit existing incompatible rows while a draft is repaired."""
        if not targets.has_restrictions(self.rules.loader):
            return

        def unsupported(mapping):
            return (issue for issue in inspection.activation_issues(mapping.blob, rules=self.rules)
                    if issue.code == targets.UNSUPPORTED)

        existing = Counter(issue.repair_identity for issue in unsupported(previous))
        for issue in unsupported(config):
            if existing[issue.repair_identity] == 0:
                raise ValueError(issue.message)
            existing[issue.repair_identity] -= 1

    def check_timing(self, long_ms):
        if long_ms is not None and self.rules.long_press_ms is not None:
            raise ValueError(f"This firmware fixes long press at {self.rules.long_press_ms} ms.")

    def set_timing(self, config, *, long_ms=None, double_ms=None):
        self.check_timing(long_ms)
        config.blob[:] = profile.timing(config.blob, long_ms=long_ms, double_ms=double_ms)

    def set_macro(self, config, macro_id, **changes):
        candidate = config.copy()
        candidate.set_macro(macro_id, rules=self.rules, **changes)
        self._check_model(candidate, config)
        config.blob[:] = candidate.blob

    def set_activators(self, config, source, activators, *, layer=0):
        """Check canonical decoded actions. A refusal leaves the draft unchanged."""
        previous = config.activators(source, layer=layer)
        candidate = config.copy()
        candidate.set_activators(source, activators, layer=layer)
        self._check_model(candidate, config)
        if self.rules.measured:
            actions = candidate.activators(source, layer=layer)
            error = playback.button_edit_error(actions, previous=previous, layer=layer)
            if error:
                if self.mode is Mode.BATCH:
                    raise ValueError(f"Layer {layer} {source.upper()}. {error}")
                raise ValueError(error)
        config.blob[:] = candidate.blob

    def apply_analog(self, config, change, *, previous):
        """Validate a draft immediately. Batch edits validate after all curve and zone changes."""
        candidate = config.copy()
        change(candidate)
        if self.mode is not Mode.BATCH:
            self.validate_zones(candidate, previous=previous)
        config.blob[:] = candidate.blob

    def validate_zones(self, config, *, previous):
        self._check_model(config, previous)
        issue = next(playback.zone_issues(config, previous=previous, rules=self.rules), None)
        if issue is not None:
            raise ValueError(issue.message)
