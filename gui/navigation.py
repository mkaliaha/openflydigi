# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Selected editor projection and single-use desktop navigation reviews."""
from __future__ import annotations

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

from flydigi.domain.devices import Driver, Feature, controller_features
from .coordinators.gpa6 import Gpa6Controller
from .navigation_policy import SECTIONS, Draft, Intent, Gpa6Write, Review, Selection

QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


@QmlElement
@QmlUncreatable("Provided by App")
class Navigation(QObject):
    activated = Signal()
    routesChanged = Signal()
    controllerRequested = Signal()
    reviewChanged = Signal()
    finishInput = Signal()

    def __init__(self, app, controllers, *, select_device):
        super().__init__(app)
        self.app = app
        self._controllers = controllers
        self._select_device = select_device
        self._number = 0
        self._review = self._quit = None
        self._pad_pages: tuple[str, Selection] | None = None
        self._selection = self._selected()
        self._window_active = False
        for owner in controllers:
            owner.changed.connect(self.reviewChanged)
        for signal in (app.devices.currentChanged, app.screen.changed, app.xhaptics.playbackChanged):
            signal.connect(self._refresh)
        for signal in (app.draftRevisionChanged, app.padSelectionChanged, app.padReadyChanged,
                       app.profile.cfgIdChanged, app.profile.writingChanged, app.profile.filesChanged,
                       app.lighting.backendChanged, app.library.changed,
                       app.devices.padChanged, app.screen.changed):
            signal.connect(self.reviewChanged)

    @Slot()
    def activate(self):
        """Automatic GPA6 reads begin only once the window is ready."""
        if not self._window_active:
            self._window_active = True
            self.activated.emit()

    @Slot()
    def leavePage(self):
        for controller in self._controllers:
            controller.live.leave()

    def _selected(self):
        devices = self.app.devices
        # A missing row has no live capabilities. Preserve the routes of
        # the same pad for viewing, never its eligibility for device jobs.
        if (not devices.currentIsDock and devices.currentIndex < 0 and self._pad_pages
                and devices.pad == self._pad_pages[0]):
            return self._pad_pages[1]
        owner = self.currentGpa6
        features = controller_features(owner.driver if owner else Driver.LEGACY, devices.capabilities,
                                       panel=self.app.screen.reportedPanel, playing=self.app.xhaptics.running)
        selected = Selection(devices.currentKind, features)
        if not devices.currentIsDock and devices.currentIndex >= 0 and devices.pad:
            self._pad_pages = (devices.pad, selected)
        return selected

    def _refresh(self):
        selected = self._selected()
        if selected != self._selection:
            self._selection = selected
            self.routesChanged.emit()
            self.reviewChanged.emit()

    @Property(int, constant=True)
    def sectionCount(self):
        return len(SECTIONS)

    @Property("QVariantList", notify=routesChanged)
    def sections(self):
        selected = self._selection
        owner = self.currentGpa6
        routes = []
        for section in SECTIONS:
            page = selected.page(section)
            properties = {}
            if page != section.page:
                properties = dict(sectionId=section.key, label=section.label, controller=owner)
            routes.append(dict(key=section.key, name=section.label, icon=section.icon,
                               visible=selected.visible(section), page=page, properties=properties))
        return routes

    @Property(str, notify=routesChanged)
    def kind(self):
        return self._selection.kind

    @Property(bool, notify=routesChanged)
    def pollController(self):
        return Feature.BACKGROUND_STATUS in self._selection.features

    @Slot(str, str, result=str)
    def nextSection(self, current, previous_kind):
        return self._selection.next_section(current, previous_kind)

    @Property(Gpa6Controller, notify=routesChanged)
    def currentGpa6(self):
        # Resolve the selected owner once at the edge. A departing page
        # retains its own controller, never a proxy following the picker.
        if self.app.devices.currentIsDock:
            return None
        return next((owner for owner in self._controllers if owner.active), None)

    def _draft(self):
        app, profile, lights = self.app, self.app.profile, self.app.lighting
        current = self.currentGpa6
        slots = app.devices.capabilities.get("factory_lighting_slots", ())
        inactive = app.editing.inactive_dirty(current)
        staged_profile, staged_lighting = app.editing.staged
        return Draft(app.devices.pad, app.selection.generation, app.draftRevision,
                     current.session.slot if current else profile.cfgId,
                     current.revision if current else 0, profile.modelCode,
                     current.profileDirty if current else profile.dirty,
                     current.lightingDirty if current else lights.dirty, inactive,
                     staged_profile, staged_lighting, profile.cfgId in slots,
                     profile.generation, lights.revision, current)

    @property
    def stagedChanges(self):
        draft = self._draft()
        return draft.profile_staged or draft.lighting_staged

    @property
    def needsDiscard(self):
        return self._draft().losses(Intent.CLOSE).needs_confirmation

    def _blocked(self, intent):
        app = self.app
        if intent in (Intent.SLOT, Intent.RELOAD) and app.devices.currentIsDock:
            return "Select the controller first."
        if intent == Intent.CLOSE and app.screen.busy:
            return "Wait for the screen upload to finish before quitting."
        if app.library.restoring:
            return "Wait for the profile restore to finish."
        if app.profile.macroReviewId:
            return "Choose whether to keep or clear the current macros, or cancel the import."
        if app.editing.writing:
            return "Wait for the current write to finish."
        if app.editing.exclusive and (intent == Intent.PAD or self.needsDiscard):
            return "Wait for the current controller operation to finish."
        controller = self.currentGpa6
        if intent == Intent.FACTORY_RESET and (not controller or not controller.canFactoryReset or app.screen.busy):
            return "Wait for the selected controller before Factory Reset."
        if controller is not None and intent in (Intent.SLOT, Intent.RELOAD):
            if not controller.canReload or (intent == Intent.SLOT and not controller.ready):
                return "Wait for the selected controller."
        elif intent in (Intent.RESET, Intent.RESET_ALL, Intent.SLOT, Intent.IMPORT):
            if not app.padReady or app.profile.reloadRequired:
                return "Reload the selected controller before continuing."
        if intent == Intent.GPA6_RESTORE and (not controller or not controller.canRestore):
            return "Review the backup on the selected controller before restoring."
        if intent == Intent.RESTORE and (not controller or not controller.ready):
            return "Select the controller before restoring a library entry."
        return ""

    def _cancel_restore(self, review):
        if review and review.intent == Intent.RESTORE:
            self.app.library.cancelReview(review.destination)

    def _retire(self):
        previous, self._review = self._review, None
        self._cancel_restore(previous)

    def _target(self):
        return self.app.devices.pad, self.app.selection.generation, self.currentGpa6

    def _prepare(self, intent, destination="", configure=False):
        self._number += 1
        number = self._number
        # Committing focused text may change the draft, never the pad
        # that a picker click or a write confirmation belongs to.
        target = self._target()
        self.finishInput.emit()
        if self._number != number or target != self._target():
            return 0
        self._retire()
        if self._number != number or target != self._target():
            return 0
        reason = self._blocked(intent)
        if reason:
            self.app.device.error = reason
        else:
            self._review = Review(number, self._draft(), intent, destination, configure)
        self.reviewChanged.emit()
        # A listener can open another prompt before this call returns.
        return number if self._valid(number) else 0

    @Slot(str, result=int)
    def prepare(self, intent):
        if intent not in (Intent.CLOSE, Intent.IMPORT, Intent.RESET, Intent.RESET_ALL):
            return 0
        return self._prepare(Intent(intent))

    @Slot(int, result=int)
    def reviewRestore(self, library_review):
        if not self.app.library.validReview(library_review):
            return 0
        number = self._prepare(Intent.RESTORE, library_review)
        if not number:
            self.app.library.cancelReview(library_review)
        return number

    @Slot(Gpa6Controller, int, result=int)
    def reviewGpa6Restore(self, owner, revision):
        if owner is None or owner is not self.currentGpa6 or revision != owner.revision:
            return 0
        return self._prepare(Intent.GPA6_RESTORE, revision)

    def _can_write(self, edit):
        controller = self.currentGpa6
        return (controller is not None and edit.controller is controller
                and controller.can_write(lighting=edit.lighting, save=edit.save))

    @Slot(Gpa6Controller, bool, bool, result=int)
    def requestGpa6Write(self, controller, lighting, save):
        edit = Gpa6Write(controller, lighting, save)
        if not self._can_write(edit):
            return 0
        return self._prepare(Intent.GPA6_WRITE, edit)

    @Slot(Gpa6Controller, int, result=int)
    def requestGpa6Profile(self, controller, slot):
        if controller is None or controller is not self.currentGpa6:
            return 0
        return self.requestProfile(slot)

    @Slot(Gpa6Controller, result=int)
    def requestFactoryReset(self, controller):
        if controller is None or controller is not self.currentGpa6:
            return 0
        return self._prepare(Intent.FACTORY_RESET)

    @Slot(int, result=int)
    def requestProfile(self, slot):
        """One zero-based picker contract. Reload uses -1."""
        controller = self.currentGpa6
        profile = self.app.profile
        count = 4 if controller else profile.slots.count
        current = controller.session.slot if controller else profile.cfgId if profile.loaded else -1
        if slot not in range(-1, count) or (slot >= 0 and slot == current):
            return 0
        intent = Intent.RELOAD if slot < 0 else Intent.SLOT
        number = self._prepare(intent, slot)
        if number and not self.requiresConfirmation:
            self.proceed(number)
            return 0
        return number

    def _eligible(self, review):
        if not review.matches(self._number, self._draft()) or self._blocked(review.intent):
            return False
        if review.intent == Intent.GPA6_WRITE:
            return self._can_write(review.destination)
        if review.intent == Intent.GPA6_RESTORE:
            return review.destination == review.draft.gpa6_revision
        return review.intent != Intent.RESTORE or self.app.library.validReview(review.destination)

    def _valid(self, number):
        review = self._review
        return review is not None and review.number == number and self._eligible(review)

    @Property(int, notify=reviewChanged)
    def validReview(self):
        review = self._review
        return review.number if review and self._valid(review.number) else 0

    @Property(bool, notify=reviewChanged)
    def requiresConfirmation(self):
        return self._review is not None and (self._review.intent == Intent.FACTORY_RESET
                                             or self._review.draft.losses(self._review.intent).needs_confirmation)

    @Property(str, notify=reviewChanged)
    def warning(self):
        return self._review.draft.losses(self._review.intent).message if self._review else ""

    def _consume(self, number):
        if not self._valid(number):
            return False
        review, self._review = self._review, None
        self.reviewChanged.emit()
        # Qt can synchronously change the draft, connection or write gates,
        # or prepare and dismiss a new review. Recheck even for quit.
        if not self._eligible(review):
            self._cancel_restore(review)
            return False
        return True

    @Slot(int)
    def cancel(self, number):
        if self._review and number == self._review.number:
            self._retire()
            self.reviewChanged.emit()

    @Slot(int)
    def proceed(self, number):
        """Dispatch the reviewed destination, independent of any later row or tab."""
        review = self._review
        if not self._consume(number):
            return
        intent, target = review.intent, review.destination
        controller = review.draft.controller
        if intent == Intent.GPA6_WRITE:
            controller.write(lighting=target.lighting, save=target.save, revision=review.draft.gpa6_revision)
        elif intent == Intent.RELOAD:
            if controller:
                self.app.editing.reload_profile(controller, review.draft.gpa6_revision)
            else:
                self.app.reload()
        elif intent == Intent.SLOT:
            if controller:
                controller.switch(target, review.draft.gpa6_revision)
            else:
                self.app.profile.select(target)
        elif intent == Intent.RESET:
            self.app.profile.resetToFactory()
        elif intent == Intent.RESET_ALL:
            self.app.profile.resetAllProfiles()
        elif intent == Intent.RESTORE:
            self.app.library.restore(target)
        elif intent == Intent.IMPORT and target:
            self.app.profile.restore(target)
        elif intent == Intent.GPA6_RESTORE:
            controller.restore(review.draft.gpa6_revision)
        elif intent == Intent.FACTORY_RESET:
            controller.factory_reset(review.draft.gpa6_revision)

    @Slot(int, QUrl, result=int)
    def requestImport(self, number, url):
        # A file picker can outlive its original slot, revision or connection.
        if (not self._review or self._review.intent != Intent.IMPORT
                or not self._consume(number) or not url.isLocalFile()):
            return 0
        number = self._prepare(Intent.IMPORT, url.toLocalFile())
        if number and not self.requiresConfirmation:
            self.proceed(number)
            return 0
        return number

    def selectDevice(self, row, configure):
        selector = self.app.devices.replacement_pad(row)
        if not selector:
            self.finishInput.emit()
            if self._review:
                self.cancel(self._review.number)
            if self.app.library.restoring:
                self.app.device.error = self._blocked(Intent.PAD)
                return
            self._select_device(row, configure)
            return
        if self._prepare(Intent.PAD, selector, configure):
            if self.requiresConfirmation:
                self.app.confirmPadRequested.emit(selector, configure)
            else:
                self.confirmPad(selector, configure, self.app.draftRevision)

    def confirmPad(self, selector, configure, revision):
        review = self._review
        if (not review or review.intent != Intent.PAD or review.destination != selector
                or review.configure != configure or review.draft.revision != revision
                or not self._consume(review.number)):
            return
        row = self.app.devices.selectable_pad_row(selector)
        if row < 0:
            self.app.device.error = "Cannot identify the chosen controller. Your edits have been kept."
            return
        self._select_device(row, configure)

    def requestQuit(self, show_window):
        number = self._prepare(Intent.CLOSE)
        if not number:
            show_window()
        elif self.requiresConfirmation:
            show_window()
            self.app.confirmQuitRequested.emit()
        else:
            self.confirmClose(number)

    @Slot(int, result=bool)
    def confirmClose(self, number):
        review = self._review
        if not review or review.intent != Intent.CLOSE or not self._consume(number):
            return False
        self._quit = review
        self.app.quitConfirmed.emit(review.draft.revision)
        return True

    def quitReviewValid(self, revision):
        return bool(self._quit and self._quit.draft.revision == revision
                    and self._quit.draft == self._draft() and not self._blocked(Intent.CLOSE))
