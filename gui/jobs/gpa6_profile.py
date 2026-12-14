# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One queue transaction for both GPA6 desktop profile editors."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from flydigi import device, gpa6, identity
from flydigi.domain.devices import Connection, OperationCancelled

from flydigi.runtime import gpa6_jobs as jobs
from flydigi.runtime.gpa6_sessions import run_request
from . import reports
from .base import Task
from .executor import DeviceExecutor
from .requests import Gpa6Job, SettingsReply


@dataclass
class Recovery:
    """Track only the file actually published under the driver's claim."""
    path: Path | None = None

    def describe(self, message: str) -> str:
        return f"{message} Recovery copy at {self.path}" if self.path is not None else message

    def track(self, publish):
        def save(before):
            try:
                self.path = publish(before)
            except OSError as exc:
                # A failed local publication never grants dispatch authority
                # and says nothing about the controller connection.
                raise ValueError(f"Could not create the recovery copy. No changes were sent. {exc}") from exc
            return self.path
        return save


def _verified(job, result):
    if isinstance(job.operation, jobs.Switch):
        return f"Selected profile {result.slot + 1}."
    if not job.mutates:
        return ""
    message = "Profile save acknowledged. Flash persistence is unconfirmed." if job.save else "Applied to RAM."
    message += " Read-back matched."
    if job.action == "profile":
        message += " Check playback on the controller."
    return message


def _success(job: Gpa6Job, reply: jobs.Result, recovery: Recovery) -> reports.SettingsFinished | reports.Gpa6Finished:
    """Project the verified profile and global readback to their original owner."""
    if isinstance(job.operation, jobs.Poll):
        if not isinstance(reply, jobs.Status):
            raise ValueError("Missing controller status.")
        return reports.Gpa6Finished(job, reply.state, "", False)
    if isinstance(job.operation, jobs.Setting):
        if not isinstance(reply, jobs.Observation):
            raise ValueError("Missing controller settings read-back.")
        if not reply.confirmed:
            raise gpa6.ReloadRequired("Controller setting read-back differed.")
        if reply.snapshot is None or reply.snapshot.uid != job.uid:
            raise identity.WrongDevice("Controller changed during settings read-back.")
        assert job.settings_request is not None
        return reports.SettingsFinished(SettingsReply(
            job.settings_request, dict(reply.fields), reply.confirmed, snapshot=reply.snapshot, job=job,
            recovery_path=str(recovery.path or ""), global_data=reply.global_data))
    elif not isinstance(reply, jobs.Profile):
        raise ValueError("Missing controller profile read-back.")
    if reply.snapshot is None or reply.snapshot.uid != job.uid:
        raise identity.WrongDevice("Controller changed during read-back.")
    message = recovery.describe(_verified(job, reply.snapshot))
    return reports.Gpa6Finished(job, reply.snapshot, message, False)


def _failure(io, job, exc, recovery):
    uncertain = jobs.mutation_uncertain(job.operation, exc, dispatched=job.dispatched.is_set())
    requires_reload = (uncertain or job.action in ("verify", "poll")
                       or isinstance(exc, (gpa6.ReloadRequired, identity.WrongDevice, device.DeviceNotFound, OSError)))
    # An aborted staging transfer or a stale preflight needs a fresh
    # comparison, but cannot leave an unknown committed mutation. Only
    # the latter needs a persistent fence even across successful checks.
    if uncertain:
        if isinstance(job.operation, jobs.CurrentSetting):
            # No editor owns an independent startup change. An uncertain
            # global write still revokes Save for every slot.
            io._gpa6_uncertain(job.uid, -1)
        else:
            io._unverified_profiles.add(job.uid)
    if job.settings_request is not None:
        disconnected = False
        if job.request.connection is Connection.SELECTION:
            _, disconnected = io.settings_failure(exc)
        message = f"Controller setting failed. {exc}"
        if uncertain:
            message += " Reload the controller before writing."
        return reports.SettingsFinished(SettingsReply(
            job.settings_request, error=recovery.describe(message), disconnected=disconnected,
            recovery_path=str(recovery.path or ""),
            reload_required=requires_reload, job=job))
    if isinstance(exc, OperationCancelled) and not job.dispatched.is_set():
        return reports.Gpa6Finished(job, None, "", False)
    message = f"Profile {job.action} failed. {exc}"
    if job.request.connection is Connection.SELECTION:
        io.gpa6_failure(exc)
        io.publish(reports.Failed(message))
    return reports.Gpa6Finished(job, None, recovery.describe(message), requires_reload)


@dataclass(frozen=True)
class Gpa6ProfileTask(Task):
    """Run a single editor operation. A retired mutation must finish settling."""
    job: Gpa6Job
    drain_on_retirement = True

    @property
    def needs_ready(self):
        return self.job.mutates

    def cancel(self):
        if not (self.job.dispatched.is_set() or self.job.done.is_set()):
            self.job.cancelled.set()
            self.job.stop.set()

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

        def check():
            io.check_cancelled()
            if job.cancelled.is_set():
                raise OperationCancelled("Selection retired before dispatch.")

        try:
            check()
            if job.mutates:
                if job.settings_request is not None and job.request.connection is Connection.SELECTION:
                    if io._selector and io._selector != "uid:" + job.uid:
                        raise identity.WrongDevice("The selected controller changed.")
                elif job.request.connection is Connection.SELECTION and not io._profile_target_matches(job.uid):
                    raise gpa6.ReloadRequired("Controller changed or state unverified. Reload before writing.")
                io._require_verified_gpa6(job.uid)
            reply = run_request(job.request, path=job.path, cancelled=job.cancelled,
                                dispatched=job.dispatched, track=recovery.track,
                                verify_global=job.uid in io._unverified_profiles,
                                cached=lambda uid: io.editor_backend(uid).pad, check_cancelled=check)
            if not job.mutates:
                check()
            report = _success(job, reply, recovery)
            if isinstance(job.operation, jobs.Read) and not (job.background or job.preserve_edits):
                io._unverified_profiles.discard(job.uid)
        except Exception as exc:
            report = _failure(io, job, exc, recovery)
        finally:
            # Shutdown may be waiting without a Qt event loop. Never settle
            # before verification/rollback and handle release have returned.
            job.done.set()
        io.publish(report)
