# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Selected editor projection and single-use desktop navigation reviews."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement, QmlUncreatable

from .navigation_policy import BY_KEY, SECTIONS, Draft, Intent, NativeWrite, Review, Selection

QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1


@dataclass(frozen=True)
class MappingEditors:
    buttons: QObject
    macros: QObject
    triggers: QObject
    sticks: QObject
    mouse: QObject
    gyro: QObject
    tilt: QObject

    def arguments(self, key):
        primary = {"buttons": self.buttons, "macros": self.macros, "triggers": self.triggers,
                   "gyro": self.gyro, "sticks": self.sticks}
        paired = {"gyro": self.tilt, "sticks": self.mouse}
        properties = dict(editor=primary[key])
        if key in paired:
            properties["motion"] = paired[key]
        return properties


@QmlElement
@QmlUncreatable("Provided by App")
class Navigation(QObject):
    routesChanged = Signal()
    controllerRequested = Signal()
    reviewChanged = Signal()
    finishInput = Signal()

    def __init__(self, app, *, select_device):
        super().__init__(app)
        self.app = app
        self._select_device = select_device
        self._number = 0
        self._review = self._tray = None
        self._selection = self._selected()
        self._window_active = False
        apex, vader = app.profile, app.vader5
        vader.openRequested.connect(self.controllerRequested)
        self._native = MappingEditors(apex.nativeButtons, apex.nativeMacros, apex.nativeTriggers,
                                      apex.nativeSticks, apex.nativeMouse, apex.nativeGyro, apex.nativeTilt)
        self._vader = MappingEditors(vader.buttons, vader.macros, vader.triggers, vader.sticks,
                                     vader.mouse, vader.gyro, vader.tilt)
        for signal in (app.devices.currentChanged, app.screen.changed, app.xhaptics.playbackChanged):
            signal.connect(self._refresh)
        for signal in (app.draftRevisionChanged, app.padSelectionChanged, app.padReadyChanged,
                       app.profile.cfgIdChanged, app.profile.writingChanged, app.profile.filesChanged,
                       app.lighting.backendChanged, app.library.changed,
                       app.vader5.changed, app.devices.padChanged, app.screen.changed):
            signal.connect(self.reviewChanged)

    @Slot()
    def activate(self):
        """Automatic native reads begin only once the window is ready."""
        if not self._window_active:
            self._window_active = True
            self.app.vader5.targetChanged.connect(self.app.vader5.refreshOnConnect)

    @Slot()
    def leavePage(self):
        self.app.vader5.stopLive()

    def _selected(self):
        devices = self.app.devices
        return Selection(devices.currentKind, devices.currentCode, devices.currentVader5Gpa6,
                         devices.capabilities, self.app.screen.nativePanel, self.app.xhaptics.running)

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
        return [dict(key=s.key, name=s.label, icon=s.icon, visible=selected.visible(s),
                     page=selected.page(s)) for s in SECTIONS]

    @Property(str, notify=routesChanged)
    def kind(self):
        return self._selection.kind

    @Property(bool, notify=routesChanged)
    def pollController(self):
        return not self._selection.vader

    @Slot(str, str, result=str)
    def nextSection(self, current, previous_kind):
        return self._selection.next_section(current, previous_kind)

    @Slot(str, result="QVariantMap")
    def pageProperties(self, key):
        section = BY_KEY[key]
        if self._selection.page(section) == section.page:
            return {}
        return dict(sectionId=key, label=section.label, pad=self.app.vader5)

    @Slot(str, result=str)
    def featureName(self, key):
        section = BY_KEY.get(key)
        return (section.feature or section.vader_page) if section else ""

    @Slot(str, result="QVariantMap")
    def featureProperties(self, key):
        """Pass concrete editor objects once, so leaving pages cannot retarget."""
        if not self.featureName(key):
            return {}
        if BY_KEY[key].vader_page:
            return dict(pad=self.app.vader5)
        selected = self._vader if self._selection.vader else self._native
        return selected.arguments(key)

    def _draft(self):
        app, profile, lights, vader = self.app, self.app.profile, self.app.lighting, self.app.vader5
        slots = app.devices.capabilities.get("factory_lighting_slots", ())
        return Draft(app.devices.pad, app.selection.generation, app.draftRevision, profile.cfgId,
                     vader.revision, profile.modelCode, profile.dirty, lights.dirty, vader.dirty,
                     not profile.apex6 and profile.saveNeeded,
                     not profile.apex6 and lights.saveNeeded, profile.cfgId in slots,
                     profile.generation, lights.revision)

    @property
    def stagedChanges(self):
        draft = self._draft()
        return draft.profile_staged or draft.lighting_staged

    @property
    def needsDiscard(self):
        return self._draft().losses(Intent.CLOSE).needs_confirmation

    def _blocked(self, intent):
        app = self.app
        if intent in (Intent.CLOSE, Intent.TRAY) and app.screen.busy:
            return "Wait for the screen upload to finish before quitting."
        if app.library.restoring:
            return "Wait for the profile restore to finish."
        if app.profile.macroReviewId:
            return "Choose whether to keep or clear the current macros, or cancel the import."
        if app.vader5.writing:
            return "Wait for the Vader 5 Pro write to finish."
        if app.vader5.busy and (intent == Intent.PAD or self.needsDiscard):
            return "Wait for the Vader 5 Pro operation to finish."
        if app.profile.writing or app.lighting.writing or app.profile.fileBusy:
            return "Wait for the current write to finish."
        if intent in (Intent.RESET, Intent.RESET_ALL, Intent.SLOT, Intent.IMPORT, Intent.RESTORE):
            if not app.padReady or app.profile.reloadRequired:
                return "Reload the selected controller before continuing."
        if intent == Intent.SLOT and app.profile.apex6 and not app.profile.canApply:
            return "Reload the running profile before switching."
        if intent == Intent.VADER_SLOT and not app.vader5.editable:
            return "Wait for the selected controller."
        if intent == Intent.VADER_RELOAD and not app.vader5.canReload:
            return "Wait for the selected controller."
        if intent == Intent.VADER_RESTORE and (not app.vader5.restoreInfo or app.vader5.dirty
                                              or app.vader5.busy or not app.vader5.available):
            return "Review the backup on the selected controller before restoring."
        if intent == Intent.RESTORE and app.devices.currentIsDock:
            return "Select the controller before restoring a library entry."
        return ""

    def _cancel_restore(self, review):
        if review and review.intent == Intent.RESTORE:
            self.app.library.cancelReview(review.destination)

    def _retire(self):
        previous, self._review = self._review, None
        self._cancel_restore(previous)

    def _prepare(self, intent, destination="", configure=False):
        self._number += 1
        number = self._number
        self.finishInput.emit()
        if self._number != number:
            return 0
        self._retire()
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
        if intent not in (Intent.CLOSE, Intent.IMPORT, Intent.RESET, Intent.RESET_ALL, Intent.VADER_RESTORE):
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

    def _can_write(self, edit):
        app = self.app
        if app.devices.currentIsDock or app.vader5.available != edit.vader:
            return False
        if edit.vader:
            pad = app.vader5
            if not pad.editable:
                return False
            if edit.lighting:
                return edit.save or pad.lightingDirty
            return not pad.macros.draftDirty and not pad.mappingIssue and (edit.save or pad.profileDirty)
        profile = app.profile
        if not (app.padReady and profile.apex6 and profile.canApply):
            return False
        if edit.lighting:
            return app.lighting.canWrite and (edit.save or app.lighting.dirty)
        return not profile.nativeMacros.draftDirty and (edit.save or profile.dirty)

    @Slot(bool, bool, bool, result=int)
    def requestNativeWrite(self, vader, lighting, save):
        edit = NativeWrite(vader, lighting, save)
        if not self._can_write(edit):
            return 0
        return self._prepare(Intent.NATIVE_WRITE, edit)

    @Slot(int, result=int)
    def reviewVaderSlot(self, slot):
        if slot not in range(1, 5) or slot == self.app.vader5.slot:
            return 0
        return self._prepare(Intent.VADER_SLOT, slot)

    @Slot(int, result=int)
    def requestProfile(self, slot):
        """Return a review ID only when the view must ask before continuing."""
        profile = self.app.profile
        if slot not in range(-1, profile.slots.count) or (slot == profile.cfgId and slot >= 0 and profile.loaded):
            return 0
        intent = Intent.RELOAD if slot < 0 else Intent.SLOT
        number = self._prepare(intent, slot)
        if number and not self.requiresConfirmation and not (profile.apex6 and intent == Intent.SLOT):
            self.proceed(number)
            return 0
        return number

    @Slot(result=int)
    def requestVaderReload(self):
        number = self._prepare(Intent.VADER_RELOAD)
        if number and not self.requiresConfirmation:
            self.proceed(number)
            return 0
        return number

    def _eligible(self, review):
        if not review.matches(self._number, self._draft()) or self._blocked(review.intent):
            return False
        if review.intent == Intent.NATIVE_WRITE:
            return self._can_write(review.destination)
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
        return self._review is not None and self._review.draft.losses(self._review.intent).needs_confirmation

    @Property(str, notify=reviewChanged)
    def warning(self):
        return self._review.draft.losses(self._review.intent).message if self._review else ""

    @Slot(int, result=bool)
    def confirmClose(self, number):
        return bool(self._review and self._review.intent == Intent.CLOSE and self._consume(number))

    def _consume(self, number):
        if not self._valid(number):
            return False
        review, self._review = self._review, None
        self.reviewChanged.emit()
        # Qt can synchronously change the draft, connection or write gates,
        # or prepare and dismiss a new review. Recheck even for close/tray.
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
        if intent == Intent.NATIVE_WRITE:
            if target.vader:
                pad = self.app.vader5
                write = pad.writeLighting if target.lighting else pad.writeProfile
                write(review.draft.vader_revision, target.save)
            else:
                editor = self.app.lighting if target.lighting else self.app.profile
                editor.write(target.save)
        elif intent == Intent.RELOAD:
            self.app.reload()
        elif intent == Intent.SLOT:
            self.app.profile.select(target)
        elif intent == Intent.RESET:
            self.app.profile.resetToFactory()
        elif intent == Intent.RESET_ALL:
            self.app.profile.resetAllProfiles()
        elif intent == Intent.RESTORE:
            self.app.library.restore(target)
        elif intent == Intent.IMPORT and target:
            self.app.profile.restore(target)
        elif intent == Intent.VADER_RELOAD:
            self.app.vader5.reload(review.draft.vader_revision)
        elif intent == Intent.VADER_SLOT:
            self.app.vader5.switchSlot(review.draft.vader_revision, target)
        elif intent == Intent.VADER_RESTORE:
            self.app.vader5.restore(review.draft.vader_revision)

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

    def requestTrayQuit(self, show_window):
        number = self._prepare(Intent.TRAY)
        if not number:
            show_window()
        elif self.requiresConfirmation:
            show_window()
            self.app.confirmTrayQuitRequested.emit()
        else:
            self.confirmTrayQuit(number)

    @Slot(int)
    def confirmTrayQuit(self, number):
        review = self._review
        if review and review.intent == Intent.TRAY and self._consume(number):
            self._tray = review
            self.app.trayQuitConfirmed.emit(review.draft.revision)

    def trayReviewValid(self, revision):
        return bool(self._tray and self._tray.draft.revision == revision
                    and self._tray.draft == self._draft() and not self._blocked(Intent.TRAY))
