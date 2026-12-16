# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One queue transaction for both GPA6 desktop profile editors."""
from __future__ import annotations

from dataclasses import dataclass

from flydigi.domain.devices import OperationCancelled
from flydigi.runtime import gpa6_jobs as jobs
from flydigi.runtime.gpa6_sessions import EditorFailure, Recovery
from . import reports
from .base import Task
from .executor import DeviceExecutor
from .requests import Gpa6Job, SettingsReply


def with_recovery(message: str, recovery: Recovery) -> str:
    return f"{message} Recovery copy at {recovery.path}" if recovery.path is not None else message


def _verified(job, result):
    op = job.operation
    if isinstance(op, jobs.Backup):
        if op.filename:
            return f"Backed up profile {result.slot + 1} and controller settings to {op.filename}."
        return f"Profile {result.slot + 1} backed up."
    if isinstance(op, jobs.Restore):
        return f"Restored {op.review.package.contents.name} to Profile {result.slot + 1}. Read-back matched."
    if isinstance(op, jobs.EditorWrite):
        return f"Profile {result.slot + 1} · " + ("Save accepted" if op.save else "Changes applied")
    return ""


def _report(io, job: Gpa6Job, reply, recovery: Recovery) -> reports.SettingsFinished | reports.Gpa6Finished:
    """Deliver one verified result or failure to its original owner."""
    if isinstance(job.operation, jobs.FactoryReset) and job.dispatched.is_set():
        # A reboot retires even an apparently responsive cached receiver.
        io._drop()
        if isinstance(reply, jobs.ResetResult):
            return reports.Gpa6Finished(job, reply.snapshot, with_recovery(reply.message, recovery), False)
        return reports.Gpa6Finished(job, None, with_recovery(str(reply.error), recovery), reply.reload_required)
    if isinstance(reply, EditorFailure):
        if reply.disconnected and io._uid == job.uid:
            io._drop()
        if reply.notify_global:
            io.publish(reports.Gpa6ReloadRequired(job.uid, -1))
        if job.settings_request is not None:
            message = f"Controller setting failed. {reply.error}"
            if reply.uncertain:
                message += " Reload the controller before writing."
            return reports.SettingsFinished(SettingsReply(
                job.settings_request, error=with_recovery(message, recovery), disconnected=reply.disconnected,
                recovery_path=str(recovery.path or ""), reload_required=reply.reload_required, job=job))
        if isinstance(reply.error, OperationCancelled) and not job.dispatched.is_set():
            return reports.Gpa6Finished(job, None, "", False)
        label = "Factory Reset" if isinstance(job.operation, jobs.FactoryReset) else f"Profile {job.action}"
        # A switch may have succeeded even if loading the editor failed.
        message = (str(reply.error) if isinstance(job.operation, jobs.Switch) and reply.reload_required
                   else f"{label} failed. {reply.error}")
        if reply.disconnected and job.driver.uses_device_info:
            io.publish(reports.PadUnavailable())
        if job.driver.uses_device_info:
            io.publish(reports.Failed(message))
        return reports.Gpa6Finished(job, None, with_recovery(message, recovery), reply.reload_required)

    if isinstance(reply, jobs.Status):
        return reports.Gpa6Finished(job, reply.state, "", False)
    if isinstance(reply, jobs.Observation):
        assert job.settings_request is not None
        return reports.SettingsFinished(SettingsReply(
            job.settings_request, dict(reply.fields), reply.confirmed, snapshot=reply.snapshot, job=job,
            recovery_path=str(recovery.path or ""), global_data=reply.global_data))
    message = reply.file_error or _verified(job, reply.snapshot)
    if not isinstance(job.operation, (jobs.EditorWrite, jobs.Switch)):
        message = with_recovery(message, recovery)
    return reports.Gpa6Finished(job, reply.snapshot, message, False)


@dataclass(frozen=True)
class Gpa6ProfileTask(Task):
    """Run a single editor operation. A retired mutation must finish settling."""
    job: Gpa6Job
    drain_on_retirement = True

    @property
    def needs_ready(self):
        return self.job.mutates and self.job.driver.uses_device_info

    def cancel(self):
        if not (self.job.dispatched.is_set() or self.job.done.is_set()):
            self.job.cancelled.set()

    def reject(self, publish):
        self.job.done.set()
        if self.job.settings_request is not None:
            publish(reports.SettingsFinished(SettingsReply(
                self.job.settings_request, error="Controller not ready.", job=self.job,
                reload_required=self.job.dispatched.is_set())))
        else:
            publish(reports.Gpa6Finished(self.job, None, "", self.job.dispatched.is_set()))

    def run(self, io: DeviceExecutor):
        job = self.job
        recovery = Recovery()

        try:
            reply = job.execute(selector=io._selector, unverified=io._unverified_profiles, recovery=recovery,
                                profile_matches=io._profile_target_matches, cached=io.editor_binding,
                                check_cancelled=io.check_cancelled)
            report = _report(io, job, reply, recovery)
        finally:
            # Shutdown may be waiting without a Qt event loop. Never settle
            # before verification/rollback and handle release have returned.
            job.done.set()
        io.publish(report)
