# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Prepare incremental GPA6 edits without authorizing any device operation.

An interactive draft may carry an unfinished repair. Every device write and
export still requires independent validation of the complete result.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence, Union

from ..codecs.gpa6 import blocks, edits, inspection, migration, rules, wire
from ..codecs.gpa6.feedback import HapticConfig
from ..codecs.gpa6.profile import MappingConfig
from ..codecs.gpa6.profiles import ProfileConfig
from ..domain import vader5
from ..domain.gpa6_profile import Snapshot
from ..domain.sessions import EditSession, Observation, Recovery

Draft = Union[ProfileConfig, vader5.Config]


@dataclass(frozen=True)
class Repair:
    """Remaining obstacles after a strictly smaller set of loader conflicts."""
    zones: tuple[tuple[str, str, int, str], ...] = ()
    buttons: tuple[str, ...] = ()
    detail: str = ""


class ProfileSession(EditSession):
    """Expose the editable domains and the qualified status comparison to a client."""

    @property
    def can_commit(self) -> bool:
        return self.recovery is Recovery.NORMAL

    def received_slot(self, raw: int, value: object) -> int | None:
        if not isinstance(value, Snapshot) or value.slot != raw or self.uid and value.uid != self.uid:
            return None
        return value.slot

    @property
    def profile_dirty(self) -> bool:
        return self.child_dirty or not self.dirty_domains.isdisjoint((5, 6))

    @property
    def lighting_dirty(self) -> bool:
        return 4 in self.dirty_domains

    def observe(self, state: Sequence[int]) -> Observation:
        if not isinstance(self.baseline, Snapshot):
            return Observation.IGNORE
        build = rules.from_info(self.baseline.source())
        return self.observe_gpa6(state, mapping_crc=build.verify_mapping_crc, global_crc=build.verify_global_crc)


def edit_policy(draft: Draft | None) -> edits.EditPolicy:
    build = rules.from_info(draft.source) if draft is not None else rules.APEX
    return edits.EditPolicy(build, edits.Mode.DRAFT)


def supports_features(draft: Draft) -> bool:
    return blocks.supports_mapping_features(draft.source["format_versions"][1])


def feature_config(draft: Draft) -> MappingConfig:
    """Begin an edit needing the advertised writable layout, including old factory RAM."""
    version = draft.source["format_versions"][1]
    return migration.mapping_feature_config(draft.mapping.blob, version, draft.cfg_id,
                                            build=rules.from_info(draft.source))


def analog_config(draft: Draft) -> MappingConfig:
    """Repair conflicting sections in their own layout before attempting migration."""
    if supports_features(draft) and not migration.zone_migration_conflicts(draft.mapping):
        return feature_config(draft)
    return draft.mapping.copy()


def checked_mapping(draft: Draft, mapping: MappingConfig, baseline: Draft | None) -> tuple[Draft, Repair | None]:
    """Try one proposed mapping on a private copy, retaining exact undo bytes."""
    candidate = draft.copy()
    candidate.mapping = mapping.copy()
    build = rules.from_info(draft.source)
    # A plain trigger-mode edit can leave an older factory mapping untouched.
    # Convert actual mapping changes at edit time so both clients review the
    # layout the writer will send. Undo still compares with the original RAM.
    if baseline is not None and candidate.mapping.blob == baseline.mapping.blob:
        return candidate, None
    modern = supports_features(draft)
    if modern:
        prior = migration.zone_migration_conflicts(draft.mapping)
        if prior:
            left = migration.zone_migration_conflicts(candidate.mapping)
            # A retained layout may still be edited in place while the
            # same curve is being repaired. Never submit the unfinished draft.
            if left and (left < prior or build.edit_layout is None and left == prior):
                return candidate, Repair(zones=tuple(sorted(left)))
        candidate.upgrade_mapping()
        try:
            candidate.validate()
        except vader5.MappingRefused as refusal:
            # Clearing the final zone conflict can reveal a different set of
            # activation issues. Subsequent edits must strictly improve it.
            if not prior and not refusal.is_partial_repair(feature_config(draft)):
                raise
            return candidate, Repair(buttons=tuple(refusal.shortcut_buttons), detail=str(refusal))
    if baseline is not None:
        restore_layout(candidate, baseline)
    if modern and build.edit_layout is None:
        # An older profile can contain an extra button bound to itself.
        # Let the user repair it before submitting the converted layout.
        issues = inspection.activation_issues(candidate.mapping.blob, rules=build)
        if issues:
            return candidate, Repair(detail=", ".join(dict.fromkeys(issue.message for issue in issues)))
    return candidate, None


def motion(draft: Draft) -> dict:
    if not draft.source["features_raw"] & (1 << wire.FEATURES.index("imu")):
        raise wire.ProtocolError("This controller does not report a gyro.")
    return draft.mapping.motion()


def restore_layout(draft: Draft, baseline: Draft) -> None:
    """Recover the exact captured layout when the last mapping change is undone."""
    migration.restore_draft_layout(draft.mapping, baseline.mapping, rules=rules.from_info(baseline.source))


def require_trigger_edit(config: HapticConfig, side: str) -> None:
    if config.triggers is rules.Triggers.UNAVAILABLE:
        raise wire.ProtocolError("This controller does not report trigger haptics.")
    if not config.motors.trigger_restorable(side):
        raise wire.ProtocolError("The stored motor settings cannot be edited or restored exactly. They are kept unchanged.")


def zero_strength(vibration: dict) -> bool:
    curve = vibration.get("curve")
    return curve is not None and not any(y for _, y in (curve["start"], *curve["points"], curve["end"]))


def edit_vibration(config: HapticConfig, baseline: Draft, target: str, *,
                   enabled: bool | None = None, level: int | None = None) -> None:
    """Apply one control gesture to a private feedback view before staging XMUL and motors together."""
    if config.triggers is rules.Triggers.VIBRATION:
        # Rotary firmware retains independent curves and accepts two binding
        # records. Undo must preserve the exact bytes, including absent curves.
        if level is not None:
            original = baseline.vibration(target)
            if target == "grips":
                for side in original["sides"]:
                    config.mapping.reset_vibration_curve("grip", side, baseline.mapping)
                if level == original["level"]:
                    enabled, level = True, None
            else:
                config.mapping.reset_vibration_curve("trigger", target, baseline.mapping)
                if level == original["level"] and not zero_strength(original):
                    level = None
        if enabled and target != "grips":
            prior = baseline.motors.trigger(target)
            if prior["mode"] == 2:
                config.motors.set_trigger(target, 2, prior["params"])
    config.set_vibration(target, enabled=enabled, level=level)
