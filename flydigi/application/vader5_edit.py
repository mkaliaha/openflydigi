# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Stage a set of Vader 5 Pro GPA6 edits on an independent, validated copy."""
from __future__ import annotations

from typing import Any

from ..codecs.gpa6 import migration, rules
from ..domain import vader5
from .gpa6_edit import edit_draft


def adjust_strength(config: vader5.Config, baseline: vader5.Config, target: str, level: int) -> vader5.Config:
    """Scale from the confirmed curves, independent of the path taken by the slider."""
    original = baseline.vibration(target)
    result = config.copy()
    if target == "grips":
        for side in original["sides"]:
            result.mapping.reset_vibration_curve("grip", side, baseline.mapping)
        # Moving the paired slider enables both grips, even on a return to
        # the starting level. Keep their distinct curves at that level.
        if level == original["level"]:
            result.set_vibration(target, enabled=True)
        else:
            result.set_vibration(target, level=level)
    else:
        result.mapping.reset_vibration_curve("trigger", target, baseline.mapping)
        curve = original["curve"]
        # An all-zero curve displays as 1. Explicitly choosing 1 repairs it.
        if level != original["level"] or not any(y for _, y in (curve["start"], *curve["points"], curve["end"])):
            result.set_vibration(target, level=level)
    keep_original_layout(result, baseline)
    vader5.check_compatible(config, result)
    return result


def keep_original_layout(result: vader5.Config, baseline: vader5.Config) -> None:
    """Undo a migration when the entire mapping has returned to its original contents."""
    migration.restore_draft_layout(result.mapping, baseline.mapping, rules=rules.from_info(baseline.source))


def edited(config: vader5.Config, changes: dict[str, Any]) -> vader5.Config:
    """Prepare every domain before any device I/O. See docs/reference/vader5-cli.md."""
    result = config.copy()
    edit_draft(result, config.mapping, changes, set_setting=result.set_setting, set_vibration=result.set_vibration)
    vader5.check_compatible(config, result)
    return result
