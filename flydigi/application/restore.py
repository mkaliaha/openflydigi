# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bind GPA6 restore consent to one package, destination and conversion."""
from __future__ import annotations

from dataclasses import dataclass

from ..codecs.gpa6 import rules
from ..codecs.gpa6.issues import Issue
from ..codecs.gpa6.profiles import ProfileConfig
from ..codecs.gpa6.wire import FEATURES
from ..domain import vader5
from ..domain.gpa6_profile import Package, Plan, RestoreScope, Snapshot
from ..domain.vader5_profile import Profile
from .apex_profiles import plan_profile


@dataclass(frozen=True)
class Preview:
    package: Package
    plan: Plan
    issues: tuple[Issue, ...]

    @property
    def converted(self) -> bool:
        """Whether the destination uses a different XMUL representation."""
        return self.package.contents.block(5) != self.plan.wanted.block(5)

    def verify(self, source: Package, destination: Snapshot) -> Plan:
        """Repeat planning after reopening the file and reading the live slot."""
        if source != self.package:
            raise ValueError("Profile package or restore scope changed. Review it again before restoring.")
        if destination.slot != self.plan.before.slot:
            raise ValueError("The active slot changed before restore. Reload and review it again.")
        if not destination.same_baseline(self.plan.before):
            raise ValueError("The controller or profile changed before restore. Reload and review it again.")
        fresh = preview(source, destination, save=self.plan.save)
        if (not fresh.plan.wanted.same_baseline(self.plan.wanted)
                or fresh.plan.steps != self.plan.steps or fresh.plan.required_reads != self.plan.required_reads):
            raise ValueError("The profile conversion changed. Review it again before restoring.")
        if tuple(i.identity for i in fresh.issues) != tuple(i.identity for i in self.issues):
            detail = "\n".join(i.message for i in fresh.issues)
            raise ValueError("Review the current playback warnings before restoring. " + detail)
        # Always execute the recomputed plan. A preview is evidence of consent.
        return fresh.plan


def preview(package: Package, destination: Snapshot, *, save: bool = False) -> Preview:
    """Compute the actual bytes and warnings for this destination, without I/O."""
    if package.scope in (RestoreScope.APEX_PROFILE, RestoreScope.APEX_FULL):
        source = destination.source()
        trigger_haptic = bool(source["features_raw"] & (1 << FEATURES.index("trigger_haptic")))
        plan = plan_profile(destination, package.contents, trigger_haptic=trigger_haptic,
                            restore=True, save=save, full=package.scope.full)
        profile = ProfileConfig.thaw(plan.wanted)
        build = rules.from_info(source)
        issues = profile.issues_for(build) if build.measured else ()
    else:
        current = vader5.Config.thaw(destination)
        if package.scope is RestoreScope.VADER_PROFILE:
            candidate = Profile.thaw(package.contents).for_destination(current)
        elif package.scope is RestoreScope.VADER_FULL:
            candidate = vader5.Config.thaw(package.contents)
        else:
            raise ValueError("Unknown GPA6 restore scope")
        plan = vader5.plan(current, candidate, save=save)
        issues = candidate.playback_issues()
    return Preview(package, plan, tuple(issues))
