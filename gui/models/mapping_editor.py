# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Public contracts used by the shared Apex and Vader mapping editors."""
from __future__ import annotations

from typing import Any, Mapping, Protocol

from flydigi.codecs.gpa6.profile import MappingConfig


class MappingDraft(Protocol):
    mapping: MappingConfig
    source: dict[str, Any]


class MappingEditor(Protocol):
    @property
    def generation(self) -> int: ...

    @property
    def buttonLabels(self) -> Mapping[str, str]: ...

    @property
    def nativeConfig(self) -> MappingDraft | None: ...

    @property
    def mappingFeaturesAvailable(self) -> bool: ...

    def mappingFeatureConfig(self) -> MappingConfig: ...
    def setNativeMapping(self, config: MappingConfig) -> None: ...
    def markChanged(self) -> None: ...


class TargetEditor(Protocol):
    """One current button action, analog zone or macro step."""

    @property
    def layer(self) -> int: ...

    @property
    def editable(self) -> bool: ...

    def target_entry(self) -> dict[str, Any] | None: ...
    def target_context(self) -> dict[str, Any]: ...
    def change_target_entry(self, **changes: Any) -> None: ...
    def reject_target(self, message: str) -> None: ...
