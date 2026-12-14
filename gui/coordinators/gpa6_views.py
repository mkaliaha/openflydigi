# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compose native pages with the capabilities of their original owner."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping


@dataclass(frozen=True)
class NativeView:
    selected: Callable[[], bool]
    editable: Callable[[], bool]
    busy: Callable[[], bool]
    restoring: Callable[[], bool]
    message: Callable[[], str]
    components: Mapping[str, tuple[str, Mapping[str, object]]]
    restricted: bool = False
    restore: Callable[[int], None] | None = None
    warning: str = ""

    def component(self, key):
        return self.components[key][0] if key in self.components else ""

    def arguments(self, key):
        return dict(self.components[key][1]) if key in self.components else {}


def features(controller, settings, lights, guidance):
    profile = controller.profile
    return {
        "controller": ("Gpa6Slots", dict(controller=controller)),
        "device": ("Gpa6Settings", dict(editor=settings, mappingGuidance=guidance)),
        "lighting": ("LightingEditorCard", dict(lights=lights)),
        "buttons": ("Gpa6ButtonsEditor", dict(editor=profile.buttons)),
        "macros": ("Gpa6MacrosEditor", dict(editor=profile.macros)),
        "sticks": ("NativeSticks", dict(editor=profile.sticks, motion=profile.mouse)),
        "gyro": ("NativeGyro", dict(editor=profile.gyro, motion=profile.tilt)),
        "triggers": ("Gpa6Triggers", dict(editor=profile.triggers, controller=controller)),
        "record": ("Gpa6LiveControls", dict(controller=controller, action="record")),
        "vibrationTest": ("Gpa6LiveControls", dict(controller=controller, action="vibration")),
    }


def bind_native_views(app):
    """Only these bindings know the concrete library and actuator editors."""
    profile, lights, pad = app.profile, app.lighting, app.vader5
    apex = features(profile.native, app.settings.nativeSettings, lights,
                    "Press Turbo with a button to toggle rapid fire. "
                    "On Apex 6 Pro, hold M1, add Turbo and the desired button, "
                    "then hold all three for 1.5 seconds to remap M1. "
                    "Hold M1 and Turbo alone to clear it. Record sequences on the Macros page.")
    apex["triggerScenes"] = ("Apex6TriggerScenesEditor", dict(editor=profile.nativeHaptics))
    apex["vibration"] = ("Apex6VibrationEditor", dict(editor=profile.nativeHaptics))
    profile.native.present(NativeView(
        selected=lambda: (app.devices.currentCode or profile.modelCode) == "k6" and not app.devices.currentIsDock,
        editable=lambda: profile.apex6 and not profile.reloadRequired and not app.switchingPad,
        busy=lambda: profile.writing or lights.writing or profile.refreshing,
        restoring=lambda: app.apexLibrary.restoring,
        message=lambda: "",
        components=apex,
    ))
    app.apexLibrary.changed.connect(profile.native.changed)
    profile.loadedChanged.connect(profile.native.changed)
    app.padSelectionChanged.connect(profile.native.changed)
    profile.keysChanged.connect(profile.native.changed)

    rotary = features(pad.native, pad.nativeSettings, pad.nativeLighting,
                      "For a local remap, hold Turbo, the extra button and the target together. "
                      "Omitting the target can prevent the profile from loading.")
    rotary["vibration"] = ("VaderVibration", dict(pad=pad))
    rotary["backups"] = ("VaderBackups", dict(pad=pad, controller=pad.native))
    pad.native.present(NativeView(
        selected=lambda: app.devices.currentVader5Gpa6,
        restricted=True,
        restore=pad.restore,
        editable=lambda: pad.editable,
        busy=lambda: pad.busy or pad.writing,
        restoring=lambda: bool(pad.restoreInfo),
        message=lambda: pad.message,
        components=rotary,
        warning="Experimental GPA6 support for firmware 7.2.2.8. Tested in emulation only. "
                "Back up before editing. Apply can persist and a matching read-back does not guarantee playback.",
    ))
    app.devices.currentChanged.connect(pad.native.changed)
    return profile.native, pad.native
