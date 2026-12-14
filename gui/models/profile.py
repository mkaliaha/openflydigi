# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Profile state: the four slots, the open config, and the edits to it.

Buttons, vibration and triggers all live in the same profile blob, so they are
three views onto one `MappingConfig` rather than three pieces of independent
state -- that is why they share a dirty flag and a write button.

Dirty is derived, not tracked: the edited blob compared against what the pad
last gave us. The widget code needed a `_loading` guard because setting a
widget fired its own change signal straight back into the config; nothing here
writes back on refresh, so the guard is gone.
"""
from dataclasses import replace

from ..jobs.requests import ApexSwitch, LegacyProfileWrite, LegacyReset, LegacySwitchCopy, ProfileWrite

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement
from flydigi.application.legacy_import import MacroChoice
from flydigi.application.legacy_profiles import EditorSnapshot
from flydigi.codecs import legacy
from flydigi.codecs.gpa6 import blocks, migration, rules
from flydigi.codecs.gpa6.profiles import ProfileConfig
from flydigi.codecs.legacy import keys as legacy_keys
from flydigi.codecs.legacy import layout
from flydigi.domain.native import EditResult, Snapshot
from flydigi.domain.sessions import EditSession, Observation, Recovery, Review
from .apex6_buttons import Apex6ButtonsModel
from .apex6_analog import Apex6AnalogModel
from .apex6_macros import Apex6MacrosModel
from .apex6_haptics import Apex6HapticsModel
from .apex6_gyro import Apex6GyroModel
from .apex6_motion_mapping import Apex6MotionMappingModel
from .legacy_controls import KeyMapModel, MotionModel, StickModel
from .legacy_feedback import TriggerModel, VibrationModel
from .profile_common import key_label
from .profile_files import FileRequest, ProfileFiles
from .profile_list import ProfileListModel
from .macros import MacroModel

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "Apex5"
QML_IMPORT_MAJOR_VERSION = 1


def local_path(where):
    """Accept either a plain path or the file:// URL a QML FileDialog hands back."""
    text = str(where)
    if text.startswith("file:"):
        return QUrl(text).toLocalFile()
    return text

# The pad stores a profile title as 20 bytes of UTF-16 and truncates anything
# longer without saying so. Enforced here rather than in a text field, so the
# limit holds whatever sets the title.
TITLE_MAX_CHARS = layout.TITLE_BYTES // 2


