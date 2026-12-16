# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop route and discard decisions independent of Qt and HID."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from flydigi.domain.devices import Feature


@dataclass(frozen=True)
class Section:
    key: str
    label: str
    icon: str
    page: str
    editor: bool = False
    requires: Feature | None = None


SECTIONS = (
    Section("devices", "Devices", "network-card", "DevicesPage"),
    Section("controller", "Controller", "input-gaming", "ControllerPage", editor=True),
    Section("device", "Device", "preferences-system", "DeviceSettingsPage", editor=True),
    Section("buttons", "Buttons", "input-keyboard", "ButtonsPage", editor=True),
    Section("macros", "Macros", "media-record", "MacrosPage", editor=True),
    Section("sticks", "Sticks", "input-gamepad-symbolic", "SticksPage", editor=True),
    Section("gyro", "Gyro", "gnumeric-object-arrow", "GyroPage", editor=True),
    Section("vibration", "Vibration", "media-playback-start", "VibrationPage", editor=True),
    Section("triggers", "Triggers", "input-gamepad", "TriggersPage", editor=True, requires=Feature.TRIGGERS),
    Section("lighting", "Lighting", "color-management", "LightingPage", editor=True),
    Section("screen", "Screen", "video-display", "ScreenPage", requires=Feature.SCREEN),
    Section("games", "Games", "applications-games", "GamesPage", requires=Feature.GAME_BINDINGS),
    Section("xhaptics", "xHaptics", "audio-volume-high", "XHapticsPage", requires=Feature.XHAPTICS),
    Section("dualsense", "DualSense", "input-gaming-symbolic", "DualSensePage", requires=Feature.DUALSENSE),
    Section("dock", "Dock", "battery-full-charging", "DockPage"),
    Section("setup", "Setup", "configure", "SetupPage"),
)
BY_KEY = {section.key: section for section in SECTIONS}


@dataclass(frozen=True)
class Selection:
    kind: str
    features: frozenset[Feature]

    @property
    def home(self) -> str:
        return "dock" if self.kind == "dock" else "controller"

    def visible(self, section: Section) -> bool:
        key = section.key
        if key in ("devices", "setup"):
            return True
        if self.kind == "dock" or key == "dock":
            return self.kind == key
        return section.requires is None or section.requires in self.features

    def page(self, section: Section) -> str:
        if section.editor and Feature.PROFILE_EDITOR in self.features:
            return "Gpa6Page"
        return section.page

    def next_section(self, current: str, previous_kind: str) -> str:
        if self.kind != previous_kind or current not in BY_KEY or not self.visible(BY_KEY[current]):
            return self.home
        return current


class Intent(str, Enum):
    PAD = "pad"
    RELOAD = "reload"
    SLOT = "slot"
    RESET = "reset"
    RESET_ALL = "reset-all"
    IMPORT = "import"
    RESTORE = "restore"
    GPA6_WRITE = "gpa6-write"
    GPA6_RESTORE = "gpa6-restore"
    FACTORY_RESET = "factory-reset"
    CLOSE = "close"
    TRAY = "tray"


@dataclass(frozen=True)
class Losses:
    profile: bool
    lighting: bool
    staged: bool

    @property
    def needs_confirmation(self) -> bool:
        return self.profile or self.lighting or self.staged

    @property
    def message(self) -> str:
        warnings = []
        if self.profile:
            warnings.append("Unapplied profile edits and any macro draft will be discarded.")
        if self.lighting:
            warnings.append("Unapplied lighting edits will be discarded.")
        if self.staged:
            warnings.append("Switching profiles or letting the controller sleep can discard changes applied only in memory. "
                            "Save them first to keep them.")
        return " ".join(warnings)


@dataclass(frozen=True)
class Draft:
    selector: str
    generation: int
    revision: int
    slot: int
    gpa6_revision: int
    code: str
    profile_dirty: bool
    lighting_dirty: bool
    inactive_dirty: bool
    profile_staged: bool
    lighting_staged: bool
    factory_lighting: bool
    profile_generation: int = 0
    lighting_revision: int = 0
    controller: object | None = None

    def losses(self, intent: Intent) -> Losses:
        if intent == Intent.GPA6_WRITE:
            return Losses(False, False, False)
        leaving = intent in (Intent.PAD, Intent.CLOSE, Intent.TRAY)
        lighting = (leaving or intent in (Intent.RELOAD, Intent.SLOT, Intent.RESET_ALL, Intent.FACTORY_RESET) or
                    (intent == Intent.RESET and self.factory_lighting))
        return Losses(
            profile=self.profile_dirty or (leaving and self.inactive_dirty),
            lighting=lighting and self.lighting_dirty,
            staged=(leaving or intent == Intent.SLOT)
                   and (self.profile_staged or lighting and self.lighting_staged),
        )


@dataclass(frozen=True)
class Gpa6Write:
    """A confirmation can only apply the reviewed editor on its original pad."""
    controller: object
    lighting: bool
    save: bool


@dataclass(frozen=True)
class Review:
    number: int
    draft: Draft
    intent: Intent
    destination: str | int | Gpa6Write
    configure: bool = False

    def matches(self, number: int, draft: Draft) -> bool:
        return self.number == number and self.draft == draft
