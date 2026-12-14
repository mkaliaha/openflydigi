# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""One queue transaction for both GPA6 desktop profile editors."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from flydigi import device, gpa6, identity
from flydigi.domain.devices import Driver, OperationCancelled, valid_uid
from flydigi.drivers.journal import RolledBack

from . import gpa6 as jobs, reports, vader
from .base import Task
from .executor import DeviceExecutor
from .requests import NativeJob, SettingsReply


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


def _session(io, job, check, recovery):
    if not valid_uid(job.uid, job.driver):
        raise identity.WrongDevice("Expected the selected controller's complete UUID.")
    if job.driver is Driver.APEX6:
        return nullcontext(io.editor_backend(job.uid).editor_session(job, check, recovery))
    if job.driver is Driver.VADER5:
        return vader.editor_session(io, job, recovery)
    raise ValueError("Unsupported native profile driver.")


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


def _success(job: NativeJob, reply: jobs.Result, recovery: Recovery) -> reports.SettingsFinished | reports.NativeFinished:
    """Project independent global read-back to its original settings endpoint."""
    if isinstance(job.operation, jobs.Poll):
        if not isinstance(reply, jobs.Status):
            raise ValueError("Missing controller status.")
        return reports.NativeFinished(job, reply.state, "", False)
    if isinstance(job.operation, jobs.Setting):
        if not isinstance(reply, jobs.Observation):
            raise ValueError("Missing controller settings read-back.")
        if job.settings_request is not None:
            return reports.SettingsFinished(SettingsReply(
                job.settings_request, dict(reply.fields), reply.confirmed,
                recovery_path=str(recovery.path or ""), global_data=reply.global_data))
        if not reply.confirmed:
            raise gpa6.ReloadRequired("Controller setting read-back differed.")
    elif not isinstance(reply, jobs.Profile):
        raise ValueError("Missing controller profile read-back.")
    if reply.snapshot is None or reply.snapshot.uid != job.uid:
        raise identity.WrongDevice("Controller changed during read-back.")
    message = recovery.describe(_verified(job, reply.snapshot))
    return reports.NativeFinished(job, reply.snapshot, message, False)


def _failure(io, job, exc, recovery):
    # A verified rollback and an explicit refusal of A2 leave the
    # established baseline intact. A missing reply proves neither.
    rejected = (isinstance(job.operation, jobs.Switch)
                and isinstance(exc, gpa6.CommandRejected) and exc.command == 0xa2)
    uncertain = (job.dispatched.is_set() and not rejected and not isinstance(exc, RolledBack))
    requires_reload = (uncertain or job.action in ("verify", "poll")
                       or isinstance(exc, (gpa6.ReloadRequired, identity.WrongDevice, device.DeviceNotFound, OSError)))
    # An aborted staging transfer or a stale preflight needs a fresh
    # comparison, but cannot leave an unknown committed mutation. Only
    # the latter needs a persistent fence even across successful checks.
    if job.settings_request is not None:
        if uncertain:
            # A0 edits global RAM. Every slot can persist the change.
            io._native_uncertain(job.uid, -1)
        _, disconnected = io.settings_failure(exc)
        message = f"Changing controller settings: {exc}"
        if uncertain:
            message += " Reload the controller before writing."
        return reports.SettingsFinished(SettingsReply(
            job.settings_request, error=recovery.describe(message), disconnected=disconnected,
            recovery_path=str(recovery.path or ""),
            review_stale=isinstance(exc, gpa6.ReloadRequired) and not uncertain))
    if uncertain:
        io._unverified_profiles.add(job.uid)
    if isinstance(exc, OperationCancelled) and not job.dispatched.is_set():
        return reports.NativeFinished(job, None, "", False)
    message = f"Profile {job.action} failed. {exc}"
    if job.driver is Driver.APEX6:
        io.native_failure(exc)
        io.publish(reports.Failed(message))
    return reports.NativeFinished(job, None, recovery.describe(message), requires_reload)


@dataclass(frozen=True)
class NativeProfile(Task):
    """Run a single editor operation. A retired mutation must finish settling."""
    job: NativeJob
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
            publish(reports.SettingsFinished(SettingsReply(self.job.settings_request, error="Controller not ready.")))
        else:
            publish(reports.NativeFinished(self.job, None, "", self.job.dispatched.is_set()))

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
                if job.settings_request is not None:
                    if io._selector and io._selector != "uid:" + job.uid:
                        raise identity.WrongDevice("The selected controller changed.")
                elif job.driver is Driver.APEX6 and not io._profile_target_matches(job.uid):
                    raise gpa6.ReloadRequired("Controller changed or state unverified. Reload before writing.")
                io._require_verified_native(job.uid)
            with _session(io, job, check, recovery) as session:
                check()
                reply = jobs.dispatch(job.request, session)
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
