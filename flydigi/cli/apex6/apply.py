# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Preview or execute a complete GPA6 edit document against the active slot."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Callable

from ...application.apex_profiles import plan_profile
from ...application.gpa6_edit import apex_feedback, edited_apex
from ...codecs.gpa6 import blocks, inspection, rules
from ...codecs.gpa6.profiles import ProfileConfig
from ...drivers import apex_profiles
from ...storage.native import load_changes
from ..common import Effect
from .session import Invocation


def _effect(args: argparse.Namespace) -> Effect:
    if args.preview:
        return Effect.INSPECT
    return Effect.SAVE if args.save else Effect.WRITE


def register_commands(leaf: Callable[..., argparse.ArgumentParser]) -> None:
    parser = leaf("apply", apply, _effect, allow_abbrev=False,
                  help="preview or apply a GPA6 JSON edit file to the active slot")
    parser.add_argument("file", metavar="EDITS")
    intent = parser.add_mutually_exclusive_group()
    intent.add_argument("--preview", action="store_true", help="show the resulting configuration without writing")
    intent.add_argument("--save", action="store_true", help="also save the active slot after verified edits")


def _preview(config: ProfileConfig) -> None:
    feedback = apex_feedback(config)
    print(json.dumps({
        "uid": config.source["uid"], "slot": config.cfg_id + 1,
        "mock": config.source["mock"], "preview": True,
        "settings": blocks.global_config(config.observed_global, config.source["format_versions"][0]),
        "lighting": blocks.lighting_config(config.lighting),
        "mapping": inspection.describe(config.mapping.blob, rules=rules.from_info(config.source)),
        "vibration": {target: feedback.vibration(target) for target in ("grips", "left", "right")},
    }, ensure_ascii=False, indent=2))


def apply(job: Invocation) -> int:
    changes = load_changes(job.args.file)
    ctrl, uid = job.device.handle, job.device.uid
    current = apex_profiles.Apex6(ctrl, uid).read(verify_global=True)
    if job.expected_slot is not None and current.cfg_id != job.expected_slot:
        raise ValueError(f"expected slot {job.expected_slot + 1}, found slot {current.cfg_id + 1}. No slot switch sent.")
    wanted = edited_apex(current, changes)
    edit_globals = "settings" in changes
    plan = plan_profile(current.freeze(), wanted.freeze(), trigger_haptic=apex_feedback(current).trigger_haptic,
                        restore=False, save=job.save, edit_globals=edit_globals)
    result = ProfileConfig.thaw(plan.wanted)
    if job.args.preview:
        _preview(result)
        return 0
    if not plan.steps and not job.save:
        print("Already matches. No changes sent.")
        return 0
    for issue in result.issues_for(rules.from_info(current.source)):
        print(issue.message, file=sys.stderr)
    apex_profiles.write_config(ctrl, wanted, expected_uid=uid, expected_slot=current.cfg_id,
                               expected_config=current, publish_recovery=job.publish_recovery,
                               save=job.save, edit_globals=edit_globals)
    print("Verified active RAM. Playback is unconfirmed.")
    print("Save acknowledged. Recheck after reconnect to verify persistence." if job.save else
          "No Save requested. Applied edits may still persist.")
    return 0
