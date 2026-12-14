# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop route and discard decisions independent of Qt and HID."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping


@dataclass(frozen=True)
class Section:
    key: str
    label: str
    icon: str
    page: str
    # Native mapping features use the same editors in either profile shell.
    feature: str = ""
    vader_page: str = ""


SECTIONS = (
    Section("devices", "Devices", "network-card", "DevicesPage"),
    Section("controller", "Controller", "input-gaming", "ControllerPage", vader_page="VaderController"),
    Section("device", "Device", "preferences-system", "DeviceSettingsPage", vader_page="VaderSettings"),
    Section("buttons", "Buttons", "input-keyboard", "ButtonsPage", "Apex6ButtonsEditor"),
    Section("macros", "Macros", "media-record", "MacrosPage", "Apex6MacrosEditor"),
    Section("sticks", "Sticks", "input-gamepad-symbolic", "SticksPage", "NativeSticks"),
    Section("gyro", "Gyro", "gnumeric-object-arrow", "GyroPage", "NativeGyro"),
    Section("vibration", "Vibration", "media-playback-start", "VibrationPage", vader_page="VaderVibration"),
    Section("triggers", "Triggers", "input-gamepad", "TriggersPage", "Apex6AnalogEditor"),
    Section("lighting", "Lighting", "color-management", "LightingPage", vader_page="VaderLighting"),
    Section("screen", "Screen", "video-display", "ScreenPage"),
    Section("games", "Games", "applications-games", "GamesPage"),
    Section("xhaptics", "xHaptics", "audio-volume-high", "XHapticsPage"),
    Section("dualsense", "DualSense", "input-gaming-symbolic", "DualSensePage"),
    Section("dock", "Dock", "battery-full-charging", "DockPage"),
    Section("setup", "Setup", "configure", "SetupPage"),
)
BY_KEY = {section.key: section for section in SECTIONS}


@dataclass(frozen=True)
class Selection:
    kind: str
    code: str
    vader: bool
    capabilities: Mapping[str, object]
    panel: bool
    playing: bool

    @property
    def home(self) -> str:
        return "dock" if self.kind == "dock" else "controller"

    def visible(self, section: Section) -> bool:
        key = section.key
        if key in ("devices", "setup"):
            return True
        if self.kind == "dock" or key == "dock":
            return self.kind == key
        if self.vader:
            return bool(section.feature or section.vader_page)
        cap = self.capabilities
        if key == "screen":
            return self.panel if self.code == "k6" else bool(cap.get("screen"))
        if key == "xhaptics":
            return self.code == "k6" and bool(self.playing or cap.get("trigger_haptic") or cap.get("haptic_grip"))
        if key == "dualsense":
            return bool(cap.get("dualsense_relay"))
        if key == "games":
            return self.code != "k6" and bool(cap.get("adaptive_triggers"))
        if key == "triggers":
            return self.code == "k6" or bool(cap.get("trigger_travel") or cap.get("adaptive_triggers"))
        return True

    def page(self, section: Section) -> str:
        if self.vader and (section.feature or section.vader_page):
            return "Vader5Page"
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
    NATIVE_WRITE = "native-write"
    VADER_RESTORE = "vader-restore"
    VADER_RELOAD = "vader-reload"
    VADER_SLOT = "vader-slot"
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
    vader_revision: int
    code: str
    profile_dirty: bool
    lighting_dirty: bool
    vader_dirty: bool
    profile_staged: bool
    lighting_staged: bool
    factory_lighting: bool
    profile_generation: int = 0
    lighting_revision: int = 0

    def losses(self, intent: Intent) -> Losses:
        if intent == Intent.NATIVE_WRITE:
            return Losses(False, False, False)
        leaving = intent in (Intent.PAD, Intent.CLOSE, Intent.TRAY)
        vader = intent in (Intent.VADER_RELOAD, Intent.VADER_SLOT, Intent.VADER_RESTORE)
        lighting = (leaving or intent in (Intent.RELOAD, Intent.SLOT, Intent.RESET_ALL) or
                    (intent == Intent.RESET and self.factory_lighting))
        return Losses(
            profile=((leaving or vader) and self.vader_dirty) or (not vader and self.profile_dirty),
            lighting=lighting and self.lighting_dirty,
            staged=(leaving or intent == Intent.SLOT)
                   and (self.profile_staged or lighting and self.lighting_staged),
        )


@dataclass(frozen=True)
class NativeWrite:
    """A confirmation can only apply the reviewed editor on its original pad."""
    vader: bool
    lighting: bool
    save: bool


@dataclass(frozen=True)
class Review:
    number: int
    draft: Draft
    intent: Intent
    destination: str | int | NativeWrite
    configure: bool = False

    def matches(self, number: int, draft: Draft) -> bool:
        return self.number == number and self.draft == draft
