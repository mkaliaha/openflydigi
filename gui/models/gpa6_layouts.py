# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Firmware layout rules used when editing the shared XMUL draft."""
from __future__ import annotations

from flydigi.application import vader5_edit
from flydigi.codecs.gpa6 import actions, blocks, migration
from flydigi.codecs.gpa6.profiles import ProfileConfig
from flydigi.domain import vader5

from .apex6_haptics import Apex6HapticsModel
from .gpa6_target import BUTTON_LABELS


class ApexLayout:
    sources = None
    labels = BUTTON_LABELS
    haptics = Apex6HapticsModel
    allow_disable = True
    thaw = staticmethod(ProfileConfig.thaw)

    @staticmethod
    def supports_features(package):
        return blocks.supports_mapping_features(package.source["format_versions"][1])

    @staticmethod
    def feature_config(package):
        return migration.mapping_feature_config(
            package.mapping.blob, package.source["format_versions"][1], package.cfg_id)

    @staticmethod
    def checked_mapping(package, mapping, stored):
        if stored is not None:
            migration.restore_draft_layout(mapping, stored.mapping)
        package.mapping = mapping
        return package, ""


class VaderLayout:
    sources = {key: BUTTON_LABELS[key] for key in actions.BUTTONS}
    sources.update(m5="M5", m6="M6")
    labels = {**BUTTON_LABELS, **sources}
    haptics = None
    allow_disable = False
    thaw = staticmethod(vader5.Config.thaw)

    @staticmethod
    def supports_features(package):
        return True

    @staticmethod
    def feature_config(package):
        config = package.copy()
        config.upgrade_mapping()
        return config.mapping

    @classmethod
    def checked_mapping(cls, package, mapping, stored):
        candidate = package.copy()
        candidate.mapping = mapping
        # A profile with several incompatible sections must be repairable one
        # side/layer at a time. Never send or export an edited old layout.
        conflicts = migration.zone_migration_conflicts(package.mapping)
        if conflicts:
            remaining = migration.zone_migration_conflicts(mapping)
            if remaining and remaining < conflicts:
                locations = sorted({f"{side} {control} ({'Shift ' + str(layer) if layer else 'base'})"
                                    for control, side, layer, _ in remaining})
                advice = ("Clear the zones or reset the response curve for "
                          if all(reason == "curve" for *_, reason in remaining) else "Clear the zones for ")
                return candidate, advice + ", ".join(locations) + " before applying."
        candidate.upgrade_mapping()
        try:
            vader5.validate(candidate)
        except vader5.MappingRefused as exc:
            # A factory layout can have several overrides that won't load
            # together on 1.10. Permit progress one edit at a time, locally.
            # This includes Update macro. Device writes still need a valid map.
            if not conflicts and not exc.is_partial_repair(cls.feature_config(package)):
                raise
            if exc.shortcut_buttons:
                return candidate, ("Before applying, open Buttons and reset or remap "
                                   + ", ".join(exc.shortcut_buttons) + " on the base layer.")
            return candidate, str(exc)
        vader5_edit.keep_original_layout(candidate, stored)
        return candidate, ""
