# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Authoring restrictions shared by commands, incremental drafts and JSON batches."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import Enum

from . import inspection, macros, playback, profile, targets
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
