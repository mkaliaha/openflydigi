# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Physical button labels and repair guidance for GPA6 profiles."""
from __future__ import annotations

from flydigi.application.gpa6_draft import Repair
from flydigi.codecs.gpa6 import actions
from flydigi.domain.devices import Driver

from .gpa6_target import BUTTON_LABELS


def repair_message(problem: Repair | None) -> str:
    if problem is None:
        return ""
    if problem.zones:
        locations = sorted({f"{side} {control} ({'Shift ' + str(layer) if layer else 'base'})"
                            for control, side, layer, _ in problem.zones})
        advice = ("Clear the zones or reset the response curve for "
                  if all(reason == "curve" for *_, reason in problem.zones) else "Clear the zones for ")
        return advice + ", ".join(locations) + " before applying."
    if problem.buttons:
        return ("Before applying, open Buttons and reset or remap "
                + ", ".join(problem.buttons) + " on the base layer.")
    return problem.detail


class ApexLayout:
    driver = Driver.APEX6
    sources = None
    labels = BUTTON_LABELS


class VaderLayout:
    driver = Driver.VADER5
    sources = {key: BUTTON_LABELS[key] for key in actions.BUTTONS}
    sources.update(m5="M5", m6="M6")
    labels = {**BUTTON_LABELS, **sources}
