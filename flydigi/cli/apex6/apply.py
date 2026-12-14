# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Preview or execute a complete GPA6 edit document against the active slot."""
from __future__ import annotations

import sys

from ...application.apex_profiles import plan_profile
from ...application.gpa6_edit import apex_feedback, edited_apex
from ...codecs.gpa6 import rules
from ...codecs.gpa6.profiles import ProfileConfig
from ...drivers import apex_profiles
from ..common import Effect
from ..gpa6_edits import read_edits, show
from .session import Invocation


def apply(job: Invocation) -> int:
    changes = read_edits(job.args)
    ctrl, uid = job.device.handle, job.device.uid
    current = apex_profiles.Apex6(ctrl, uid).read(verify_global=True)
    if job.expected_slot is not None and current.cfg_id != job.expected_slot:
        raise ValueError(f"expected slot {job.expected_slot + 1}, found slot {current.cfg_id + 1}. No slot switch sent.")
    if changes is None:
        show(current.freeze(), preview=False, vibration=apex_feedback(current).vibration)
        return 0
    wanted = edited_apex(current, changes)
    edit_globals = "settings" in changes
    plan = plan_profile(current.freeze(), wanted.freeze(), trigger_haptic=apex_feedback(current).trigger_haptic,
                        restore=False, save=job.save, edit_globals=edit_globals)
    result = ProfileConfig.thaw(plan.wanted)
    if job.effect is Effect.INSPECT:
        show(plan.wanted, preview=True, vibration=apex_feedback(result).vibration)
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
