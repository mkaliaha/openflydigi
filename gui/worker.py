# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Device access, kept off the UI thread.

Every exchange with the pad is blocking and slow by UI standards: a config read
waits over a second for 42 packets, and a flash save takes seconds. Doing any
of it on the GUI thread would freeze the window, so all of it happens here and
results come back as signals.

Open the controller lazily. Only passive observations may opt into a reconnect
and retry after sleep or a path change. A profile or Vader lighting read can
select a slot. Never replay it, a write or an operation with failed readback.
"""
from PySide6.QtCore import QObject, QThread, Signal, Slot

import time
from functools import partial
from threading import Event

from flydigi import (blobs, charger, device, ds5_session, effects, factory_config, gpa6,
                     gpa6_screen, host_client, identity, macros, motion,
                     registry, screen_ota, settings, vader5_live)

from flydigi.application import legacy_profiles as profiles
from flydigi.application.settings import set_setting
from flydigi.codecs import legacy
from flydigi.codecs.gpa6 import blocks, rules
from flydigi.storage import apex6 as apex_library, packages, vader5_library
from flydigi.storage import vader5 as vader_packages
from flydigi.domain import vader5 as vader_config
from flydigi.drivers import apex_profiles, feedback, vader5
from flydigi.domain.devices import Driver, Operation
from flydigi.drivers.access import verify_handle
from flydigi.drivers.legacy_sessions import LegacyProfiles
from flydigi.drivers.settings import ApexSettings, LegacySettings, VaderSettings

from .models.settings import SettingsReply
from .apex6 import Backend as Apex6Backend
from . import vader5 as vader_desktop


class DeviceWorker(QObject):
    """Runs on its own thread. Slots are invoked queued, signals arrive on the UI thread."""

    relay_sessions = Signal(object, str)
    info_changed = Signal(dict)          # battery, connection
    # Immutable native snapshot or legacy bytes (mapping and macro store).
    profile_loaded = Signal(int, object, str)  # raw slot, profile, title
    library_finished = Signal(list, str)
    library_restored = Signal(str, int)
    profile_write_finished = Signal(object, object, bool)  # request, result, reload required
    vibration_test_finished = Signal()
    vibration_applied = Signal(str, str)       # game name, sides applied
    transport_changed = Signal(dict)     # third-party flag + who holds the pad
    third_party_written = Signal(bool)   # did the takeover flag land
    versions_changed = Signal(dict)      # the seven firmware components
    settings_finished = Signal(object)   # SettingsReply, including failures
    screen_progress = Signal(int, int)
    screen_finished = Signal(bool)
    lighting_loaded = Signal(bytes, str, int)  # legacy lighting, UID, slot (-1 for global)
    lighting_written = Signal(int, bool, bytes, str, int)
    lighting_write_failed = Signal(bytes, str, int)
    legacy_lighting_uncertain = Signal(str)  # UID of the affected controller
    macro_recording_ready = Signal(object)  # original request, after pairing the input reader
    macro_recorded = Signal(object, object, str)  # request, steps or None, error
    active_changed = Signal(int)
    switch_copy_finished = Signal(object, object)    # LegacySwitchCopy, SwitchCopy or None
    profile_reset_finished = Signal(object, object)  # LegacyReset, ResetResult or None
    devices_changed = Signal(list)       # every device attached, probed
    scan_finished = Signal()             # also unblock discovery after a failed scan
    vader_snapshot_finished = Signal(str, str)  # original UUID, result
    vader_config_finished = Signal(object, object, str, bool)  # request, config or recording, message, reload required
    vader_recording_ready = Signal(object)  # original request, after pairing the input reader
    vader_library_finished = Signal(list, str)
    pad_selected = Signal(str)           # earlier requests have finished
    pad_unavailable = Signal()           # the selected handle needs a fresh info read
    backend_changed = Signal(str, str)   # open controller's device code and UID
    apex6_lighting_loaded = Signal(bytes, str, int)
    apex6_current_profile_loaded = Signal(object, object)
    apex6_lighting_written = Signal(object, str)  # EditResult, UID
    apex6_profile_written = Signal(object, object)  # ProfileWrite, verified Snapshot
    apex6_profile_write_failed = Signal(object)    # original ProfileWrite
    apex6_reload_required = Signal(str, int)  # original UUID and requested slot
    profile_write_refused = Signal(str)  # stale request; the current pad is still connected
    profile_load_failed = Signal(int)
    dock_state = Signal(object, dict)
    dock_switch = Signal(object, bool)
    dock_progress = Signal(object, float)
    dock_finished = Signal(object, bool)
    dock_failed = Signal(object, str)
    dock_status = Signal(object, str)
    status = Signal(str)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self._sessions = {}
        self._session_error = ""
        self._ctrl = None
        # The open pad's DeviceCode, learned by the identify read `_controller`
        # already pays for and cleared with the handle. What it gates is the
        # force-trigger family: 81 and 82 are for hardware a Vader has none of,
        # and Space Station's own send returns early on the same capability.
        self._code = None
        self._uid = None
        # Discovery supplies a full UID. An empty picker cannot open a pad.
        self._selector = ""
        # Legacy 166 and native A7 may commit more than one editor's
        # changes. Retain uncertainty across reconnects and reject queued
        # mutations until this controller's complete active state is read.
        self._unverified_profiles = set()
        self._stopping = False
        self._apex6_backend = None

    def request_stop(self):
        """Stop retrying. Called from the owning thread as the app quits.

        Only ever set, never cleared, and read as a plain bool -- so no lock is
        needed for it to do its job, which is to keep shutdown from waiting out
        a second full attempt.
        """
        self._stopping = True

    def _controller(self):
        """Open the pad, and refuse it if it is not the one this app drives.

        One identity read chooses the supported device family per connection.
        Native methods dispatch through _apex6; _attempt separately refuses a
        GPA6 handle before any legacy callback. Opening a supported controller
        is not permission to send another generation's profile format.
        """
        if self._ctrl is None:
            kind, _, uid = self._selector.partition(":")
            if kind != "uid" or not uid:
                raise device.DeviceNotFound("No controller selected")
            ctrl, target = registry.open_identified_pad(
                self._selector, *identity.SUPPORTED, "k6", expected_uid=uid,
                skip_busy=bool(self._sessions or self._session_error))
            self._code = target.observation.code
            self._uid = target.uid
            self._ctrl = ctrl
            if self._code != "k6":
                self.backend_changed.emit(self._code, uid)
        return self._ctrl

    def _apex6(self, operation, *args):
        """Dispatch explicitly, without retrying native mutations on failure.

        Legacy entry points still go through _attempt's dialect guard. Merely
        opening a k6 never permits a legacy settings/profile/screen command.
        """
        try:
            ctrl = self._controller()
            if getattr(ctrl, "dialect", None) != "gpa6":
                return False
            if self._apex6_backend is None:
                self._apex6_backend = Apex6Backend(self, ctrl, self._uid)
                self.backend_changed.emit("k6", self._apex6_backend.uid)
            uid = self._apex6_backend.uid
            if operation == "load_profile":
                # Unlike load_current_profile, this read can send A2.
                self._require_verified_native(uid)
            getattr(self._apex6_backend, operation)(*args)
            if operation == "load_current_profile":
                self._unverified_profiles.discard(uid)
        except Exception as exc:
            if isinstance(exc, gpa6.ReloadRequired) and self._apex6_backend is not None:
                if operation in ("load_profile", "write_profile", "write_lighting"):
                    slot = (args[4] if operation == "write_lighting" else
                            args[0].baseline.slot if operation == "write_profile" else args[0])
                    self._native_uncertain(self._apex6_backend.uid, slot)
            cause = exc.__cause__ if isinstance(exc, gpa6.ReloadRequired) and exc.__cause__ else exc
            if isinstance(cause, (OSError, device.DeviceNotFound, identity.WrongDevice)):
                self._drop()
                self.pad_unavailable.emit()
            elif operation == "refresh_info":
                self.pad_unavailable.emit()
            self.failed.emit(f"{operation.replace('_', ' ')}: {exc}")
            if operation == "load_profile":
                self.profile_load_failed.emit(args[0])
            elif operation == "load_current_profile":
                self.apex6_current_profile_loaded.emit(args[0], None)
            elif operation == "write_profile":
                self.apex6_profile_write_failed.emit(args[0])
            elif operation == "write_lighting":
                self.lighting_write_failed.emit(args[0], args[3], args[4])
        return True

    def _drop(self):
        self._code = None
        self._uid = None
        self._apex6_backend = None
        if self._ctrl is not None:
            try:
                self._ctrl.close()
            except OSError:
                pass
            self._ctrl = None

    def _attempt(self, work, what, *, retry=False):
        """Reconnect once for reads. Avoid replaying a partially completed write."""
        for attempt in (1, 2):
            try:
                ctrl = self._controller()
                if getattr(ctrl, "dialect", None) == "gpa6":
                    raise identity.WrongDevice("This editor is not yet available for Apex 6")
                return work(ctrl)
            except profiles.ProfileWriteRefused as exc:
                self.profile_write_refused.emit(str(exc))
                return None
            except identity.WrongDevice as exc:
                # Not a stale handle and not worth a second attempt: the pad
                # answered, and it is the wrong pad. Retrying would ask the same
                # device the same question and hide the answer behind a delay.
                self._drop()
                self.pad_unavailable.emit()
                self.failed.emit(str(exc))
                return None
            except (OSError, device.DeviceNotFound, device.DeviceBusy,
                    blobs.ProtocolError) as exc:
                self._drop()
                if not retry or attempt == 2 or self._stopping:
                    self.pad_unavailable.emit()
                    self.failed.emit(f"{what}: {exc}")
                    return None
            except Exception as exc:
                # Anything not in the tuple above is a bug rather than a sulking
                # pad, and used to escape the slot in silence: no reply, no
                # `failed`, nothing on screen, and the UI waiting forever. A
                # missing method on the fake pad hid a whole untested code path
                # this way. Report it and stop -- retrying a bug just repeats it.
                self._drop()
                self.pad_unavailable.emit()
                self.failed.emit(f"{what}: {exc!r}")
                return None
        return None

    # -- which devices are here, and which one we are driving ---------------

    @Slot()
    def refresh_sessions(self):
        try:
            self._sessions = host_client.sessions()
            self._session_error = ""
        except host_client.HelperError as exc:
            self._session_error = str(exc)
        self.relay_sessions.emit(self._sessions, self._session_error)

    @Slot()
    def refresh_devices(self):
        """Probe the whole bus and hand the result to the picker.

        On this thread because it is one exchange per device -- three, since it
        asks for uids and nicknames as well -- and the picker needs those: a
        selector may be a nickname, and two identical pads are told apart by
        nothing else.

        Never routed through `_attempt`. There is no handle to go stale, and a
        retry would double the traffic on a bus that is being polled anyway. A
        device that will not answer comes back as an entry saying so, which is
        what the list should show.
        """
        try:
            self.refresh_sessions()
            sessions = self._sessions
            playback = ds5_session.playback_sessions()
            entries = registry.list_devices(deep=True, skip_busy=bool(sessions or playback or self._session_error))
            # The launcher holds the HID claim. Keep a read-only row for Stop
            # and Auto, without authorizing editor writes to a recycled node.
            for key, owner in playback.items():
                entry = next((e for e in entries if registry.key(e) == key or
                              (not e.get("uid") and e["path"] == owner["path"])), None)
                if entry is None:
                    continue
                entry.update(uid=key[4:], code="k6", dialect="gpa6", model=entry.get("model") or "Apex 6",
                             features=owner.get("features", {}), playback=owner, relay_only=True,
                             error="xHaptics active")
            # A native relay owns the vendor interface for its whole grip
            # session. Keep it selectable for Stop, including after app restart.
            for key, session in sessions.items():
                info = session.get("pad", {})
                match = next((e for e in entries if registry.key(e) == key), None)
                if match is not None:
                    if session["native"] or session.get("hide_physical"):
                        match["relay_only"] = True
                    continue
                # An exclusive grip session can leave only an unidentified
                # node in this scan. The relay row can stop emulation, never
                # grant access to settings on a potentially reused path.
                match = next((e for e in entries if not e.get("uid")
                              and e["path"] == info.get("path")), None)
                if match is None:
                    match = {}
                    entries.append(match)
                match.update(kind="pad", uid=key[4:], path=info.get("path") or key,
                             code=info.get("code") or ("k6" if session["native"] else ""),
                             nickname=info.get("nickname"), model=info.get("model") or "DualSense relay",
                             error="DualSense emulation active", relay_only=True)
        except OSError as exc:
            self.failed.emit(f"looking for devices: {exc}")
        else:
            self.devices_changed.emit(entries)
        finally:
            self.scan_finished.emit()

    @Slot(str, str, str)
    def export_vader_snapshot(self, path, uid, destination):
        """Use a separate, verified handle without changing the open editor."""
        try:
            with registry.open_pad(path) as ctrl:
                data = vader5.snapshot(ctrl, expected_uid=uid)
            packages.publish(destination, data)
            message = f"Saved profile {data['active_slot'] + 1} diagnostics to {destination}."
        except FileExistsError:
            message = "That file already exists. Choose a new name."
        except Exception as exc:
            message = f"Could not save the diagnostic snapshot. {exc}"
        self.vader_snapshot_finished.emit(uid, message)

    @Slot(dict)
    def vader_library(self, request):
        self.vader_library_finished.emit(*vader_desktop.local_action(request))

    @Slot(object)
    def vader_config(self, request):
        """One verified handle per live request. Never repeat a mutation."""
        try:
            outcome = self._vader_config(request)
        finally:
            # Shutdown must also wait for a queued write or rollback if the
            # GUI can no longer process the queued result.
            request.done.set()
        # A detached request may have been cancelled before transmission.
        # Notify the model so it can retire the write without using its data.
        self.vader_config_finished.emit(request, *(outcome or (None, "", False)))

    def _vader_config(self, request):
        if request.cancelled.is_set() or self._stopping:
            return
        recovery = None
        action = request.action
        result = None
        reload_required = False
        try:
            baseline = vader_config.Config.thaw(request.baseline) if request.baseline else None
            candidate = vader_config.Config.thaw(request.candidate) if request.candidate else None
            if action == "preview":
                wanted = vader_packages.load_config(request.filename)
                vader_config.check_compatible(baseline, wanted)
                result, message = wanted, ""
            elif action == "library-preview":
                profile = vader5_library.Library().get(request.filename)
                message = (f"{profile.name}\nCaptured {profile.source['captured_at']} "
                           f"from profile {profile.cfg_id + 1} on {profile.source['uid']}.")
                result = profile.for_destination(baseline)
            elif action == "poll":
                # A local shortcut can remap the active slot without switching.
                # Use A1 as a hint and confirm changes with a complete read.
                message = ""
                with registry.open_pad(request.path) as ctrl:
                    with ctrl.claim(timeout=0):
                        protocol, uid, _ = vader5.reader(ctrl)
                        if uid != request.uid:
                            raise identity.WrongDevice("Selected Vader 5 Pro UUID changed.")
                        changed = not baseline.matches_active_state(protocol.config_state())
                    if changed and not request.cancelled.is_set():
                        reload_required = True
                        result = vader5.read_config(ctrl, expected_uid=request.uid)
                        reload_required = False
            elif action in ("read", "verify", "backup", "library-backup"):
                with registry.open_pad(request.path) as ctrl:
                    current = vader5.read_config(ctrl, expected_uid=request.uid)
                if request.cancelled.is_set():
                    return
                result = current
                if (action in ("backup", "library-backup") and baseline is not None
                        and current.cfg_id != baseline.cfg_id):
                    message = "The active profile changed. No backup was created."
                elif action == "library-backup":
                    vader5_library.Library().add(current, name=request.filename or None)
                    message = f"Added profile {current.cfg_id + 1} to the Vader library."
                elif action == "backup":
                    vader_packages.export_config(request.filename, current)
                    message = f"Backed up profile {current.cfg_id + 1} and controller settings to {request.filename}."
                else:
                    message = ""
            elif action in ("record", "vibration"):
                with registry.open_pad(request.path) as ctrl:
                    options = dict(expected_uid=request.uid, expected_slot=baseline.cfg_id, stop=request.stop)
                    if action == "record":
                        result = vader5_live.record(ctrl, ready=lambda: self.vader_recording_ready.emit(request),
                                                    **options)
                        message = "Recording cancelled before capture started." if result is None else ""
                    else:
                        vader5_live.test_vibration(ctrl, **options)
                        message = "Vibration test finished."
            elif action in ("switch", "profile", "lighting", "setting", "restore"):
                recovery = vader_packages.recovery_path()
                publish = partial(vader_packages.publish_recovery, recovery)
                with registry.open_pad(request.path) as ctrl:
                    if request.cancelled.is_set():
                        return
                    options = dict(expected_uid=request.uid, expected_config=baseline,
                                   publish_recovery=publish, cancelled=request.cancelled, dispatched=request.dispatched)
                    if action == "switch":
                        result = vader5.switch_slot(ctrl, request.slot, **options)
                        message = f"Selected profile {result.cfg_id + 1}."
                    else:
                        if action == "setting":
                            port = VaderSettings(ctrl, baseline, publish_recovery=publish,
                                                 save=request.save, cancelled=request.cancelled,
                                                 dispatched=request.dispatched)
                            result = set_setting(request.setting, port).profile
                        else:
                            result = vader5.write_config(ctrl, candidate,
                                                         expected_slot=baseline.cfg_id,
                                                         save=request.save, **options)
                        message = ("Save queued. Flash persistence is unconfirmed." if request.save else
                                   "Restored to RAM." if action == "restore" else "Applied to RAM.")
                        message += " Read-back matched."
                        if action in ("profile", "restore"):
                            message += " Check playback on the controller."
            else:
                raise ValueError("Unknown Vader 5 Pro operation.")
        except FileExistsError:
            message = "That file already exists. Choose a new name."
        except Exception as exc:
            if action not in ("backup", "library-backup"):
                result = None
            reload_required = (reload_required or action in ("verify", "poll")
                               or isinstance(exc, (gpa6.ReloadRequired, identity.WrongDevice)))
            message = f"Vader 5 Pro {action} failed. {exc}"
        if recovery is not None and recovery.is_file():
            message += f" Recovery copy at {recovery}"
        if isinstance(result, vader_config.Config):
            result = result.freeze()
        return result, message, reload_required

    @Slot(str)
    def select_pad(self, selector):
        """Drive a different pad from now on, then say so.

        The handle is dropped rather than reused: it is open on the old pad,
        and every read after this belongs to the new one.

        **The re-read is driven by the reply, not by the picker.** Whoever
        chose the pad cannot ask for the reads itself: its request would be
        queued to this thread *before* this slot ran, so every read in it would
        go to the pad that was just switched away from -- the header would fill
        in with the old pad's battery and the new one would not be read until
        the next poll. Emitting from here means the requests are queued behind a
        switch that has already happened.
        """
        if selector != self._selector:
            self._drop()
            self._selector = selector
        self.pad_selected.emit(selector)

    # -- the charging dock --------------------------------------------------
    #
    # A device of its own, opened per request rather than held. The pad is held
    # because the app polls it every thirty seconds and edits stream whole
    # profiles into it; a dock is read when its page is open and written when a
    # switch moves, and holding one would be holding a node another process
    # might want for no benefit.

    def _with_dock(self, request, work, what):
        try:
            kind, _, uid = request.selector.partition(":")
            if kind != "uid" or not uid:
                raise device.DeviceNotFound("Select a dock with a verified UID")
            with registry.open_dock(request.selector) as dock, dock.claim():
                registry.verify_legacy(dock, kind=registry.KIND_DOCK, expected_uid=uid)
                return work(dock)
        except (OSError, device.DeviceNotFound, device.DeviceBusy,
                charger.ProtocolError, charger.WrongDock) as exc:
            self.dock_failed.emit(request, f"{what}: {exc}")
            return None
        except Exception as exc:              # a bug here, not a sulking dock
            self.dock_failed.emit(request, f"{what}: {exc!r}")
            return None

    @Slot(object)
    def load_dock(self, request):
        """Everything one dock will say: heartbeat, uid, name, lighting, status."""
        def work(dock):
            state = {
                "selector": request.selector,
                "info": charger.read_info(dock),
                "uid": charger.read_uid(dock),
                "nickname": charger.read_nickname(dock),
            }
            config = charger.read_led_config(dock)
            state["lighting"] = {
                "mode": config.mode, "brightness": config.brightness,
                "period": config.period, "direction": config.direction,
                "colours": [list(c) for c in config.colours],
            }
            # Unsolicited and about once a second, so this is a wait rather
            # than a question. None when none arrived, which the page says.
            state["status"] = charger.read_status(dock)
            return state

        state = self._with_dock(request, work, "reading the charging dock")
        if state is not None:
            self.dock_state.emit(request, state)

    @Slot(object)
    def set_dock_switch(self, request):
        """Each switch has its own command and acknowledgement."""
        name, value = request.name, request.value
        setter = {
            "sleep_when_charging": charger.set_sleep_when_charging,
            "led_sync": charger.set_led_sync,
            "close_with_system": charger.set_close_with_system,
            "show_animation_when_charging": charger.set_show_animation_when_charging,
        }.get(name)
        if setter is None:
            self.dock_failed.emit(request, f"no such dock setting: {name}")
            self.dock_switch.emit(request, False)
            return
        if self._with_dock(request, lambda dock: setter(dock, value),
                           f"changing {name.replace('_', ' ')}") is None:
            # Said rather than left implied: the page moved the switch the
            # moment it was clicked, and a failure it is not told about leaves
            # it showing a state the dock never took.
            self.dock_switch.emit(request, False)
            return
        self.dock_status.emit(request, f"Dock: {name.replace('_', ' ')} {'on' if value else 'off'}")
        self.dock_switch.emit(request, True)

    @Slot(object, dict)
    def write_dock_lighting(self, request, wanted):
        """Generate an effect's frames and upload the lot. Seconds, not milliseconds.

        Deliberately not through `_attempt`: this is 487 packets and a few
        seconds, and a silent second attempt would double that and leave the
        dock's frame memory holding half of one animation and half of another.
        A failure says so and stops, which is what `write_led_config`'s own
        message is written for.
        """
        config = charger.LedConfig(
            mode=int(wanted.get("mode", charger.MODE_PULSE)),
            brightness=int(wanted.get("brightness", 50)),
            period=int(wanted.get("period", 1)),
            direction=int(wanted.get("direction", charger.DIR_NONE)),
            colours=[tuple(c) for c in wanted.get("colours") or ()])
        # A picture arrives already sampled, as one flat `bytes` -- the model
        # holds the decoded source images and `charger.generate` leaves a custom
        # config's frames exactly as it finds them.
        blob = wanted.get("frames")
        self.dock_status.emit(request, "Computing the dock's frames…")

        def work(dock):
            # Unpacked in here rather than above, so that a blob of the wrong
            # length is a failure `_with_dock` reports and finishes -- outside,
            # it would raise past `dock_finished` and leave the page busy for
            # the rest of the session.
            if blob:
                config.frames = charger.unpack_frames(bytes(blob))
                config.use_colour_count = 0
            charger.generate(config)
            self.dock_status.emit(request, f"Uploading {len(config.frames)} frame(s) to the dock…")
            return charger.write_led_config(
                dock, config, progress=lambda fraction: self.dock_progress.emit(request, fraction))

        packs = self._with_dock(request, work, "writing the dock's lighting")
        if packs is not None:
            self.dock_status.emit(
                request, f"Dock lighting: {len(config.frames)} frame(s) in {packs} packet(s)")
        self.dock_finished.emit(request, packs is not None)

    @Slot()
    def refresh_info(self):
        if self._apex6("refresh_info"):
            return
        def work(ctrl):
            info = motion.read_info(ctrl)
            if info is None:
                raise blobs.ProtocolError("no reply -- press a button to wake the pad")
            return info

        info = self._attempt(work, "reading device info", retry=True)
        if info:
            self.info_changed.emit(info)

    @Slot(int)
    def load_profile(self, cfg_id):
        """Read a single profile, leaving the pad on it.

        Reading switches the pad, and that is the intended effect: opening a
        profile is how you switch to it, the way Space Station does it. The
        pad then runs what is on screen, which is also what makes saving
        correct -- the save command commits whichever profile is running.

        Reading is not free: the pad audibly re-seats its trigger motors on
        every config read, so profiles are fetched one at a time, when first
        opened, never all four to fill a list.
        """
        if self._apex6("load_profile", cfg_id):
            return
        self.status.emit(f"Reading profile {cfg_id + 1}…")

        def work(ctrl):
            return profiles.select_and_read(LegacyProfiles(ctrl, self._uid), cfg_id)

        snapshot = self._attempt(work, f"reading profile {cfg_id + 1}")
        if snapshot is None:
            self.profile_load_failed.emit(cfg_id)
            return
        lights = None
        if snapshot.target.uid in self._unverified_profiles:
            # Mapping and lighting share command 166. A failed transfer in
            # either editor requires both baselines before releasing Save.
            lights = self._attempt(
                lambda ctrl: profiles.read_lighting(LegacyProfiles(ctrl, snapshot.target.uid), cfg_id),
                "checking lighting before re-enabling Save")
            if lights is None:
                self.profile_load_failed.emit(cfg_id)
                return
            self._unverified_profiles.discard(snapshot.target.uid)
        self.profile_loaded.emit(snapshot.raw, snapshot.packed, snapshot.title)
        self.active_changed.emit(cfg_id)
        if lights is not None:
            self.lighting_loaded.emit(lights.data, snapshot.target.uid, lights.slot)
        elif self._code == "f5":
            self.load_lighting(cfg_id)
        self.status.emit(f"Profile {cfg_id + 1} read")

    @Slot(object)
    def load_current_profile(self, request):
        """Read the current native profile without selecting a slot."""
        self._apex6("load_current_profile", request)

    @Slot(object)
    def reset_profile(self, request):
        """Command 175 always resets all slots. A single slot needs factory bytes."""
        if not self._profile_target_matches(request.uid):
            self.profile_reset_finished.emit(request, None)
            return
        scope = "every profile" if request.all_slots else f"profile {request.cfg_id + 1}"
        self.status.emit(f"Restoring {scope} to factory…")

        def work(ctrl):
            port = LegacyProfiles(ctrl, request.uid)
            if request.all_slots:
                return profiles.reset_all_profiles(port)
            return profiles.reset_profile(port, request.cfg_id, factory_config)

        result = self._attempt(work, f"restoring {scope}")
        if result is None or not result.saved:
            self._unverified_profiles.add(request.uid)
        self.profile_reset_finished.emit(request, result)
        if result is None or not result.saved:
            return
        if self._code == "f5":
            self.load_lighting(result.slot)
        self.status.emit(f"Restored {scope} to factory")

    @Slot(object)
    def copy_to_switch(self, request):
        if not self._profile_target_matches(request.uid):
            self.switch_copy_finished.emit(request, None)
            return
        slot = request.cfg_id
        target = legacy.switch_cfg_id(slot)
        self.status.emit(f"Copying profile {slot + 1} to Switch slot {target}…")

        def work(ctrl):
            return profiles.copy_to_switch(LegacyProfiles(ctrl, request.uid), slot,
                                           select_source=False, reviewed=request.reviewed)

        result = self._attempt(work, f"copying profile {slot + 1} to Switch")
        if result is None or not result.source_verified:
            self._unverified_profiles.add(request.uid)
        self.switch_copy_finished.emit(request, result)

    @Slot()
    def refresh_transport(self):
        """Who holds the pad, and whether it is allowed to be held.

        Read rather than assumed: the holder reconfigures the transport flags
        itself once it acquires, so what the pad reports afterwards is not what
        anyone asked for.
        """
        if self._apex6("refresh_transport"):
            return
        state = self._attempt(motion.read_transport, "reading the transport state", retry=True)
        if state:
            self.transport_changed.emit(state)
        versions = self._attempt(motion.read_versions, "reading the firmware version", retry=True)
        if versions:
            self.versions_changed.emit(dict(versions, code=self._code))

    @Slot(bool)
    def set_third_party(self, enabled):
        """Allow or refuse another driver taking the pad over.

        Only this flag is sent; the other four go as 0xFF, "leave alone". They
        still move, because whoever acquires next sets them to suit itself.
        """
        def work(ctrl):
            motion.set_raw_data(ctrl, third_party=1 if enabled else 0)
            return motion.read_transport(ctrl)

        state = self._attempt(work, "changing third-party control")
        # Either way: the switch moved when it was clicked, and a failure it is
        # not told about leaves it claiming a handover that never happened.
        self.third_party_written.emit(bool(state))
        if state:
            self.transport_changed.emit(state)
            holder = state.get("control_by") or "nothing"
            self.status.emit(
                f"Third-party control {'on' if state['third_party'] else 'off'}"
                f" — held by {holder}")

    @Slot()
    def refresh_status(self):
        """Which profile the pad is actually on. Cheap and side-effect free."""
        if self._apex6("refresh_status"):
            return
        status = self._attempt(lambda ctrl: profiles.read_status(LegacyProfiles(ctrl, self._uid)),
                               "reading controller status", retry=True)
        if status:
            self.active_changed.emit(status.active)

    def _profile_target_matches(self, uid):
        # Reject a known picker mismatch before opening anything. Both
        # writers also verify the UUID on the handle before any mutation.
        if uid and (not self._selector or self._selector == f"uid:{uid}"):
            if uid in self._unverified_profiles:
                self.profile_write_refused.emit("Profile state unverified. Reload the controller before writing.")
                return False
            return True
        self.profile_write_refused.emit("Controller changed. Reload before applying the profile.")
        return False

    def _native_uncertain(self, uid, slot):
        # The UI cannot revoke requests that already reached this thread.
        self._unverified_profiles.add(uid)
        self.apex6_reload_required.emit(uid, slot)

    def _require_verified_native(self, uid):
        if uid in self._unverified_profiles:
            raise gpa6.ReloadRequired("Profile state unverified. Reload the controller before writing.")

    def _native_target(self, selector):
        if not selector.startswith("uid:") or not selector[4:] or selector != self._selector:
            raise ValueError("The selected controller changed.")
        ctrl = self._controller()
        if getattr(ctrl, "dialect", None) != "gpa6" or self._uid != selector[4:]:
            raise ValueError("Select the original Apex 6 controller.")
        return ctrl

    @Slot(dict)
    def profile_library(self, request):
        library = apex_library.Library()
        action = request["action"]
        recovery = ""
        message = ""
        entries = []

        def publish_recovery(current):
            nonlocal recovery
            # Use the verified destination, even when the library entry was
            # captured before the firmware update.
            if rules.from_info(current.source).measured:
                issues = config.playback_issues()
                if tuple(issue.identity for issue in issues) != request["issues"]:
                    text = "\n".join(issue.message for issue in issues)
                    raise ValueError("Review the current playback warnings before restoring. " + text)
            entry = library.add(current, name=f"Before restore — profile {current.cfg_id + 1}")
            recovery = str(library.directory / (entry + ".json"))

        try:
            if action == "import":
                library.import_file(request["path"])
                message = "Profile imported."
            elif action == "export":
                library.export(request["entry"], request["path"])
                message = "Profile exported."
            elif action == "remove":
                library.remove(request["entry"])
                message = "Library entry removed."
            elif action in ("backup", "restore"):
                selector, slot = request["selector"], request["slot"]
                ctrl = self._native_target(selector)
                if action == "backup":
                    config = apex_profiles.read_config(ctrl, expected_uid=selector[4:])
                    if config.cfg_id != slot:
                        raise ValueError("Active slot changed before backup.")
                    library.add(config, name=request["name"] or None)
                    message = f"Profile {slot + 1} backed up."
                else:
                    self._require_verified_native(selector[4:])
                    config = library.get(request["entry"])
                    if request.get("description") != config.describe():
                        raise ValueError("Library entry changed. Review it again before restoring.")
                    apex_profiles.write_config(ctrl, config, expected_uid=selector[4:],
                                               expected_slot=slot, publish_recovery=publish_recovery, restore=True)
                    message = f"Restored {config.name} to Profile {slot + 1}."
                    self.library_restored.emit(selector, slot)
        except Exception as exc:
            if action == "restore" and isinstance(exc, gpa6.ReloadRequired):
                self._native_uncertain(selector[4:], slot)
            message = f"Profile library: {exc}"
        if recovery:
            message += f" Recovery copy: {recovery}"
        try:
            entries = library.list(include_issues=True)
            for entry in entries:
                entry["label"] = entry.get("name") or f"Invalid package · {entry['id']}"
        except (ValueError, OSError) as exc:
            message += f" Could not read the library: {exc}"
        self.library_finished.emit(entries, message.strip())

    @Slot(object)
    def write_apex6_profile(self, request):
        if not self._profile_target_matches(request.baseline.uid):
            self.apex6_profile_write_failed.emit(request)
        elif not self._apex6("write_profile", request):
            self.profile_write_refused.emit("Controller changed. Reload before applying the profile.")
            self.apex6_profile_write_failed.emit(request)

    @Slot(object)
    def write_profile(self, request):
        """Apply a legacy draft to the pad and slot it was submitted for."""
        if not self._profile_target_matches(request.uid):
            self.profile_write_finished.emit(request, None, request.uid in self._unverified_profiles)
            return
        cfg_id = request.cfg_id
        self.status.emit(f"Writing profile {cfg_id + 1}…")
        dispatched = Event()

        def work(ctrl):
            edit = profiles.ProfileEdit(cfg_id, request.active, request.previous, request.blob,
                                        request.save, raw=request.raw)
            port = LegacyProfiles(ctrl, request.uid, dispatched=dispatched)
            return profiles.apply_profile(port, edit)

        result = self._attempt(work, f"writing profile {cfg_id + 1}", retry=False)
        uncertain = dispatched.is_set() if result is None else request.save and not result.saved
        if uncertain:
            self._unverified_profiles.add(request.uid)
        self.profile_write_finished.emit(request, result, uncertain)

    @Slot(str, object)
    def test_vibration(self, selector, stop):
        try:
            if stop.is_set():
                return
            ctrl = self._native_target(selector)
            with feedback.VibrationTest(ctrl, expected_uid=selector[4:]) as test:
                deadline = time.monotonic() + 10
                while not stop.is_set() and time.monotonic() < deadline:
                    test.tick()
                    stop.wait(.05)
        except Exception as exc:
            self.profile_write_refused.emit(f"Vibration test: {exc}")
        finally:
            self.vibration_test_finished.emit()

    @Slot(dict)
    def apply_vibration(self, game):
        """Write a game's rumble-to-trigger binding into the pad, where it stays."""
        results = self._attempt(lambda ctrl: effects.apply_game(ctrl, game),
                                "applying the game's binding")
        if results is None:
            return
        sides = ", ".join(side for side, ok in results if ok)
        name = game.get("enGameName") or game.get("gameName") or "game"
        self.vibration_applied.emit(name, sides)

    @Slot(int)
    def apply_profile(self, cfg_id):
        result = self._attempt(lambda ctrl: profiles.activate(LegacyProfiles(ctrl, self._uid), cfg_id),
                               f"switching to profile {cfg_id + 1}")
        if result is None:
            return
        if result.acknowledged:
            self.active_changed.emit(cfg_id)
            self.status.emit(f"Pad switched to profile {cfg_id + 1}")
        else:
            self.failed.emit("No reply to the switch -- the pad may be asleep")

    @Slot()
    def load_lighting(self, slot=-1):
        if self._apex6("load_lighting"):
            return

        def work(ctrl):
            return profiles.read_lighting(LegacyProfiles(ctrl, self._uid), slot)

        lights = self._attempt(work, "reading the lighting config")
        if lights is not None:
            self.lighting_loaded.emit(lights.data, self._uid, lights.slot)

    @Slot(bytes, bytes, bool, str, int)
    def write_lighting(self, blob, previous, save, uid, slot):
        if not self._profile_target_matches(uid):
            self.lighting_write_failed.emit(blob, uid, slot)
            return
        self.status.emit("Writing lighting…")
        dispatched = Event()

        def work(ctrl):
            before = profiles.Lighting(slot, previous)
            port = LegacyProfiles(ctrl, uid, dispatched=dispatched)
            return profiles.apply_lighting(port, before, blob, save=save)

        result = self._attempt(work, "writing lighting")
        if result is None or (save and not result.saved):
            if dispatched.is_set():
                self._unverified_profiles.add(uid)
                self.legacy_lighting_uncertain.emit(uid)
            if result is not None:
                self.profile_write_refused.emit("Lighting save unconfirmed. Reload the controller before writing.")
            self.lighting_write_failed.emit(blob, uid, slot)
            return
        self.lighting_written.emit(result.packets, result.saved, result.observed.data, uid, slot)

    @Slot(bytes, bytes, bool, str, int)
    def write_apex6_lighting(self, blob, previous, save, uid, slot):
        if not self._profile_target_matches(uid):
            self.lighting_write_failed.emit(blob, uid, slot)
        elif not self._apex6("write_lighting", blob, previous, save, uid, slot):
            self.failed.emit("Controller changed; reload before writing Apex 6 lighting")
            self.lighting_write_failed.emit(blob, uid, slot)

    @Slot(float, str, object)
    def record_macro(self, seconds, selector, stop):
        """One capture on the selected handle. A failed capture cannot be retried."""
        steps, error = None, ""
        try:
            if not selector or selector != self._selector:
                raise identity.WrongDevice("The selected controller changed before recording.")
            if not stop.is_set() and not self._stopping:
                steps = macros.record_from_pad(self._controller(), seconds,
                                               should_stop=lambda: stop.is_set() or self._stopping,
                                               ready=lambda: self.macro_recording_ready.emit(stop))
        except Exception as exc:
            error = f"Could not record a macro: {exc}"
        self.macro_recorded.emit(stop, steps, error)

    # -- device settings ----------------------------------------------------

    @Slot(object)
    def settings_job(self, request):
        """Keep all consequences of this job, even disconnection, on its reply."""
        target = request.target
        read = request.change is None
        for attempt in (1, 2):
            if target.retired.is_set() or self._stopping:
                return
            try:
                if self._selector and self._selector != "uid:" + target.uid:
                    raise identity.WrongDevice("The selected controller changed.")
                ctrl = self._controller()
                native = target.driver is Driver.APEX6
                if native != (getattr(ctrl, "dialect", None) == "gpa6"):
                    raise identity.WrongDevice("The selected controller protocol changed.")
                if target.retired.is_set():
                    return
                if read:
                    with ctrl.claim(timeout=0):
                        verify_handle(ctrl, expected_uid=target.uid, driver=target.driver,
                                      operation=Operation.INSPECT)
                        if native:
                            protocol = gpa6.Protocol(ctrl)
                            block = blocks.global_config(protocol.read_ram(1), protocol.versions()[0])
                        else:
                            block = settings.read_status(ctrl)
                    reply = SettingsReply(request, block)
                else:
                    if request.change.uid != target.uid:
                        raise identity.WrongDevice("The settings edit belongs to another controller.")
                    if native:
                        self._require_verified_native(target.uid)
                    port = ApexSettings if native else LegacySettings
                    result = set_setting(request.change, port(ctrl, cancelled=target.retired))
                    reply = SettingsReply(request, result.observed, result.confirmed)
            except Exception as exc:
                cause = exc.__cause__ if isinstance(exc, gpa6.ReloadRequired) and exc.__cause__ else exc
                transient = isinstance(cause, (OSError, device.DeviceNotFound, device.DeviceBusy,
                                               blobs.ProtocolError, settings.SettingsError))
                disconnected = transient or isinstance(cause, identity.WrongDevice)
                if disconnected:
                    self._drop()
                if read and transient and attempt == 1:
                    continue
                action = "Reading controller settings" if read else "Changing controller settings"
                reply = SettingsReply(request, error=f"{action}: {exc}", disconnected=disconnected)
            self.settings_finished.emit(reply)
            return

    # -- screen -------------------------------------------------------------

    @Slot(list, int, bool, str, str)
    def upload_screen(self, frames, interval, restore, selector, code):
        """Put a picture on the screen, over Space Station's own serial route.

        Handing off to the serial port can leave the pad in upgrade mode.
        Report that state and leave recovery to an explicit user action.
        """
        if not selector or selector != self._selector or code != self._code:
            self.profile_write_refused.emit("The controller changed before screen upload.")
            self.screen_finished.emit(False)
            return
        self.status.emit("Switching the screen into upgrade mode…")
        try:
            if code == "k6":
                ctrl = self._native_target(selector)
                gpa6_screen.upload_picture(ctrl, frames, interval, restore,
                                           self.screen_progress.emit, expected_uid=selector[4:])
            else:
                self._upload_legacy_screen(frames, interval, restore)
        except Exception as exc:
            self._drop()
            self.pad_unavailable.emit()
            self.failed.emit(f"Screen upload: {exc}")
            self.screen_finished.emit(False)
            return
        self._drop()
        if code == "k6":
            self.pad_unavailable.emit()
        self.screen_finished.emit(True)
        self.status.emit("Screen written. Leave the pad plugged in while it synchronizes and restarts.")

    def _upload_legacy_screen(self, frames, interval, restore):
        # Recheck the cable immediately before command 31. A receiver cannot
        # expose the screen tty, leaving the pad in upgrade mode until restart.
        ctrl = self._controller()
        identity.require_capability(ctrl, "screen")
        info = motion.read_info(ctrl)
        if (info or {}).get("connect_type") != "wired":
            raise screen_ota.OtaError("Connect the controller by USB cable to upload a screen image.")
        screen_ota.enter_upgrade_mode(ctrl)
        self._drop()
        time.sleep(screen_ota.SWITCH_SETTLE)
        port = screen_ota.wait_for_port()
        self.status.emit(f"Writing {len(frames)} frame(s) over {port}…")
        with screen_ota.open_bootloader(port) as link:
            screen_ota.upload(link, frames, interval_ms=interval,
                              restore_default=restore,
                              progress=self.screen_progress.emit)

    @Slot()
    def shutdown(self):
        self._drop()