@QmlElement
class ProfileModel(QObject):
    """The open profile, and the edits held against it.

    Edits live only in the open config, so selecting another slot drops them --
    the same behaviour the widget app had.
    """

    cfgIdChanged = Signal()
    titleChanged = Signal()
    dirtyChanged = Signal()
    editsChanged = Signal()  # excludes the periodic active-slot notification
    loadedChanged = Signal()
    profileReplacing = Signal()
    writingChanged = Signal()

    # These mirror the worker's slot signatures exactly, so wiring is a
    # straight connect with no adapter in between.
    writeRequested = Signal(object)  # LegacyProfileWrite
    apex6WriteRequested = Signal(object)  # ProfileWrite
    loadRequested = Signal(int)
    loadCurrentRequested = Signal(object)
    resetRequested = Signal(object)      # LegacyReset
    switchCopyRequested = Signal(object) # LegacySwitchCopy
    filesChanged = Signal()
    restoreFailed = Signal(str)
    saveRefused = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._session = EditSession()
        self._restoring = False
        self._files = ProfileFiles(self)
        self._files.finished.connect(self._finish_file)
        self._file_request = None
        self._macro_review = None
        self._review_id = 0
        self._edited = None
        self._current_read = None
        self._background_read = None
        self._queued_slot = None
        self._finishing_switch = None
        self._reload_revision = None
        self._reading_slot = None
        # Which pad's buttons these pages are editing. The Apex 5 until told
        # otherwise, because that is the only model this project drives and a
        # window with no device chosen yet still has to draw something.
        self._model_code = "k5"
        self._slots = ProfileListModel(self)
        self._keys = KeyMapModel(self)
        self._macros = MacroModel(self)
        self._vibration = VibrationModel(self)
        self._triggers = TriggerModel(self)
        self._sticks = StickModel(self)
        self._motion = MotionModel(self)
        self._native_buttons = Apex6ButtonsModel(self)
        self._native_sticks = Apex6AnalogModel(self, "stick")
        self._native_triggers = Apex6AnalogModel(self, "trigger")
        self._native_macros = Apex6MacrosModel(self)
        self._native_haptics = Apex6HapticsModel(self)
        self._native_gyro = Apex6GyroModel(self)
        self._native_tilt = Apex6MotionMappingModel(self, "tilt_stick")
        self._native_mouse = Apex6MotionMappingModel(self, "stick_mouse")

    # -- which pad's buttons ------------------------------------------------
    #
    # A key list is a property of the model on the other end, not a constant:
    # the Apex 5 has no C and no Z, and every Vader declares both. Anything
    # that walks "every key" -- the remap table, the gyro's enable-key picker,
    # the macro binder, reset-all -- has to walk that pad's keys or it reports
    # success over buttons it never touched.
    #
    # Held here rather than in each sub-model because they all already have a
    # reference to this one, and because one source of truth is what keeps the
    # table, the picker and the reset in step with each other.

    keysChanged = Signal()

    @property
    def padKeys(self):
        """The physical keys of the pad on screen, as backend key names.

        Not `keys`: that name is already the Q_PROPERTY handing QML the
        KeyMapModel, and shadowing it made every row count ask a list model for
        its length. Python-side only -- QML gets `keyLabels`.
        """
        return legacy_keys.keys_for(self._model_code)

    @Property(str, notify=keysChanged)
    def modelCode(self):
        return self._model_code

    @modelCode.setter
    def modelCode(self, code):
        """Set from the device picker's selection. See `App._pad_selected`.

        Nothing happens when the code has not moved, since every key-facing
        view rebuilds on this and switching between two Apex 5s must not.
        """
        code = code or "k5"
        if code == self._model_code:
            return
        self._model_code = code
        self._keys.modelChanged()
        self._macros.modelChanged()
        self._motion.keyNamesChanged.emit()
        self.keysChanged.emit()

    @Property(bool, notify=keysChanged)
    def apex6(self):
        return self._model_code == "k6"

    def clear(self, uid=""):
        """A new controller has its own active slot, cache and pending reads."""
        self._queued_slot = None
        self._finishing_switch = None
        self._retire_file()
        self._current_read = None
        self._reload_revision = None
        self._reading_slot = None
        self._session.select(uid)
        self._replace(None)
        self.writingChanged.emit()
        self._native_buttons.clear()
        self._native_sticks.clear()
        self._native_triggers.clear()
        self._native_haptics.refresh()
        self._native_gyro.refresh()
        self._native_tilt.refresh()
        self._native_mouse.refresh()
        self._slots.setCount(self._slots.count)
        self._slots.setActive(-1)
        self._slots.setCurrent(-1)
        self._slots.setDirtySlot(-1)
        self.cfgIdChanged.emit()
        self.loadedChanged.emit()
        self.titleChanged.emit()
        self.markChanged()

    @property
    def _legacy_pending(self):
        token = self._session.request
        return token if isinstance(token, LegacyProfileWrite) else None

    @property
    def _native_pending(self):
        token = self._session.request
        return token if isinstance(token, ProfileWrite) else None

    @property
    def _maintenance_pending(self):
        token = self._session.request
        return token if isinstance(token, (LegacyReset, LegacySwitchCopy)) else None

    def _snapshot(self):
        return self._edited.freeze() if self.apex6 else legacy.pack_config(self._edited)

    @Slot(int)
    def loadFailed(self, cfg_id):
        self._finish_read(cfg_id)

    def _finish_read(self, cfg_id):
        if self._reading_slot != cfg_id:
            return
        self._reading_slot = None
        if not self.reloadRequired and self._current_read is None and self._session.slot != cfg_id:
            self._request_slot()

    def cancelSelection(self):
        """Do not enqueue a follow-up read on a disconnected handle."""
        self._queued_slot = None
        self._retire_file()
        self._current_read = None
        self._reading_slot = None
        self._reload_revision = None
        writing = self.writing
        self._finishing_switch = None
        self._session.select(self._session.uid, retain=True)
        self._slots.setActive(-1)
        if writing:
            self._session.failed(dispatched=True)
            self.writingChanged.emit()
        self.cfgIdChanged.emit()

    def _request_slot(self):
        # Reading is also the switch. Coalesce clicks while one is in
        # flight, then issue only the final choice if it is still needed.
        if self._reading_slot is None:
            self._reading_slot = self._session.slot
            self.loadRequested.emit(self._session.slot)

    @Property(bool, notify=cfgIdChanged)
    def reloadRequired(self):
        return self._session.recovery in (Recovery.RELOAD, Recovery.CONFLICT)

    @Property(bool, notify=cfgIdChanged)
    def verifyRequired(self):
        # A failed poll leaves automatic verification available. A known
        # conflict also allows Check again, but never a timer-driven read.
        return self.apex6 and self._session.recovery in (Recovery.VERIFY, Recovery.CONFLICT)

    @Slot()
    def checkAgain(self):
        """Only a matching active profile can reauthorize a retained draft."""
        if (self.verifyRequired and self.loaded and not self.writing and not self.refreshing
                and not self._restoring and self._reading_slot is None):
            self._request_current(background=True)

    def requireReload(self, cfg_id):
        # A second picker click changes cfgId while the first A2 is still
        # outstanding. An uncertain reply must cancel the queued switch too.
        if cfg_id not in (self._session.slot, self._reading_slot):
            return False
        self._session.failed(dispatched=True)
        self.cancelSelection()
        self.setActive(-1)
        return True

    @Property(bool, notify=cfgIdChanged)
    def refreshing(self):
        return self._current_read is not None or self._reload_revision is not None

    def reloadActive(self, cfg_id, *, retain=False):
        """Read the native active slot without switching back to a cached one."""
        if self._restoring or self._current_read is not None or self._reading_slot is not None:
            return  # The outstanding read already includes the whole profile.
        if retain or self.reloadRequired or self.dirty or self.saveNeeded:
            # A second failure must not cost the user their local drafts.
            self._request_current()
            return
        self._slots.forget()
        self._session.active = cfg_id
        self._slots.setActive(cfg_id)
        self._load(cfg_id, current=True)

    def observeNative(self, state, *, lighting_dirty):
        """Follow the running profile without issuing a slot selection."""
        if self.reviewedSnapshot is None or self._restoring or self._reading_slot is not None:
            return
        observation = self._session.observe_native(
            state, mapping_crc=rules.from_info(self.reviewedSnapshot.source()).verify_mapping_crc,
            independent=frozenset({4}) if lighting_dirty else frozenset())
        if observation == Observation.AWAY:
            self.setActive(self._session.active)
        elif observation == Observation.READ:
            self._request_current(background=True)
            if self.refreshing:
                self.setActive(state[0])

    def apex6LightingWritten(self, result: EditResult, uid):
        # Lighting has its own draft owner. Here block 4 tracks reviewed
        # controller bytes needed for the next guarded whole-profile write.
        if (self.nativeConfig is None or self._session.slot != result.slot
                or self._session.uid != uid or self._session.baseline is None):
            return
        observed = result.after
        if observed is None:
            current = ProfileConfig.thaw(self._session.baseline)
            current.lighting = bytes(result.data)
            observed = current.freeze()
        self._verified_native(observed, submitted=self._session.draft, written=(4,),
                              saved=result.save_acknowledged, before=result.before)

    def _verified_native(self, observed, *, submitted, written, saved, before=None):
        slot = self._session.slot
        if (observed.slot != slot or observed.uid != self._session.uid
                or (before is not None and (before.slot, before.uid) != (slot, self._session.uid))):
            self.requireReload(slot)
            return False
        merge = self._session.verified_native(observed, submitted=submitted,
                                              written=written, before=before)
        self._session.saved = saved
        # A domain has a single owner. Never copy offsets out of a second
        # XMUL draft, even if a save also converted its format.
        self._edited = ProfileConfig.thaw(merge.draft)
        if merge.conflicting:
            self.setActive(-1)
        if 5 in merge.replaced:
            self._discard_motion_drafts()
        if merge.replaced.intersection((5, 6)):
            self._refresh_native()
        self._slots.setStored(slot, observed, self.title)
        self.markChanged()
        return True

    @property
    def nativeConfig(self):
        return self._edited if self.apex6 else None

    allowNativeDisable = True

    @property
    def mappingFeaturesAvailable(self):
        package = self.nativeConfig
        return package is not None and blocks.supports_mapping_features(package.source["format_versions"][1])

    @Property(bool, notify=loadedChanged)
    def nativePlaybackLimits(self):
        return self.nativeConfig is not None and rules.from_info(self.nativeConfig.source).measured

    def mappingFeatureConfig(self):
        package = self.nativeConfig
        return migration.mapping_feature_config(package.mapping.blob, package.source["format_versions"][1], package.cfg_id)

    def setNativeMapping(self, config):
        if self.nativeConfig is not None and not self.reloadRequired:
            stored = self._session.baseline
            if stored is not None:
                migration.restore_draft_layout(config, ProfileConfig.thaw(stored).mapping)
            self._edited.mapping = config
            self._session.invalidate()
            self._refresh_native()
            self.markChanged()

    def setNativeHaptics(self, config):
        if self.nativeConfig is not None and not self.reloadRequired:
            # Publish both domains before notifying any of their shared views.
            self._edited.motors = config.motors
            self.setNativeMapping(config.mapping)

    @Property(Apex6ButtonsModel, constant=True)
    def nativeButtons(self):
        return self._native_buttons

    @Property(Apex6AnalogModel, constant=True)
    def nativeSticks(self):
        return self._native_sticks

    @Property(Apex6AnalogModel, constant=True)
    def nativeTriggers(self):
        return self._native_triggers

    @Property(Apex6MacrosModel, constant=True)
    def nativeMacros(self):
        return self._native_macros

    @Property(Apex6HapticsModel, constant=True)
    def nativeHaptics(self):
        return self._native_haptics

    @Property(Apex6GyroModel, constant=True)
    def nativeGyro(self):
        return self._native_gyro

    @Property(Apex6MotionMappingModel, constant=True)
    def nativeTilt(self):
        return self._native_tilt

    @Property(Apex6MotionMappingModel, constant=True)
    def nativeMouse(self):
        return self._native_mouse

    def _refresh_native(self):
        for editor in (self._native_buttons, self._native_sticks,
                       self._native_triggers, self._native_macros, self._native_haptics,
                       self._native_gyro, self._native_tilt, self._native_mouse):
            editor.refresh()

    def _discard_motion_drafts(self):
        self._native_tilt.discardDraft()
        self._native_mouse.discardDraft()

    @Property(bool, notify=writingChanged)
    def writing(self):
        return self._session.pending is not None or self._finishing_switch is not None

    @Slot(object)
    def apex6WriteFailed(self, request):
        if request is self._native_pending and self._session.finish(request) is not None:
            self.writingChanged.emit()

    def apex6Written(self, request, observed):
        """Install the actual conversion while preserving later domain edits."""
        if request is not self._native_pending or self._session.finish(request) is None:
            return False
        accepted = self.nativeConfig is not None and self._verified_native(
            observed, submitted=request.candidate, written=(5, 6), saved=request.save)
        self.writingChanged.emit()
        return accepted

    @Property("QStringList", notify=keysChanged)
    def keyLabels(self):
        """Every key of this pad, labelled, in the order a UI should show them."""
        return [key_label(key) for key in self.padKeys]

    # `config` is a plain attribute, not a Q_PROPERTY: MappingConfig is not a
    # QObject and has no business crossing into QML. The sub-models reach it
    # from Python only.
    @property
    def config(self):
        """The open config, to read from. See `edited` for writing to it."""
        # Legacy sub-models are deliberately inert until each editor has a
        # native adapter. The complete package still lives in this model.
        return None if self.apex6 else self._edited

    @property
    def generation(self):
        """How many times the open profile's bytes may have moved.

        What `Decodes` memoises against. It is deliberately an over-estimate --
        it counts writes handed out, not writes that changed anything -- because
        a cache that is dropped too often is slow and one that is kept too long
        is wrong.
        """
        return self._session.revision

    def edited(self):
        """The open config, to write to. Returns None when none is open.

        Handing the config out for writing is what invalidates every decode
        cached against it, so a mutator that goes through here cannot forget to
        invalidate. Readers use `config`; anything about to call a `set_*` uses
        this. The difference is load-bearing rather than stylistic, and a
        mutator that reads through `config` instead will leave stale values on
        screen until the next unrelated edit.
        """
        self._session.invalidate()
        return self.config

    def _replace(self, config):
        """Replace the entire profile, including child editor state.

        The generation moves *before* any notification goes out, because the
        emissions below reach QML synchronously: a binding that re-read during
        `_open` would otherwise be served the previous profile's cached decode
        as though it were current.
        """
        self._edited = config
        self._session.invalidate()
        # Explicit reload/profile/controller switches discard drafts;
        # reconnect with dirty edits never calls _replace.
        self._discard_motion_drafts()
        self._native_macros.clear()

    @Property(ProfileListModel, constant=True)
    def slots(self):
        return self._slots

    @Property(KeyMapModel, constant=True)
    def keys(self):
        return self._keys

    @Property(MacroModel, constant=True)
    def macros(self):
        return self._macros

    @Property(VibrationModel, constant=True)
    def vibration(self):
        return self._vibration

    @Property(TriggerModel, constant=True)
    def triggers(self):
        return self._triggers

    @Property(StickModel, constant=True)
    def sticks(self):
        return self._sticks

    @Property(MotionModel, constant=True)
    def motion(self):
        return self._motion

    @Property(int, notify=cfgIdChanged)
    def cfgId(self):
        return self._session.slot

    @Property(bool, notify=loadedChanged)
    def loaded(self):
        return self._edited is not None

    @Property(bool, notify=dirtyChanged)
    def dirty(self):
        """Whether the open profile or a native macro draft has unapplied edits.

        Drafts count toward reconnect preservation. Only Update macro
        validates and installs the new recording in the profile.

        **A field, and it used to be an 840-byte compare per read.** Derived
        state is still the right design -- nothing has to remember to set a flag
        -- but deriving it inside the getter meant every reader paid for it, and
        the readers are not few: `hint` consults it, `ProfileFooter` reads it
        three times, and the footer is on seven pages that are all alive at
        once. `_recompute_dirty` does the comparison once, where the bytes move.
        """
        return self._session.dirty

    def _recompute_dirty(self):
        draft = self._snapshot() if self._edited is not None and self._session.slot >= 0 else None
        self._session.edited(draft, child_dirty=bool(
            draft is not None and self.apex6 and self._native_macros.draftDirty))
        return self._session.dirty

    def setRestoreActive(self, active):
        self._restoring = active
        self.cfgIdChanged.emit()

    @property
    def reviewedSnapshot(self):
        return self._session.baseline if self.apex6 else None

    @Property(bool, notify=cfgIdChanged)
    def canSaveToFlash(self):
        """Whether committing to flash would reach the profile being edited.

        Command 166 carries a version and nothing else -- the SDK's
        SaveCurrentMappingConfigCommandFactory sets only array[5..6], while the
        slot-addressed variant is a different command (171, array[7] = cfgId).
        So 166 commits whichever config the pad is *running*. Opening a profile
        switches the pad to it, so the two usually agree -- but the pad has its
        own profile button, and the running slot can change underneath the app
        between status reads. Saving then would write the wrong slot to flash
        while reporting success.
        """
        # A late A1 can report the original slot without verifying the
        # retained native draft. Only a complete read clears recovery.
        return (self._session.slot >= 0 and self._session.slot == self._session.active
                and not self._restoring and not self.reloadRequired and not self.refreshing
                and (not self.apex6 or self._session.recovery == Recovery.NORMAL) and self.loaded)

    @Property(bool, notify=cfgIdChanged)
    def canApply(self):
        """Reading back an inactive profile would switch the controller."""
        return self.canSaveToFlash

    @Property(bool, notify=cfgIdChanged)
    def canEditXInputSlot(self):
        """Only the main bank supports single-slot reset and copy to Switch."""
        return self.canApply and self.config is not None and self.config.cfg_id == self.cfgId

    @Property(str, notify=dirtyChanged)
    def macroWarning(self):
        return self.config.macro_warning if self.config is not None else ""

    @Property(bool, notify=dirtyChanged)
    def saveNeeded(self):
        """Applied to the pad's memory, but not committed to flash.

        Distinct from `dirty`, and the reason saving is not simply "dirty" as
        well: once a change has been applied there is nothing left to apply,
        but it is still only in working memory and dies when the pad sleeps.
        Binding the save button to `dirty` made it impossible to keep a change
        you had just applied.
        """
        return self._edited is not None and not self._session.saved

    @Property(str, notify=titleChanged)
    def title(self):
        if self.apex6:
            return f"Profile {self._session.slot + 1}" if self._edited else ""
        return self._edited.title if self._edited else ""

    @title.setter
    def title(self, value):
        if self.apex6:
            return
        value = str(value)[:TITLE_MAX_CHARS]
        if self._edited is None or self._edited.title == value:
            return
        self.edited().title = value
        self.titleChanged.emit()
        self.markChanged()

    @Property(int, constant=True)
    def titleMaxChars(self):
        return TITLE_MAX_CHARS

    @Property(str, notify=dirtyChanged)
    def hint(self):
        if self.apex6:
            if self.verifyRequired:
                return f"Check again with Profile {self.cfgId + 1} active, or discard and reload."
            return ("Reload from pad to verify the active profile." if self.reloadRequired else
                    "Select a profile to read it." if not self.loaded else
                    "Switch back on the pad to recheck your edits, or reload." if not self.canSaveToFlash else
                    "Update or discard the draft on the Macros page before applying." if self._native_macros.draftDirty else
                    "Unapplied edits. Applied changes may persist without saving." if self.dirty else
                    "Applied changes may persist without saving. Save commits the active profile.")
        if isinstance(self._maintenance_pending, LegacySwitchCopy):
            return "Copying to Switch…"
        if isinstance(self._maintenance_pending, LegacyReset):
            return "Restoring factory settings…"
        if self.reloadRequired:
            return "Profile state unverified. Reload from the controller before editing."
        if self._edited is None:
            return "Reading this profile from the pad…"
        if self._legacy_pending is not None:
            return "Saving profile…" if self._legacy_pending.save else "Applying profile…"
        if not self.canSaveToFlash:
            return ("Reload from pad or switch back to the edited profile. "
                    "The pad commits whichever profile it is running.")
        if self.modelCode == "f5" and (self.dirty or self.saveNeeded):
            return ("Apply stages changes in memory. Use Apply and save for macro playback."
                    if self.dirty else "In memory only. Use Apply and save for macro playback.")
        if self.dirty:
            return ("Unsaved changes. Apply takes effect now; "
                    "saving also keeps it across a power cycle.")
        if self.saveNeeded:
            return "In memory only. Changes are lost when the pad sleeps or switches profiles. Save to keep them."
        return "Matches what is on the pad."

    # -- selection and loading ---------------------------------------------

    @Slot(int)
    def setSlotCount(self, count):
        self._slots.setCount(count)

    @Slot(int)
    def select(self, cfg_id):
        if self.apex6:
            if cfg_id not in range(self._slots.count):
                return
            if isinstance(self._current_read, ApexSwitch):
                self._queued_slot = cfg_id
            elif self.canApply and not self.writing and cfg_id != self.cfgId:
                # Do not discard either editor before a verified readback.
                self._request_current(switch=ApexSwitch(self.reviewedSnapshot, cfg_id))
            return
        if self._restoring or self.reloadRequired or self.writing:
            return
        self._load(cfg_id, current=False)

    def finishSelection(self, request):
        """Release both editors together after installing the switch result."""
        if request is None or request is not self._finishing_switch:
            return
        self._finishing_switch = None
        slot, self._queued_slot = self._queued_slot, None
        if slot is not None:
            self.select(slot)
        if not self.writing:
            self.writingChanged.emit()

    def _load(self, cfg_id, *, current):
        cfg_id = int(cfg_id)
        if not 0 <= cfg_id < self._slots.count:
            return
        # Re-selecting the open profile would rebuild it from the cached blob
        # and throw away every unsaved edit -- silently, with no device traffic
        # to hint at it. A radio delegate emits clicked() even for the row that
        # is already checked, and the keyboard reaches it too, so this is one
        # stray click away rather than a corner case.
        #
        # The "is it cached" test is load-bearing: `forget()` clears the cache
        # and then re-selects the same id on purpose, and a bare id comparison
        # would turn "Reload from pad" into a no-op.
        if (cfg_id == self._session.slot and self._edited is not None
                and self._slots.stored(cfg_id) is not None):
            return
        self._retire_file()
        if not current:
            self._current_read = None
        self._reload_revision = None
        self._session.browse(cfg_id)
        self.writingChanged.emit()
        self._slots.setCurrent(cfg_id)
        self.cfgIdChanged.emit()
        # A picker click must reach the pad to activate the chosen profile.
        # During a native refresh, the snapshot supplies the running slot,
        # which can change on the pad after the last status reply.
        self._replace(None)
        self._recompute_dirty()
        self.loadedChanged.emit()
        # The title has just become "" -- without this the name field goes on
        # showing the profile the user has navigated away from.
        self.titleChanged.emit()
        self.dirtyChanged.emit()
        if current:
            self._request_current()
        else:
            self._request_slot()

    def _request_current(self, *, background=False, switch=None):
        # A slot number alone cannot distinguish reads across a reconnect
        # or a round trip through another controller.
        self._reload_revision = self.generation if self.loaded else None
        self._current_read = switch if switch is not None else object()
        self._background_read = self._current_read if background else None
        if switch is not None:
            self._session.submit(switch)
            self.writingChanged.emit()
        self.cfgIdChanged.emit()
        self.loadCurrentRequested.emit(self._current_read)

    def _open(self, blob, raw):
        config = ProfileConfig.thaw(blob) if self.apex6 else legacy.unpack_config(blob, raw)
        self._session.opened(blob, self._session.slot, raw,
                             contents=None if self.apex6 else legacy.profile_contents(config))
        self._replace(config)
        self.loadedChanged.emit()
        self.titleChanged.emit()
        self._keys.refresh()
        self._macros.refresh()
        self._vibration.refresh()
        self._triggers.refresh()
        self._sticks.refresh()
        self._motion.refresh()
        self._refresh_native()
        self.markChanged()

    @Slot()
    def forget(self, *, retain=False):
        """Refresh from the running slot. Never dispatch a cached selection."""
        if (self._restoring or self._maintenance_pending is not None
                or self._current_read is not None or self._reading_slot is not None):
            return
        self._retire_file()
        if self.writing:
            self._session.pending = None
            self.writingChanged.emit()
        # A failed read must leave a reviewed draft recoverable. The old
        # slot below is only a placeholder until the live snapshot arrives.
        if retain or self.reloadRequired or self.dirty or self.saveNeeded or self._session.slot < 0:
            self._request_current()
            return
        self._slots.forget()
        self._load(self._session.slot, current=True)

    @Slot(int, object, str)
    def profileLoaded(self, raw, blob, title):
        if isinstance(blob, Snapshot) != self.apex6:
            return
        if self.apex6 and (blob.slot != raw or (self._session.uid and blob.uid != self._session.uid)):
            return
        # The picker shows 0–3 even when the response came from bank 4–7.
        # The draft, staged edits and writes must retain that exact bank.
        cfg_id = raw if self.apex6 else legacy.logical_slot(raw)
        if self.writing or (self._current_read is not None and not self.apex6):
            return
        if self.reloadRequired and not self.apex6 and self._reading_slot != cfg_id:
            self._finish_read(cfg_id)
            return
        if cfg_id == self.cfgId:
            self._current_read = None
            self._reload_revision = None
        self._slots.setStored(cfg_id, blob, title)
        self._finish_read(cfg_id)
        if cfg_id == self._session.slot:
            self._open(blob, raw)
            self.cfgIdChanged.emit()

    def currentProfileLoaded(self, request, config, *, newer_lighting=False, lighting_dirty=False):
        if request is None or request is not self._current_read:
            return False
        if isinstance(request, ApexSwitch):
            if self._session.finish(request) is None:
                return False
            # The coordinator still needs to install the matching lights.
            # A synchronous writingChanged handler could otherwise edit
            # the previous profile after its revision was already checked.
            self._finishing_switch = request
            # Uncertain A2 results revoke this request before completion.
            # A definite refusal leaves the original drafts untouched.
            if config is None:
                # The next picker click was approved for the same draft.
                # A later edit invalidates that approval, even on refusal.
                if newer_lighting or self.generation != self._reload_revision:
                    self._queued_slot = None
                self._current_read = self._reload_revision = None
                self.cfgIdChanged.emit()
                return False
            if config.slot != request.destination:
                self.requireReload(self.cfgId)
                return False
        self._current_read = None
        expected = Snapshot if self.apex6 else EditorSnapshot
        if (newer_lighting or not isinstance(config, expected) or config.uid != self._session.uid
                or (self._reload_revision is not None and self._reload_revision != self.generation)):
            self._reload_revision = None
            if request is self._background_read:
                self._background_read = None
                # Do not retry a stale snapshot as though the read timed out.
                self._session.failed(verification=True, conflict=config is not None)
            if self.verifyRequired:
                self.cancelSelection()
                self.setActive(-1)
            elif self.loaded or newer_lighting or (not self.apex6 and self.cfgId >= 0):
                self.requireReload(self._session.slot)
            else:
                self.cfgIdChanged.emit()
            return False
        self._reload_revision = None
        if request is self._background_read:
            self._background_read = None
            # Lighting has a separate editor on Apex. Include its draft
            # in the same conflict decision as the native Vader editor.
            review = self._session.review_external(config, verification=True,
                                                   independent=frozenset({4}) if lighting_dirty else frozenset())
            if review == Review.AWAY:
                self.setActive(self._session.active)
                return False
            if review == Review.CONFLICT:
                self.cancelSelection()
                self.setActive(-1)
                return False
            if review == Review.KEEP:
                self.cfgIdChanged.emit()
                return True
            if review == Review.MERGE:
                self.profileReplacing.emit()
                self._verified_native(config, submitted=None, written=(), saved=self._session.saved)
                self.cfgIdChanged.emit()
                return True
        if self.apex6 and self.loaded:
            # A user can start a gesture while the recovery copy is being
            # verified. Cancel it before installing another profile's data.
            self.profileReplacing.emit()
        cfg_id = config.slot
        if isinstance(config, EditorSnapshot):
            raw, blob, title = config.profile.raw, config.profile.packed, config.profile.title
        else:
            raw, blob, title = cfg_id, config, config.name
        self._slots.forget()
        self._session.slot = cfg_id
        self._slots.setCurrent(cfg_id)
        self._slots.setStored(cfg_id, blob, title)
        self._open(blob, raw)
        self.cfgIdChanged.emit()
        return True

    @Slot(int)
    def setActive(self, cfg_id):
        self._session.active = cfg_id
        self._slots.setActive(cfg_id)
        self.cfgIdChanged.emit()
        self.dirtyChanged.emit()
        # The first time we learn what the pad is running, open that one. It is
        # already loaded on the pad, so reading it switches nothing -- whereas
        # opening slot 0 by default would switch the pad away from the profile
        # in use and back again, for nothing.
        if self._session.slot < 0 and cfg_id >= 0 and self._maintenance_pending is None and not self.refreshing:
            self._load(cfg_id, current=self.apex6)

    # -- editing -----------------------------------------------------------

    def markChanged(self):
        """Recompute the derived dirty state. Called by every sub-model.

        Still emits unconditionally rather than only on a change: `saveNeeded`
        and `hint` are notified by the same signal and both move without `dirty`
        moving -- `finishWrite` is exactly that case.
        """
        self._slots.setDirtySlot(self._session.slot if self._recompute_dirty() else -1)
        if self._macro_review is not None and not self._matches_import(self._macro_review):
            self._retire_file()
        self.editsChanged.emit()
        self.dirtyChanged.emit()

    @Slot()
    def resetAll(self):
        config = self.edited()
        if config is None:
            return
        if config.macro_warning:
            self.saveRefused.emit(config.macro_warning)
            return
        for key in self.padKeys:
            config.set_mapping(key, None)
        self._keys.refresh()
        self._macros.refresh()
        self.markChanged()

    @Slot(bool)
    def write(self, save):
        if (self._edited is None or self._session.slot < 0 or self.writing or self._restoring
                or self.reloadRequired or self.fileBusy or self.macroReviewId):
            return
        if self.apex6 and self._native_macros.draftDirty:
            self.saveRefused.emit("Update or discard the draft on the Macros page before applying.")
            return
        # Refuse rather than commit the wrong slot -- see canSaveToFlash. The
        # guard is here and not only in the view because `write` is a public
        # slot; a view is not the last line of defence for something that
        # writes flash.
        if save and not self.canSaveToFlash:
            self.saveRefused.emit(
                "The pad commits whichever profile it is running, so this "
                "would save the wrong one. Switch the pad to this profile "
                "first, or choose Reload from pad.")
            return
        if not self.canApply:
            self.saveRefused.emit("The active profile changed. Reload before applying edits.")
            return
        previous = self._session.baseline or b""
        if self.apex6:
            if not isinstance(previous, Snapshot):
                self.saveRefused.emit("Reload the profile before applying edits.")
                return
            request = ProfileWrite(previous, self._snapshot(), bool(save))
            self._session.submit(request, request.candidate)
            self.writingChanged.emit()
            self.apex6WriteRequested.emit(request)
        else:
            request = LegacyProfileWrite(self._session.slot, self._snapshot(), previous, bool(save),
                                         self._session.uid, self._session.active, self.config.cfg_id)
            self._session.submit(request, request.blob)
            self.writingChanged.emit()
            self.dirtyChanged.emit()
            self.writeRequested.emit(request)

    def legacyBaseline(self, uid, raw):
        if (self.apex6 or not self.loaded or self.reloadRequired
                or (self._session.uid, self._session.raw) != (uid, raw)):
            return None
        return self._session.baseline

    def legacyLightingSaved(self, committed):
        # A lighting Save keeps the mapping tag and can only confirm the
        # reviewed mapping, never a draft edited while the job was queued.
        previous = self.legacyBaseline(committed.uid, committed.raw)
        if previous is None:
            return
        baseline = legacy.unpack_config(previous, committed.raw)
        if legacy.profile_contents(baseline) != legacy.profile_contents(committed.draft()):
            return
        self._session.verified_bytes(previous, saved=True)
        self.dirtyChanged.emit()

    def finishWrite(self, request, result, *, reload_required=False):
        """Only the submitted profile was written. Later edits stay in the draft."""
        # A reload or a picker change can supersede even a byte-identical write.
        if request is not self._legacy_pending or self._session.finish(request) is None:
            return False
        if reload_required or (result is not None and request.save and not result.saved):
            self.requireReload(request.cfg_id)
            if result is not None:
                self.saveRefused.emit("Profile save unconfirmed. Reload the controller before writing.")
            result = None
        if result is not None:
            submitted = legacy.unpack_config(result.verified or request.blob, request.raw)
            # 166 changes the version in the live profile. Advance the
            # baseline and the draft tag without replacing newer edits.
            if result.data_version is not None:
                submitted.data_version = result.data_version
            self.edited().adopt_metadata(submitted)
            packed = legacy.pack_config(submitted)
            self._session.verified_bytes(packed, saved=result.saved, contents=legacy.profile_contents(submitted))
            self._slots.setStored(request.cfg_id, packed, submitted.title)
        self.markChanged()
        self.writingChanged.emit()
        return result is not None

    @Slot()
    def resetToFactory(self):
        """Ask the pad to restore the open profile. Destructive, and no undo.

        Deliberately takes no argument: it acts on the profile that is open,
        which is the one the pad is running, which is the one the page is
        describing. A slot id from QML could name a profile the user is not
        looking at.
        """
        if self.apex6 or not self.canApply or self._edited is None:
            return
        if self.config.cfg_id != self._session.slot:
            self.saveRefused.emit("Open the XInput profile before resetting it.")
            return
        self._request_reset(all_slots=False)

    @Slot()
    def resetAllProfiles(self):
        """Ask the firmware to restore all four -- command 175.

        No slot argument, because the command has none that works: it ignores
        the id it is given and resets everything. Offering a per-slot choice
        here would be repeating Flydigi's own mistake, whose UI has a
        per-profile item wired to this and loses the other three.
        """
        if not self.apex6:
            self._request_reset(all_slots=True)

    def _request_reset(self, *, all_slots):
        if (self.writing or self.reloadRequired or self.fileBusy or self.macroReviewId
                or self._reading_slot is not None or self.refreshing):
            return
        request = LegacyReset(self._session.slot, self._session.uid, self.generation, all_slots)
        self._session.submit(request)
        self.writingChanged.emit()
        self.dirtyChanged.emit()
        self.resetRequested.emit(request)

    def finishReset(self, request, result):
        """Install the returned slot once. Edits made during reset stay local."""
        if request is not self._maintenance_pending or self._session.finish(request) is None:
            return False
        if result is None or not result.saved:
            self.requireReload(request.cfg_id)
            if result is not None:
                self.saveRefused.emit("Factory save unconfirmed. Reload the controller before writing.")
            self.dirtyChanged.emit()
            self.writingChanged.emit()
            return False
        slot, blob = result.slot, result.profile
        if request.all_slots:
            self._slots.setCount(self._slots.count)
            self._session.staged.clear()
        actual = legacy.unpack_config(blob, result.raw)
        self._slots.setStored(slot, blob, actual.title)
        self._session.staged.pop(result.raw, None)
        self._session.saved = True
        if self.generation == request.revision:
            self._session.slot = slot
            self._slots.setCurrent(slot)
            self.cfgIdChanged.emit()
            self._open(blob, result.raw)
        else:
            if result.raw == self.config.cfg_id and actual.proto_version == self.config.proto_version:
                self._session.verified_bytes(blob, saved=True)
                self.edited().adopt_metadata(actual)
            else:
                self.requireReload(self._session.slot)
            self.markChanged()
        self.writingChanged.emit()
        return True

    @Slot()
    def copyToSwitch(self):
        """Copy the open profile into the matching Switch slot -- command 171.

        Same reasoning as above about acting on the open profile, and a harder
        constraint behind it: 171 commits whatever the pad is *running*, so a
        slot id that was not the open one would copy the wrong profile.
        """
        if (self.apex6 or self._session.slot < 0 or self._edited is None or self.writing
                or self.reloadRequired or self.fileBusy or self.macroReviewId):
            return
        if not self.canApply or self.config.cfg_id != self._session.slot:
            self.saveRefused.emit("Open the XInput profile before copying to Switch.")
            return
        if self.dirty:
            self.saveRefused.emit("Apply your edits before copying the running profile.")
            return
        reviewed = self._session.baseline
        if reviewed:
            request = LegacySwitchCopy(self._session.slot, self._session.uid, reviewed)
            self._session.submit(request)
            self.writingChanged.emit()
            self.dirtyChanged.emit()
            self.switchCopyRequested.emit(request)

    def finishSwitchCopy(self, request, *, source_verified):
        """A missing destination reply need not invalidate a verified source."""
        if request is not self._maintenance_pending or self._session.finish(request) is None:
            return False
        if not source_verified:
            self.requireReload(request.cfg_id)
        self.dirtyChanged.emit()
        self.writingChanged.emit()
        return True

    @Property(int, notify=cfgIdChanged)
    def switchSlot(self):
        """Which Switch slot the open profile copies into, for the label."""
        if self._session.slot < 0:
            return -1
        return legacy.switch_cfg_id(self._session.slot)

    # -- backup and restore ------------------------------------------------

    @Property(bool, notify=filesChanged)
    def fileBusy(self):
        return self._file_request is not None

    @Property(int, notify=filesChanged)
    def macroReviewId(self):
        return self._review_id if self._macro_review is not None else 0

    def closeFiles(self):
        self._files.close()
        # The model may already have been destroyed by the QML engine.
        # Do not publish changes from a retired editor during teardown.
        self._file_request = self._macro_review = None

    def _retire_file(self):
        if self.fileBusy or self._macro_review is not None:
            self._file_request = self._macro_review = None
            self.filesChanged.emit()

    @Slot(str)
    def backup(self, where):
        self._transfer(where, restore=False)

    @Slot(str)
    def restore(self, where):
        self._transfer(where, restore=True)

    def _transfer(self, where, *, restore):
        if (self.config is None or self.writing or self.fileBusy or self.macroReviewId
                or self._reading_slot is not None or self.refreshing or (restore and self.reloadRequired)):
            return
        # Both backup and Keep refer to the controller's last verified bytes.
        # An unsubmitted local draft guards against losing newer edits.
        if self._session.baseline is None:
            return
        request = FileRequest(local_path(where), restore, self._session.uid, self.config.cfg_id,
                              self.generation, self._session.baseline, self._snapshot())
        self._submit_file(request)

    def _submit_file(self, request):
        if self._files.submit(request):
            self._file_request = request
            self.filesChanged.emit()

    def _matches_import(self, request):
        return (self.config is not None and not self.reloadRequired and not self.writing
                and self._reading_slot is None and request.uid == self._session.uid
                and request.bank == self.config.cfg_id and request.revision == self.generation
                and request.baseline == self._session.baseline and request.draft == self._snapshot())

    @Slot(int)
    def cancelMacroImport(self, review_id):
        if review_id and review_id == self.macroReviewId:
            self._retire_file()

    @Slot(int, str)
    def resolveMacroImport(self, review_id, action):
        request = self._macro_review
        if request is None or review_id != self.macroReviewId:
            return
        if not self._matches_import(request):
            self._retire_file()
            return
        try:
            choice = MacroChoice(action)
        except ValueError:
            return
        self._macro_review = None
        self._submit_file(replace(request, choice=choice))

    @Slot(object)
    def _finish_file(self, result):
        request = result.request
        if request is not self._file_request:
            return
        self._file_request = None
        if self.config is not None and (request.uid, request.bank) == (self._session.uid, self.config.cfg_id):
            if result.error:
                self.restoreFailed.emit(result.error)
            elif request.restore:
                if not self._matches_import(request):
                    self.restoreFailed.emit("The profile changed during restore. Newer edits were kept.")
                elif result.review is not None:
                    self._review_id += 1
                    self._macro_review = replace(request, review=result.review)
                else:
                    self._replace(legacy.unpack_config(result.data, request.bank))
                    self.titleChanged.emit()
                    self._keys.refresh()
                    self._macros.refresh()
                    self._vibration.refresh()
                    self._triggers.refresh()
                    self._sticks.refresh()
                    self._motion.refresh()
                    self.markChanged()
        self.filesChanged.emit()
