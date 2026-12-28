# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""GUI-thread commands and read completion for one GPA6 target."""
from __future__ import annotations

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

from .gpa6_live import Gpa6Live
from flydigi.runtime.gpa6_jobs import Backup, Gpa6Request, Poll, Read, Restore, Setting, Switch
from ..jobs.requests import BackupPreview, Gpa6Job
from flydigi.application.gpa6_profiles import EditorWrite, FactoryReset
from flydigi.application.settings import SETTINGS_BLOCKS
from flydigi.domain.gpa6_profile import Snapshot
from flydigi.domain.sessions import Observation, Recovery, Review


QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
@QmlUncreatable("Provided by the selected controller")
class Gpa6Controller(QObject):
    """Own actions from the first status hint through verified readback.

    Both layouts use the same pending submission, background probe and
    settlement rules. Hardware binding supplies only the driver and path.
    """

    changed = Signal()
    forceWriteChanged = Signal()
    profileReplacing = Signal()
    errorsChanged = Signal()
    requested = Signal(object)
    previewRequested = Signal(object)
    stateChanged = Signal()
    snapshotChanged = Signal(object, object)
    notice = Signal(str)
    writeSucceeded = Signal(str)
    resetFinished = Signal()

    def __init__(self, profile, *, path=lambda: ""):
        super().__init__(profile)
        self.profile = profile
        self.session = profile.session
        self._path = path
        self._writing = None
        self._force_write = False
        self._publishing = False
        self._restore = None
        self._reset_result = ("", "")
        self._selected = lambda: True
        self._live = Gpa6Live(self)
        self._message = ""
        self.notice.connect(self._set_message)
        self._live.failed.connect(self._set_message)
        profile.feedback.connect(self._set_message)
        self._live.changed.connect(self.changed)
        self.stateChanged.connect(self.changed)
        profile.edited.connect(self.changed)
        profile.conflict.connect(self._conflict)
        self._view = None
        for editor in (profile.buttons, profile.macros, profile.sticks, profile.triggers,
                       profile.gyro, profile.tilt, profile.mouse):
            editor.changed.connect(self.errorsChanged)
        self._rescan = None
        self._available = lambda: True
        self.settings = None

    def connect_worker(self, worker):
        self.settings.connect_worker(worker)
        self.live.connect_worker(worker)
        self.requested.connect(worker.gpa6_job)
        self.previewRequested.connect(worker.preview_backup)
        worker.backup_previewed.connect(self.previewed)
        worker.gpa6_finished.connect(self.finished)
        library = self.profile.library
        library.requested.connect(worker.profile_library)
        worker.library_finished.connect(library.receive)
        worker.gpa6_finished.connect(library.settled)

    def bind_editors(self, settings, lights):
        """Project the same session into both controls and the profile editor."""
        lights.controller = self
        self.profile.bind_lights(lights)
        self.settings = settings
        settings.bindGpa6(self)
        self.snapshotChanged.connect(settings.gpa6Snapshot)
        settings.changed.connect(self.changed)

    def bind(self, selected, *signals, available=lambda: True, rescan=None):
        self._rescan = rescan
        self._selected = selected
        self._available = available
        for signal in signals:
            signal.connect(self.changed)

    def present(self, view):
        self._view = view

    @Property(Gpa6Live, constant=True)
    def live(self):
        return self._live

    @Slot(str, result=str)
    def featureName(self, key):
        return self._view.component(key)

    @Slot(str, result="QVariantMap")
    def featureProperties(self, key):
        return self._view.arguments(key)

    @Property(bool, notify=changed)
    def active(self):
        return self._view.selected() if self._view else self._selected()

    @Property(bool, notify=changed)
    def connected(self):
        return self.active and self._selected()

    @Property(bool, notify=changed)
    def loaded(self):
        return self.session.baseline is not None

    @Property(bool, notify=changed)
    def editable(self):
        # A confirmed request freezes submitted bytes, not the next edit.
        # A detached mutation, live effect or preview still owns its view.
        return (self.connected and self.loaded and not self.resetting and not self.restoring and not self.live.running
                and not isinstance(self.session.request, BackupPreview)
                and self.session.recovery not in (Recovery.CONFLICT, Recovery.RELOAD)
                and (not self.writing or self._writing is self.session.request)
                and (self._view is None or self._view.editable()))

    @property
    def accept_lighting_input(self):
        # The page retires its controls during reload. A modification already
        # on its way from the outgoing picker must still revoke discard approval.
        replacing = (isinstance(self._writing.operation, Restore) if self.writing else self.refreshing)
        return self.editable or (self.active and self.loaded and replacing)

    @Property(bool, notify=changed)
    def busy(self):
        return self.occupied

    @property
    def driver(self):
        return self.profile.driver

    @Property(bool, notify=changed)
    def restoring(self):
        return self._restore is not None or (self.writing and isinstance(self._writing.operation, Restore))

    @Property(str, notify=changed)
    def restoreInfo(self):
        if self._restore is None:
            return ""
        package = self._restore.package
        source = package.contents.source()
        text = (f"{package.path}\nCaptured {source['captured_at']} "
                f"from profile {source['slot'] + 1} on {source['uid']}.")
        return "\n".join([text, *(issue.message for issue in self._restore.issues)])

    @property
    def canRestore(self):
        return (self._restore is not None and self.connected and self._restore.plan.before is self.session.baseline
                and not (self.busy or self.dirty or self.reloadRequired))

    @Slot(int, QUrl, bool)
    def chooseFile(self, revision, url, restore):
        if revision != self.revision or not self.connected or not self.canReload or self.reloadRequired:
            return
        path = url.toLocalFile()
        if not path:
            self.notice.emit("Choose a local JSON file.")
            self.stateChanged.emit()
        elif not restore:
            baseline = self.session.baseline if self.loaded else None
            self.backup(Backup(baseline.slot if baseline else None, filename=path, baseline=baseline))
        elif self.ready and not self.dirty:
            self.cancel_probe()
            self.session.invalidate()
            request = BackupPreview(self.driver, path, self.session.baseline)
            self.session.submit(request)
            self.previewRequested.emit(request)
            if request is self.session.request:
                self.notice.emit("")
                self.stateChanged.emit()

    @Slot(object, object, str)
    def previewed(self, request, result, message):
        job = self.session.finish(request)
        if job is None:
            return
        if job.revision == self.revision and request.baseline is self.session.baseline and self.connected:
            self._restore = result
            self.notice.emit(message)
        self.stateChanged.emit()

    @Slot()
    def cancelRestore(self):
        if self._restore is not None:
            self._restore = None
            self.session.invalidate()
            self.stateChanged.emit()

    def restore(self, revision):
        if revision == self.revision and self.canRestore:
            review, self._restore = self._restore, None
            self.submit_restore(Restore(review))

    @Property(bool, notify=changed)
    def reloadRequired(self):
        return self.session.recovery != Recovery.NORMAL

    @Property(bool, notify=changed)
    def verifyRequired(self):
        return self.session.recovery in (Recovery.AWAY, Recovery.VERIFY, Recovery.CONFLICT)

    @Property(bool, notify=changed)
    def profileAway(self):
        return self.session.recovery == Recovery.AWAY

    @Property(bool, notify=changed)
    def dirty(self):
        return self.profileDirty or self.lightingDirty

    @Property(bool, notify=changed)
    def canSwitch(self):
        return self.ready

    @Property(str, notify=changed)
    def factoryResetWarning(self):
        if not self.loaded:
            return ""
        try:
            return FactoryReset.review(self.driver, self.session.baseline).warning
        except ValueError:
            return ""

    @Property(bool, notify=changed)
    def canFactoryReset(self):
        return self.ready and bool(self.factoryResetWarning)

    @Property(bool, notify=changed)
    def resetting(self):
        return self.writing and isinstance(self._writing.operation, FactoryReset)

    @Property(str, notify=changed)
    def resetMessage(self):
        uid, message = self._reset_result
        return message if uid == self.session.uid else ""

    def factory_reset(self, revision):
        if self.revision == revision and self.canFactoryReset:
            self._reset_result = ("", "")
            self._submit(FactoryReset.review(self.driver, self.session.baseline))

    @Property(str, notify=changed)
    def mappingIssue(self):
        return self.profile.mappingIssue

    @Property(bool, notify=changed)
    def macroDraft(self):
        return self.profile.macros.draftDirty

    def _set_message(self, message):
        self._message = message

    @Property(str, notify=changed)
    def message(self):
        macros = self.profile.macros
        if not self._message and macros.recorded_draft:
            return macros.validation or "Review the recorded draft and choose Update macro."
        return self._message

    @Property(str, constant=True)
    def warning(self):
        return self._view.warning

    @Property(str, notify=changed)
    def hint(self):
        return self._editor_hint(lighting=False)

    @Property(str, notify=changed)
    def lightingHint(self):
        return self._editor_hint(lighting=True)

    def _editor_hint(self, *, lighting):
        if self.verifyRequired:
            return "Check controller"
        if self.reloadRequired:
            return "Reload required"
        if not lighting and self.repairing:
            return "Finish repairing the profile"
        if not lighting and self.macroDraft:
            return "Update or discard the macro draft"
        if self.busy:
            return "Working…"
        if not self.loaded:
            return "Reading the active profile…"
        dirty = self.lightingDirty if lighting else self.profileDirty
        suffix = " · Unapplied changes" if dirty else ""
        return f"Profile {self.slot}{suffix}"

    @Slot(str, result=str)
    def editError(self, key):
        p = self.profile
        editors = {"buttons": (p.buttons,), "macros": (p.macros,), "triggers": (p.triggers,),
                   "gyro": (p.gyro, p.tilt), "sticks": (p.sticks, p.mouse)}
        return next((e.error for e in editors.get(key, ()) if e.error), "")

    @Slot()
    def checkAgain(self):
        if self.active and self.canReload:
            self.check_again()

    @Property(bool, notify=changed)
    def canReload(self):
        return self.active and not self.restoring and not self.occupied and self._available()

    def reload(self, revision):
        if self.revision != revision or not self.canReload:
            return
        if not self._selected():
            if self._rescan:
                self._rescan()
            return
        self._submit(Read())

    @property
    def active_slot(self):
        """The observed running slot, independent of the currently displayed draft."""
        return self.session.active if self.session.recovery not in (Recovery.CONFLICT, Recovery.RELOAD) else -1

    @Property(int, notify=changed)
    def slot(self):
        return self.session.slot + 1

    @Property(bool, notify=changed)
    def canWriteProfile(self):
        return self.can_write(lighting=False, save=True)

    @Property(bool, notify=changed)
    def canWriteLighting(self):
        return self.can_write(lighting=True, save=True)

    @Property(bool, notify=changed)
    def repairing(self):
        return bool(self.profile.mappingIssue)

    @Property(int, notify=changed)
    def revision(self):
        return self.session.revision

    @property
    def ready(self):
        return (self.connected and not self.restoring
                and self.session.recovery == Recovery.NORMAL and not self.occupied
                and self.session.slot >= 0 and self.session.active == self.session.slot
                and isinstance(self.session.baseline, Snapshot) and self._available())

    @Property(bool, notify=changed)
    def lightingDirty(self):
        return self.profile.lightingDirty

    @Property(bool, notify=changed)
    def profileDirty(self):
        return self.profile.profile_dirty

    @Property(bool, notify=changed)
    def saveNeeded(self):
        """A forced write can still flush earlier edits on the active slot."""
        return self.loaded and not self.session.saved

    @Property(bool, notify=forceWriteChanged)
    def forceWrite(self):
        return self._force_write

    @forceWrite.setter
    def forceWrite(self, value):
        if self._force_write != value:
            self._force_write = value
            self.forceWriteChanged.emit()

    def can_write(self, *, lighting, save):
        if not self.ready:
            return False
        if lighting:
            return save or self.lightingDirty
        return (not self.profile.macros.draftDirty and not self.profile.mappingIssue
                and (save or self.profileDirty))

    def can_edit_settings(self, review):
        if review is None:
            # Standalone controls may precede the initial profile read.
            return not self.loaded and not self.reloadRequired and not self.profile_busy
        if not self.connected or self.session.recovery not in (Recovery.NORMAL, Recovery.AWAY):
            return False
        # A transient disable during publication would cancel an unrelated
        # sleep time still being edited.
        job = self._writing
        if job and isinstance(job.operation, Setting) and not job.cancelled.is_set():
            if self._publishing:
                return review is job.baseline or review is self.session.baseline
            return job is self.session.request and review is self.session.baseline
        # A physical shortcut can leave a draft on an inactive profile.
        # The Device fields are still shared across all profiles.
        return (self._available() and not self.restoring and not self.occupied
                and review is self.session.baseline)

    def submit_setting(self, request):
        if self.occupied or not self.can_edit_settings(request.baseline):
            return False
        edit = request.editor_edit(self.driver, self.session.uid, self.session.baseline)
        if edit is None:
            return False
        return self._submit(edit, settings_request=request) is not None

    @Property(bool, notify=changed)
    def writingSetting(self):
        return self.writing and isinstance(self._writing.operation, Setting)

    def finish_setting(self, reply, *, reviewed):
        job = self._writing
        if job is None or job is not reply.job or job.settings_request is not reply.request:
            return None
        if job.cancelled.is_set() or not reviewed or job.baseline is not self.session.baseline:
            return self.finished(job, None, reload_required=job.dispatched.is_set())
        return self.finished(job, reply.snapshot, reload_required=reply.reload_required)

    def write(self, *, lighting, save, revision):
        if revision != self.revision or not self.can_write(lighting=lighting, save=save):
            return
        before = self.session.baseline
        if lighting:
            edit = EditorWrite.for_lighting(before, self.profile.gpa6Config.lighting, save=save)
        else:
            edit = EditorWrite.for_profile(before, self.profile.gpa6Config.freeze(), save=save)
        self._submit(edit)

    @property
    def writing(self):
        return self._writing is not None

    @property
    def writingLighting(self):
        return (self.writing and isinstance(self._writing.operation, EditorWrite)
                and self._writing.operation.lighting)

    @property
    def profile_busy(self):
        return self._publishing or self.writing or bool(self.live.running) or self.session.pending is not None

    @property
    def occupied(self):
        return self.profile_busy or (self.settings is not None and self.settings.writing_standalone())

    @Property(bool, notify=changed)
    def refreshing(self):
        job = self.session.request
        return isinstance(job, Gpa6Job) and isinstance(job.operation, (Read, Switch))

    def backup(self, operation: Backup):
        if self.canReload and not self.reloadRequired:
            return self._submit(operation, preserve=True)

    def submit_restore(self, operation: Restore):
        if self.ready and not self.dirty and operation.baseline is self.session.baseline:
            return self._submit(operation)

    def switch(self, slot, revision):
        if revision != self.revision or type(slot) is not int or slot not in range(4):
            return
        if self.ready and slot != self.session.slot:
            self._submit(Switch(self.session.baseline, slot))

    def cancel_probe(self):
        job = self.session.probe
        if job is not None:
            job.token.cancelled.set()
            self.session.finish(job.token)

    def retire(self, *, drained=False):
        """Revoke this generation. A detached write still owes us settlement."""
        self.forceWrite = False
        self._restore = None
        self._message = ""
        self._live.retire()
        self.cancel_probe()
        job = self.session.request
        if isinstance(job, BackupPreview):
            self.session.finish(job)
        elif isinstance(job, Gpa6Job):
            job.cancelled.set()
            if job.mutates:
                self.session.failed(dispatched=job.dispatched.is_set())
            self.session.finish(job)
        if drained:
            # The selected-handle queue acknowledged the change of target.
            # No previous handle can still be applying a transaction.
            self._writing = None

    def shutdown(self):
        if self.writing:
            self._writing.done.wait()
            self.session.finish(self._writing)
            self._writing = None
        self.retire()

    def _submit(self, operation, *, preserve=False, background=False, settings_request=None):
        if self.occupied or not self.session.uid or not self._selected():
            return
        self.cancel_probe()
        request = Gpa6Request(self.driver, self.session.uid, operation)
        job = Gpa6Job(request, path=self._path(), preserve_edits=preserve, background=background,
                      settings_request=settings_request)
        if not background:
            self.session.invalidate()
        self.session.submit(job, job.candidate, background=background)
        if job.mutates:
            self._writing = job
        # The worker must own the token before a synchronous state listener
        # can close the window and wait for an outstanding mutation.
        self.requested.emit(job)
        if not background and job is self.session.request:
            self.notice.emit("")
            self.stateChanged.emit()
        return job

    def check_again(self):
        if not self.canReload or not self.verifyRequired or not self.loaded:
            return
        if self._selected():
            self._verify()
        elif self._rescan:
            self._rescan()

    def refresh(self):
        """Read on attachment. Only explicit Reload can clear a lost commit."""
        if self.canReload and self.session.recovery != Recovery.RELOAD:
            self._submit(Read(), preserve=self.loaded)

    def revalidate(self, *, slot_only=False):
        recovery = self.session.recovery
        if not self.connected or self.restoring or self.occupied or recovery == Recovery.RELOAD:
            return
        if slot_only and recovery == Recovery.CONFLICT:
            return
        if recovery == Recovery.VERIFY or (not slot_only and self.verifyRequired):
            self.refresh()
            return
        if not self.loaded:
            if not slot_only:
                self.refresh()
            return
        probe = self.session.probe
        if probe and (slot_only or isinstance(probe.token.operation, Read)):
            return
        # A manual rescan can supersede an A1 poll. Neither can invalidate
        # an unchanged draft or a confirmation using that revision.
        self._submit(Poll() if slot_only else Read(), preserve=True, background=True)

    def _verify(self):
        owner = self.session.generation, self.revision
        self.profileReplacing.emit()
        if owner == (self.session.generation, self.revision):
            self.refresh()

    def status(self, state):
        if not self.loaded or self.restoring or self.occupied:
            return
        observation = self.profile.observe(state)
        if observation == Observation.AWAY:
            self._away()
        elif observation == Observation.READ:
            self._verify()

    def _away(self):
        self.notice.emit(f"The active profile changed. Your edits are still on profile {self.slot}.")
        self.stateChanged.emit()

    def _conflict(self, context=""):
        self.session.failed(conflict=True)
        self.session.invalidate()
        self.notice.emit((context + " The controller settings or active profile changed. Your edits have been kept.").strip())
        self.stateChanged.emit()

    def _after_reset(self, job, observed, generation):
        # The old draft, macro editor, lighting picker and settings are no
        # longer usable, even if the restart lost its reply.
        self.profileReplacing.emit()
        if generation != self.session.generation:
            return False
        self.settings.setRecoveryRequired(True)
        if generation != self.session.generation:
            return False
        valid = isinstance(observed, Snapshot) and observed.uid == job.uid and observed.slot == 0
        if not valid:
            self.session.browse(-1)
        self.session.active = observed.slot if valid else -1
        self.profile.replace(observed if valid else None, reset=True)
        if valid:
            self._publish_snapshot(generation, observed, Review.REPLACE)
        if generation == self.session.generation:
            self.resetFinished.emit()
        return valid

    @Slot(object, object, str, bool)
    def finished(self, job, result, message="", reload_required=False):
        """Only the exact submission may install data or revoke authority."""
        if not isinstance(job, Gpa6Job):
            return False
        if job is self._writing and job is not self.session.request:
            self._writing = None
            if self.loaded and self.session.uid == job.uid:
                # Disconnect can retire the request while keeping its draft.
                # Never install a late readback on a new connection.
                if (isinstance(job.operation, FactoryReset) and job.dispatched.is_set()
                        and job.baseline is self.session.baseline and (result or reload_required)):
                    self._reset_result = (job.uid, message)
                    self._after_reset(job, None, self.session.generation)
                else:
                    self.session.failed(dispatched=job.dispatched.is_set())
            self.stateChanged.emit()
            self.refresh()
            return False
        submitted = self.session.finish(job)
        if submitted is None:
            return False
        op = job.operation
        if isinstance(op, Poll) and result is not None and not reload_required:
            self.status(result)
            return True
        if (job.background and not reload_required
                and (result is None or result.same_baseline(self.session.baseline))):
            return True
        newer = self.revision != submitted.revision
        self._publishing = True
        try:
            if isinstance(op, FactoryReset) and job.dispatched.is_set() and (result or reload_required):
                accepted = self._after_reset(job, result, submitted.generation)
            elif reload_required or not isinstance(result, Snapshot):
                if self.loaded and (reload_required or isinstance(op, Read)):
                    self.session.failed(dispatched=job.dispatched.is_set(),
                                        conflict=job.mutates or (isinstance(op, Read) and not job.preserve_edits),
                                        verification=job.preserve_edits)
                    self.session.invalidate()
                accepted = False
            elif newer and isinstance(op, Read) and job.preserve_edits and not job.background:
                # The read started before this edit. A fresh comparison
                # is still needed before giving either editor authority.
                self.session.failed()
                accepted = False
            elif isinstance(op, Restore):
                accepted = self.read(result, revision=submitted.revision, destination=op.baseline.slot,
                                     applied=bool(op.review.plan.steps))
            elif isinstance(op, Setting):
                accepted = self.written(result, submitted=submitted.candidate, written=SETTINGS_BLOCKS)
            elif isinstance(op, EditorWrite):
                accepted = self.written(result, submitted=submitted.candidate,
                                        written=op.written, saved=op.save,
                                        before=submitted.baseline)
            else:
                accepted = self.read(result, preserve=job.preserve_edits,
                                     verification=isinstance(op, Read) and job.preserve_edits and not job.background,
                                     revision=None if job.background else submitted.revision,
                                     destination=op.destination if isinstance(op, Switch) else None,
                                     context=message if isinstance(op, Backup) else "")
        finally:
            self._publishing = False
            if self._writing is job:
                self._writing = None
        if submitted.generation != self.session.generation:
            self.stateChanged.emit()
            return False
        if isinstance(op, FactoryReset):
            self._reset_result = (job.uid, message or "Factory Reset cancelled.")
        elif isinstance(op, EditorWrite) and accepted:
            if not self.reloadRequired:
                self.writeSucceeded.emit(message)
        elif message and (accepted or result is None):
            self.notice.emit(message)
        self.stateChanged.emit()
        return accepted

    def read(self, observed, *, preserve=False, verification=False,
             revision=None, destination=None, context="", applied=False):
        """Install a full read, or compare it against the retained draft.

        Only the exact switch destination or the still-current read can
        replace an editor. A recheck can also adopt unrelated clean domains.
        """
        if (not isinstance(observed, Snapshot) or observed.uid != self.session.uid
                or (destination is not None and observed.slot != destination)
                or (revision is not None and revision != self.revision)):
            self._conflict()
            return False
        decision = Review.REPLACE
        if preserve:
            decision = self.session.review_external(observed, verification=verification)
        if decision == Review.AWAY:
            self._away()
            return False
        if decision == Review.CONFLICT:
            self._conflict(context)
            return False
        generation = self.session.generation
        if decision != Review.KEEP:
            # Cancel gestures before changing any bytes. Synchronous Qt
            # slots can retire the connection or mutate the outgoing draft.
            owner = generation, self.revision
            self.profileReplacing.emit()
            if owner != (self.session.generation, self.revision):
                if owner[0] == self.session.generation:
                    self._conflict()
                return False
            if decision == Review.MERGE:
                if not self.profile.merge(observed):
                    return False
            else:
                changed_slot = self.session.slot != observed.slot
                # Reloading the same applied bytes does not save them. Never
                # carry a pending Save through an uncertain write or slot change.
                keep_applied = (self.saveNeeded and not self.reloadRequired
                                and observed.same_baseline(self.session.baseline))
                self.session.active = observed.slot
                self.profile.replace(observed, reset=changed_slot, applied=applied or keep_applied)
        return self._publish_snapshot(generation, observed, decision)

    def written(self, observed, *, submitted, written, saved=None, before=None):
        generation = self.session.generation
        if not self.profile.merge(observed, submitted=submitted, written=written, saved=saved, before=before):
            self._conflict()
            return False
        return self._publish_snapshot(generation, observed, Review.MERGE)

    def _publish_snapshot(self, generation, observed, decision):
        # Child editors notify synchronously as they install the new bytes.
        # A listener can retire the connection even if the draft survives.
        # KEEP deliberately retains the original, already matching baseline.
        if (generation != self.session.generation
                or (decision != Review.KEEP and self.session.baseline is not observed)):
            return False
        self.snapshotChanged.emit(self.session.baseline, decision)
        return True
