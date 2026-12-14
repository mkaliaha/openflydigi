# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compose GPA6 pages with the capabilities of their original owner."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping


@dataclass(frozen=True)
class Gpa6View:
    selected: Callable[[], bool]
    editable: Callable[[], bool]
    busy: Callable[[], bool]
    restoring: Callable[[], bool]
    message: Callable[[], str]
    components: Mapping[str, tuple[str, Mapping[str, object]]]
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
        "sticks": ("Gpa6Sticks", dict(editor=profile.sticks, motion=profile.mouse)),
        "gyro": ("Gpa6Gyro", dict(editor=profile.gyro, motion=profile.tilt)),
        "triggers": ("Gpa6Triggers", dict(editor=profile.triggers, controller=controller)),
        "record": ("Gpa6LiveControls", dict(controller=controller, action="record")),
        "vibrationTest": ("Gpa6LiveControls", dict(controller=controller, action="vibration")),
    }


def bind_gpa6_views(app):
    """Only these bindings know the concrete library and actuator editors."""
    profile, lights, pad = app.profile, app.lighting, app.vader5
    apex = features(profile.gpa6Controller, app.settings.gpa6Settings, lights,
                    "Press Turbo with a button to toggle rapid fire. "
                    "On Apex 6 Pro, hold M1, add Turbo and the desired button, "
                    "then hold all three for 1.5 seconds to remap M1. "
                    "Hold M1 and Turbo alone to clear it. Record sequences on the Macros page.")
    apex["triggerScenes"] = ("Apex6TriggerScenesEditor", dict(editor=profile.gpa6Haptics))
    apex["vibration"] = ("Apex6VibrationEditor", dict(editor=profile.gpa6Haptics))
    profile.gpa6Controller.present(Gpa6View(
        selected=lambda: not app.devices.currentIsDock and (
            app.devices.current_driver is profile.gpa6Controller.driver if app.devices.currentCode else profile.activeController is not None),
        editable=lambda: profile.activeController is not None and not app.switchingPad,
        busy=lambda: profile.writing or lights.writing or profile.refreshing,
        restoring=lambda: app.apexLibrary.restoring,
        message=lambda: "",
        components=apex,
    ))
    app.apexLibrary.changed.connect(profile.gpa6Controller.changed)
    profile.loadedChanged.connect(profile.gpa6Controller.changed)
    app.padSelectionChanged.connect(profile.gpa6Controller.changed)
    profile.keysChanged.connect(profile.gpa6Controller.changed)

    rotary = features(pad.gpa6Controller, pad.gpa6Settings, pad.gpa6Lighting,
                      "For a local remap, hold Turbo, the extra button and the target together. "
                      "Omitting the target can prevent the profile from loading.")
    rotary["vibration"] = ("VaderVibration", dict(pad=pad))
    rotary["backups"] = ("VaderBackups", dict(pad=pad, controller=pad.gpa6Controller))
    pad.gpa6Controller.present(Gpa6View(
        selected=lambda: app.devices.current_driver is pad.gpa6Controller.driver,
        restore=pad.restore,
        editable=lambda: pad.draftAvailable,
        busy=lambda: pad.busy or pad.writing,
        restoring=lambda: bool(pad.restoreInfo),
        message=lambda: pad.message,
        components=rotary,
        warning="Experimental GPA6 support for firmware 7.2.2.8. Tested in emulation only. "
                "Back up before editing. Apply can persist and a matching read-back does not guarantee playback.",
    ))
    app.devices.currentChanged.connect(pad.gpa6Controller.changed)
    return profile.gpa6Controller, pad.gpa6Controller