class DeviceThread:
    """Owns the worker and its thread, so callers do not have to."""

    # Long enough for any single exchange to finish. A save waits 2 s, a config
    # read up to three attempts of 1.5 s, and a from-scratch 42-packet write
    # rather longer -- `Controller.send` never breaks its deadline loop early,
    # so each exchange burns its full wait.
    STOP_TIMEOUT_MS = 10_000

    def __init__(self):
        self.thread = QThread()
        self.worker = DeviceWorker()
        self.worker.moveToThread(self.thread)
        self.thread.start()

    def stop(self):
        """Shut the worker down. True if the thread finished in time.

        Order matters. `worker.shutdown()` is a plain Python call -- @Slot only
        adds a metaobject entry -- so calling it first ran `os.close(fd)` on the
        *caller's* thread while the worker could be blocked in `select()` on
        that same descriptor. `Controller.send` re-reads `self.fd` every
        iteration, so it would then either select on None (TypeError, which
        `_attempt` does not catch, escaping the slot silently) or read from a
        descriptor number the kernel had already handed to someone else.

        So: ask the thread to finish, wait for it, and only close once nothing
        can be using it. If the wait times out the handle is deliberately left
        open -- the process is going away and the kernel will reclaim it, which
        is cheaper than corrupting an unrelated fd.
        """
        self.worker.request_stop()
        self.thread.quit()
        finished = self.thread.wait(self.STOP_TIMEOUT_MS)
        if finished:
            self.worker.shutdown()
        return finished
