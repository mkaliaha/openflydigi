# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Device access, kept off the UI thread.

Every exchange with the pad is blocking and slow by UI standards: a config read
waits over a second for 42 packets, and a flash save takes seconds. Doing any
of it on the GUI thread would freeze the window, so all of it happens here and
results come back as signals.

The controller handle is opened lazily and reopened on demand. The pad sleeps
and its hidraw node number changes between wired and dongle, so a handle that
worked a minute ago may not now -- treat every failure as "reconnect and retry
once" rather than as fatal.
"""
from PySide6.QtCore import QObject, QThread, Signal, Slot

import time

from flydigi import (blobs, charger, device, ds5_session, effects, gpa6, gpa6_backup, gpa6_config, gpa6_haptics,
                     gpa6_profile, gpa6_screen, host_client, identity, lighting, macros, mapping, motion,
                     profile_write, registry, screen, screen_ota, settings, vader5, vader5_backup,
                     vader5_library, vader5_live)

# The one piece of user-facing text this file needs. It lives with the model
# because a label that only existed in a QML page would leave the status line
# naming a wire field.
from .models.settings import SETTING_LABELS, describe_setting
from .apex6 import Backend as Apex6Backend


class DeviceWorker(QObject):
    """Runs on its own thread. Slots are invoked queued, signals arrive on the UI thread."""

    relay_sessions = Signal(object, str)
    info_changed = Signal(dict)          # battery, connection
    # The blob is `mapping.pack_config`'s -- the profile, and its macro
    # store behind it where the pad has one. One value, because a signal
    # with two halves is a signal something reconnects with one.
    profile_loaded = Signal(int, bytes, str)   # cfg_id, packed config, title
    library_finished = Signal(list, str)
    library_restored = Signal(str, int)
    profile_write_finished = Signal(object, object)  # LegacyProfileWrite, WriteResult or None
    vibration_test_finished = Signal()
    vibration_applied = Signal(str, str)       # game name, sides applied
    transport_changed = Signal(dict)     # third-party flag + who holds the pad
    third_party_written = Signal(bool)   # did the takeover flag land
    versions_changed = Signal(dict)      # the seven firmware components
    settings_changed = Signal(dict)      # the whole command-3 block
    setting_written = Signal(str, bool)  # setting name, did it land
    screen_status = Signal(dict)
    screen_progress = Signal(int, int)
    screen_finished = Signal(bool)
    lighting_loaded = Signal(bytes, str, int)  # legacy lighting, UID, slot (-1 for global)
    lighting_written = Signal(int, bool, bytes, str, int)
    lighting_write_failed = Signal(bytes, str, int)
    lighting_reset = Signal(str, int)  # UID, logical slot (-1 for all)
    macro_recording_ready = Signal(object)  # original request, after pairing the input reader
    macro_recorded = Signal(object, object, str)  # request, steps or None, error
    active_changed = Signal(int)
    profiles_reset = Signal()            # all four slots are factory again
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
    apex6_lighting_written = Signal(bytes, bool, str, int, object)
    apex6_profile_written = Signal(int, bytes, bool)
    apex6_profile_write_failed = Signal(int, bytes)
    apex6_reload_required = Signal(str, int)  # original UUID and requested slot
    profile_write_refused = Signal(str)  # stale request; the current pad is still connected
    profile_load_failed = Signal(int)
    dock_state = Signal(dict)            # one dock's whole state
    dock_switch = Signal(str, str, bool)  # selector, switch name, did it land
    dock_progress = Signal(float)        # 0..1 through a lighting upload
    dock_finished = Signal(bool)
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
            ctrl, code = registry.open_verified_pad(
                self._selector, *identity.SUPPORTED, "k6", expected_uid=uid,
                skip_busy=bool(self._sessions or self._session_error))
            self._code = code
            self._uid = uid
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
            getattr(self._apex6_backend, operation)(*args)
        except Exception as exc:
            if isinstance(exc, gpa6.ReloadRequired) and self._apex6_backend is not None:
                if operation in ("load_profile", "write_profile", "write_lighting"):
                    slot = args[4] if operation == "write_lighting" else args[0]
                    self.apex6_reload_required.emit(self._apex6_backend.uid, slot)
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
            elif operation == "write_setting":
                self.setting_written.emit(args[0], False)
            elif operation == "write_profile":
                self.apex6_profile_write_failed.emit(args[0], args[1])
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

    def _attempt(self, work, what, *, retry=True):
        """Reconnect once for reads. Avoid replaying a partially completed write."""
        for attempt in (1, 2):
            try:
                ctrl = self._controller()
                if getattr(ctrl, "dialect", None) == "gpa6":
                    raise identity.WrongDevice("This editor is not yet available for Apex 6")
                return work(ctrl)
            except profile_write.ProfileWriteRefused as exc:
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
            gpa6_config.write_snapshot(destination, data)
            message = f"Saved profile {data['active_slot'] + 1} diagnostics to {destination}."
        except FileExistsError:
            message = "That file already exists. Choose a new name."
        except Exception as exc:
            message = f"Could not save the diagnostic snapshot. {exc}"
        self.vader_snapshot_finished.emit(uid, message)

    @Slot(dict)
    def vader_library(self, request):
        self.vader_library_finished.emit(*vader5_library.local_action(request))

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
            if action == "preview":
                wanted = vader5_backup.load_config(request.filename)
                vader5_backup.check_compatible(request.baseline, wanted)
                result, message = wanted, ""
            elif action == "library-preview":
                profile = vader5_library.Library().get(request.filename)
                message = (f"{profile.name}\nCaptured {profile.source['captured_at']} "
                           f"from profile {profile.cfg_id + 1} on {profile.source['uid']}.")
                result = profile.for_destination(request.baseline)
            elif action == "poll":
                # A local shortcut can remap the active slot without switching.
                # Use A1 as a hint and confirm changes with a complete read.
                message = ""
                with registry.open_pad(request.path) as ctrl:
                    with ctrl.claim(timeout=0):
                        protocol, uid, _ = vader5.reader(ctrl)
                        if uid != request.uid:
                            raise identity.WrongDevice("Selected Vader 5 Pro UUID changed.")
                        changed = not request.baseline.matches_active_state(protocol.config_state())
                    if changed and not request.cancelled.is_set():
                        reload_required = True
                        result = vader5_backup.read_config(ctrl, expected_uid=request.uid)
                        reload_required = False
            elif action in ("read", "verify", "backup", "library-backup"):
                with registry.open_pad(request.path) as ctrl:
                    current = vader5_backup.read_config(ctrl, expected_uid=request.uid)
                if request.cancelled.is_set():
                    return
                result = current
                if (action in ("backup", "library-backup") and request.baseline is not None
                        and current.cfg_id != request.baseline.cfg_id):
                    message = "The active profile changed. No backup was created."
                elif action == "library-backup":
                    vader5_library.Library().add(current, name=request.filename or None)
                    message = f"Added profile {current.cfg_id + 1} to the Vader library."
                elif action == "backup":
                    vader5_backup.export_config(request.filename, current)
                    message = f"Backed up profile {current.cfg_id + 1} and controller settings to {request.filename}."
                else:
                    message = ""
            elif action in ("record", "vibration"):
                with registry.open_pad(request.path) as ctrl:
                    options = dict(expected_uid=request.uid, expected_slot=request.baseline.cfg_id, stop=request.stop)
                    if action == "record":
                        result = vader5_live.record(ctrl, ready=lambda: self.vader_recording_ready.emit(request),
                                                    **options)
                        message = "Recording cancelled before capture started." if result is None else ""
                    else:
                        vader5_live.test_vibration(ctrl, **options)
                        message = "Vibration test finished."
            elif action in ("switch", "profile", "lighting", "setting", "restore"):
                recovery = vader5_backup.recovery_path()
                with registry.open_pad(request.path) as ctrl:
                    if request.cancelled.is_set():
                        return
                    options = dict(expected_uid=request.uid, expected_config=request.baseline,
                                   recovery_path=recovery, cancelled=request.cancelled, dispatched=request.dispatched)
                    if action == "switch":
                        result = vader5_backup.switch_slot(ctrl, request.slot, **options)
                        message = f"Selected profile {result.cfg_id + 1}."
                    else:
                        result = vader5_backup.write_config(
                            ctrl, request.candidate, expected_slot=request.baseline.cfg_id, save=request.save, **options)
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

    def _with_dock(self, selector, work, what):
        try:
            with registry.open_dock(selector) as dock:
                charger.require(dock)
                return work(dock)
        except (OSError, device.DeviceNotFound, device.DeviceBusy,
                charger.ProtocolError, charger.WrongDock) as exc:
            self.failed.emit(f"{what}: {exc}")
            return None
        except Exception as exc:              # a bug here, not a sulking dock
            self.failed.emit(f"{what}: {exc!r}")
            return None

    @Slot(str)
    def load_dock(self, selector):
        """Everything one dock will say: heartbeat, uid, name, lighting, status."""
        def work(dock):
            state = {
                "selector": selector,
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

        state = self._with_dock(selector, work, "reading the charging dock")
        if state is not None:
            self.dock_state.emit(state)

    @Slot(str, str, bool)
    def set_dock_switch(self, selector, name, value):
        """One of the four switches, then the heartbeat back -- and only that.

        **Not read back, unlike the pad's**, and the difference is in the
        protocol rather than in how much is trusted. Command 19 covers every
        one of the pad's settings and its ack echoes the value without the
        sub-id, so nothing in a reply says *which* setting moved -- and an
        unsupported one acks and changes nothing, measured. A re-read of
        command 3 is the only way to know, and it happens to be exactly that
        page's own state, so it costs one exchange and disturbs nothing.

        Each of the dock's four switches is its own command, and
        `charger._set_flag` already raises when the dock does not answer that
        command. So pass and fail are known at the point of writing, and the
        page can be optimistic and be put back if it was wrong. What is not
        known is whether the dock can acknowledge a command and ignore it; the
        pad does that for a setting it lacks, and nothing here has been seen to.
        If one ever is, `charger.read_info` is one exchange and carries all four.

        Nothing else, and that is the change. It used to call `load_dock`, so
        confirming one bit also fetched the uid, the nickname, a forty-two
        packet read of the LED config and a wait for an unsolicited status
        frame -- none of which a switch can change. It cost about a second a
        toggle, and the lighting it dragged back landed on the page and put an
        effect somebody had chosen but not applied back to whatever the dock was
        still playing.
        """
        setter = {
            "sleep_when_charging": charger.set_sleep_when_charging,
            "led_sync": charger.set_led_sync,
            "close_with_system": charger.set_close_with_system,
            "show_animation_when_charging": charger.set_show_animation_when_charging,
        }.get(name)
        if setter is None:
            self.failed.emit(f"no such dock setting: {name}")
            return
        if self._with_dock(selector, lambda dock: setter(dock, value),
                           f"changing {name.replace('_', ' ')}") is None:
            # Said rather than left implied: the page moved the switch the
            # moment it was clicked, and a failure it is not told about leaves
            # it showing a state the dock never took.
            self.dock_switch.emit(selector, name, False)
            return
        self.status.emit(f"Dock: {name.replace('_', ' ')} "
                         f"{'on' if value else 'off'}")
        self.dock_switch.emit(selector, name, True)

    @Slot(str, dict)
    def write_dock_lighting(self, selector, wanted):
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
        self.status.emit("Computing the dock's frames…")

        def work(dock):
            # Unpacked in here rather than above, so that a blob of the wrong
            # length is a failure `_with_dock` reports and finishes -- outside,
            # it would raise past `dock_finished` and leave the page busy for
            # the rest of the session.
            if blob:
                config.frames = charger.unpack_frames(bytes(blob))
                config.use_colour_count = 0
            charger.generate(config)
            self.status.emit(f"Uploading {len(config.frames)} frame(s) to the dock…")
            return charger.write_led_config(
                dock, config, progress=self.dock_progress.emit)

        packs = self._with_dock(selector, work, "writing the dock's lighting")
        self.dock_finished.emit(packs is not None)
        if packs is not None:
            self.status.emit(f"Dock lighting: {len(config.frames)} frame(s) in "
                             f"{packs} packet(s)")

    @Slot()
    def refresh_info(self):
        if self._apex6("refresh_info"):
            return
        def work(ctrl):
            info = motion.read_info(ctrl)
            if info is None:
                raise blobs.ProtocolError("no reply -- press a button to wake the pad")
            return info

        info = self._attempt(work, "reading device info")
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
            config = mapping.read_config(ctrl, cfg_id)
            # The read is what switches the pad, so this is Space Station's
            # "after every applied-config read" case literally: the profile now
            # running has trigger effects stored in it, and they do not start on
            # their own. Opening a profile therefore engages its effects, which
            # is what makes the Triggers page describe something real.
            effects.engage_stored(ctrl, config, self._code)
            return config

        config = self._attempt(work, f"reading profile {cfg_id + 1}")
        if config is None:
            self.profile_load_failed.emit(cfg_id)
            return
        self.profile_loaded.emit(cfg_id, mapping.pack_config(config), config.title)
        self.active_changed.emit(cfg_id)
        if self._code == "f5":
            self.load_lighting(cfg_id)
        self.status.emit(f"Profile {cfg_id + 1} read")

    @Slot(object)
    def load_current_profile(self, request):
        """Read the current native profile without selecting a slot."""
        self._apex6("load_current_profile", request)

    @Slot(int)
    def reset_profile(self, cfg_id):
        """Restore one profile by writing the factory bytes into it.

        Not the firmware's reset -- command 175 ignores the slot it is given and
        resets all four, which is `reset_all_profiles` below. A single slot is
        restored the way Space Station does it, by writing a factory config and
        committing, and that needs this model's factory bytes: refused on a pad
        whose profile nobody has dumped.
        """
        self.status.emit(f"Restoring profile {cfg_id + 1} to factory…")

        def work(ctrl):
            with ctrl.claim():
                restored, saved = mapping.reset_config(ctrl, cfg_id)
                effects.engage_stored(ctrl, restored, self._code)
                return restored, saved

        result = self._attempt(work, f"restoring profile {cfg_id + 1}", retry=False)
        if result is None:
            return
        config, saved = result
        self.profile_loaded.emit(cfg_id, mapping.pack_config(config), config.title)
        self.active_changed.emit(cfg_id)
        if self._code == "f5":
            self.lighting_reset.emit(self._uid, cfg_id)
            self.load_lighting(cfg_id)
        self.status.emit(
            f"Profile {cfg_id + 1} restored to factory — it is called "
            f"{config.title!r} again"
            + ("" if saved else ", but the save was not acknowledged"))

    @Slot()
    def reset_all_profiles(self):
        """Command 175: every profile back to factory. All four, always.

        The slot argument is inert -- measured, with the four slots named and
        175 sent at one of them, and all four coming back factory. So there is
        nothing to aim it at and nothing to say about scope except the truth.

        Everything the app holds for every slot is stale afterwards, which is
        why this emits `profiles_reset` rather than one `profile_loaded`.
        """
        self.status.emit("Restoring every profile to factory…")

        def work(ctrl):
            with ctrl.claim():
                if not mapping.reset_all_configs(ctrl):
                    return None
                status = mapping.read_status(ctrl)
                active = status["active"] if status else 0
                config = mapping.read_config(ctrl, active)
                effects.engage_stored(ctrl, config, self._code)
                return active, config

        result = self._attempt(work, "restoring every profile", retry=False)
        if result is None:
            return
        active, config = result
        if self._code == "f5":
            self.lighting_reset.emit(self._uid, -1)
        self.profiles_reset.emit()
        self.profile_loaded.emit(active, mapping.pack_config(config), config.title)
        self.active_changed.emit(active)
        self.status.emit("Every profile restored to factory")

    @Slot(int)
    def copy_to_switch(self, cfg_id):
        """Command 171: copy one profile into the matching Switch slot.

        171 carries a version and a slot id and no blob at all: the pad copies
        its own working memory into the slot named. So the profile has to be
        read first -- reading is what makes it the running one -- and anything
        a Switch cannot run has to be stripped *on the pad* rather than in a
        copy here, because a copy here is not what gets committed.

        That edit is then undone. It is working memory only -- no 166 anywhere
        in this method, so the source profile's saved copy is never at risk --
        but leaving someone's running profile silently normalised is a side
        effect they did not ask for. Nothing made in this app can trigger it:
        keyboard binding is host-side and unimplemented here, so `stripped` is
        empty unless the profile came from Space Station.
        """
        target = mapping.switch_cfg_id(cfg_id)
        self.status.emit(f"Copying profile {cfg_id + 1} to Switch slot {target}…")

        def work(ctrl):
            with ctrl.claim():
                status = mapping.read_status(ctrl)
                if status is None or status["raw_active"] != cfg_id:
                    raise profile_write.ProfileWriteRefused("Select the source XInput profile before copying.")
                config = mapping.read_config(ctrl, cfg_id)
                original = config.copy()
                stripped = config.normalise_for_switch()
                if stripped:
                    mapping.write_config(ctrl, cfg_id, config, old=original)
                version = mapping.next_data_version(config.data_version)
                ok = mapping.save_switch_config(ctrl, target, version)
                if stripped:
                    # Put the running profile back. The stripped copy only had
                    # to exist so that 171 had something to commit -- the pad
                    # copies its own working memory and there is no blob in the
                    # packet, so the edit could not be avoided. Writing the
                    # original back is cheaper than the switch-away-and-back
                    # that would page it in from flash, and it costs no audible
                    # re-seat of the trigger motors.
                    mapping.write_config(ctrl, cfg_id, original, old=config)
                    config = original
                effects.engage_stored(ctrl, config, self._code)
                return ok, stripped

        result = self._attempt(work, f"copying profile {cfg_id + 1} to Switch", retry=False)
        if result is None:
            return
        ok, stripped = result
        if not ok:
            self.status.emit("The pad did not acknowledge the Switch copy")
            return
        note = f"; dropped: {', '.join(stripped)}" if stripped else ""
        self.status.emit(f"Profile {cfg_id + 1} copied to Switch slot "
                         f"{target}{note}")

    @Slot()
    def refresh_transport(self):
        """Who holds the pad, and whether it is allowed to be held.

        Read rather than assumed: the holder reconfigures the transport flags
        itself once it acquires, so what the pad reports afterwards is not what
        anyone asked for.
        """
        if self._apex6("refresh_transport"):
            return
        state = self._attempt(motion.read_transport, "reading the transport state")
        if state:
            self.transport_changed.emit(state)
        versions = self._attempt(motion.read_versions, "reading the firmware version")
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
        status = self._attempt(mapping.read_status, "reading controller status")
        if status:
            self.active_changed.emit(status["active"])

    def _profile_target_matches(self, uid):
        # Reject a known picker mismatch before opening anything. Both
        # writers also verify the UUID on the handle before any mutation.
        if uid and (not self._selector or self._selector == f"uid:{uid}"):
            return True
        self.profile_write_refused.emit("Controller changed. Reload before applying the profile.")
        return False

    def _native_target(self, selector):
        if not selector.startswith("uid:") or not selector[4:] or selector != self._selector:
            raise ValueError("The selected controller changed.")
        ctrl = self._controller()
        if getattr(ctrl, "dialect", None) != "gpa6" or self._uid != selector[4:]:
            raise ValueError("Select the original Apex 6 controller.")
        return ctrl

    @Slot(dict)
    def profile_library(self, request):
        library = gpa6_backup.Library()
        action = request["action"]
        recovery = ""
        message = ""
        entries = []

        def before_write(current):
            nonlocal recovery
            # Use the verified destination, even when the library entry was
            # captured before the firmware update.
            if gpa6_profile.has_press_limits(current.source):
                warnings = "\n".join(config.playback_warnings())
                if warnings != request.get("warnings", ""):
                    raise ValueError("Review the current playback warnings before restoring. " + warnings)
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
                    config = gpa6_backup.read_config(ctrl, expected_uid=selector[4:])
                    if config.cfg_id != slot:
                        raise ValueError("Active slot changed before backup.")
                    library.add(config, name=request["name"] or None)
                    message = f"Profile {slot + 1} backed up."
                else:
                    config = library.get(request["entry"])
                    if request.get("blocks") != config.describe()["blocks"]:
                        raise ValueError("Library entry changed. Review it again before restoring.")
                    gpa6_backup.write_config(ctrl, config, expected_uid=selector[4:],
                                             expected_slot=slot, before_write=before_write, restore=True)
                    message = f"Restored {config.name} to Profile {slot + 1}."
                    self.library_restored.emit(selector, slot)
        except Exception as exc:
            if action == "restore" and isinstance(exc, gpa6.ReloadRequired):
                self.apex6_reload_required.emit(selector[4:], slot)
            message = f"Profile library: {exc}"
        if recovery:
            message += f" Recovery copy: {recovery}"
        try:
            entries = library.list(include_playback=True)
            for entry in entries:
                entry["label"] = entry.get("name") or f"Invalid package · {entry['id']}"
        except (ValueError, OSError) as exc:
            message += f" Could not read the library: {exc}"
        self.library_finished.emit(entries, message.strip())

    @Slot(int, bytes, bytes, bool, str)
    def write_apex6_profile(self, cfg_id, blob, previous, save, uid):
        # The native backend verifies the package's source UUID and slot.
        # A switch to a legacy pad must never reinterpret that package.
        if not self._profile_target_matches(uid):
            self.apex6_profile_write_failed.emit(cfg_id, blob)
        elif not self._apex6("write_profile", cfg_id, blob, previous, save, uid):
            self.profile_write_refused.emit("Controller changed. Reload before applying the profile.")
            self.apex6_profile_write_failed.emit(cfg_id, blob)

    @Slot(object)
    def write_profile(self, request):
        """Apply a legacy draft to the pad and slot it was submitted for."""
        if not self._profile_target_matches(request.uid):
            self.profile_write_finished.emit(request, None)
            return
        cfg_id = request.cfg_id
        self.status.emit(f"Writing profile {cfg_id + 1}…")

        def work(ctrl):
            new = mapping.unpack_config(request.blob, cfg_id)
            old = mapping.unpack_config(request.previous, cfg_id) if request.previous else None
            return profile_write.write_profile(
                ctrl, cfg_id, new, old, code=self._code, save=request.save,
                expected_active=request.active, expected_uid=request.uid)

        result = self._attempt(work, f"writing profile {cfg_id + 1}", retry=False)
        self.profile_write_finished.emit(request, result)

    @Slot(str, object)
    def test_vibration(self, selector, stop):
        try:
            if stop.is_set():
                return
            ctrl = self._native_target(selector)
            with gpa6_haptics.VibrationTest(ctrl, expected_uid=selector[4:]) as test:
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
        ok = self._attempt(lambda ctrl: mapping.apply_config(ctrl, cfg_id),
                           f"switching to profile {cfg_id + 1}")
        if ok:
            self.active_changed.emit(cfg_id)
            self.status.emit(f"Pad switched to profile {cfg_id + 1}")
        elif ok is not None:
            self.failed.emit("No reply to the switch -- the pad may be asleep")

    @Slot()
    def load_lighting(self, slot=-1):
        if self._apex6("load_lighting"):
            return

        def work(ctrl):
            with ctrl.claim():
                # On Vader, even a lighting read selects the entire profile.
                # A hardware switch since the mapping read takes precedence.
                if self._code == "f5":
                    status = mapping.read_status(ctrl)
                    if status is None or status["active"] != slot:
                        self.profile_write_refused.emit("Active profile unavailable or changed. Reload lighting.")
                        return None
                    raw_slot = status["raw_active"]
                else:
                    raw_slot = -1  # global lighting uses transfer ID zero
                return lighting.read_config(ctrl, max(raw_slot, 0)), raw_slot

        result = self._attempt(work, "reading the lighting config")
        if result is not None:
            config, raw_slot = result
            self.lighting_loaded.emit(bytes(config.blob), self._uid, raw_slot)

    @Slot(bytes, bytes, bool, str, int)
    def write_lighting(self, blob, previous, save, uid, slot):
        if not self._profile_target_matches(uid):
            self.lighting_write_failed.emit(blob, uid, slot)
            return
        self.status.emit("Writing lighting…")
        new = lighting.LedConfig(blob, max(slot, 0))

        def check_slot(ctrl, expected):
            status = mapping.read_status(ctrl)
            if status is None or (expected >= 0 and status["raw_active"] != expected):
                raise profile_write.ProfileWriteRefused(
                    "Active profile unavailable or changed. Reload lighting.")
            return status

        def work(ctrl):
            with ctrl.claim():
                if ((self._code == "f5") != (slot >= 0) or self._uid != uid
                        or identity.read_uid(ctrl) != uid):
                    raise profile_write.ProfileWriteRefused(
                        "Controller changed. Reload before applying lighting.")
                # On Vader the bank is part of the transfer ID. Even a read
                # with the wrong ID can page in a different working profile.
                # On Apex 5 only the shared save command needs the active ID.
                active = check_slot(ctrl, slot)["raw_active"] if slot >= 0 or save else -1
                current = lighting.read_config(ctrl, new.cfg_id)
                if current.blob != previous:
                    raise profile_write.ProfileWriteRefused(
                        "Lighting changed on the pad. Reload before applying.")
                if active >= 0:
                    check_slot(ctrl, active)
                sent = lighting.write_config(ctrl, new, old=current)
                if sent:
                    if active >= 0:
                        check_slot(ctrl, active)
                    if lighting.read_config(ctrl, new.cfg_id).blob != blob:
                        raise profile_write.ProfileWriteRefused(
                            "Lighting readback differs from the edit. Reload before saving.")
                saved = False
                if save:
                    # Command 166 also commits the running mapping. Preserve
                    # its version. In the Switch bank 161 reports the wrong
                    # tag, so read the raw slot's mapping without macros.
                    status = check_slot(ctrl, active)
                    version = status["versions"][status["active"]]
                    if slot >= mapping.SWITCH_BANK:
                        version = mapping.read_config(ctrl, slot, macros=False).data_version
                        check_slot(ctrl, active)
                    saved = mapping.save_config(ctrl, version)
                    check_slot(ctrl, active)
                    if saved and lighting.read_config(ctrl, new.cfg_id).blob != blob:
                        raise profile_write.ProfileWriteRefused(
                            "Lighting readback differs after Save. Reload and check the pad.")
                return sent, saved

        result = self._attempt(work, "writing lighting", retry=False)
        if result is None:
            self.lighting_write_failed.emit(blob, uid, slot)
        else:
            self.lighting_written.emit(*result, blob, uid, slot)

    @Slot(bytes, bytes, bool, str, int)
    def write_apex6_lighting(self, blob, previous, save, uid, slot):
        if not self._profile_target_matches(uid):
            self.lighting_write_failed.emit(blob, uid, slot)
        elif not self._apex6("write_lighting", blob, previous, save, uid, slot):
            self.failed.emit("Controller changed; reload before writing Apex 6 lighting")
            self.lighting_write_failed.emit(blob, uid, slot)

    @Slot(str, int, str)
    def write_apex6_setting(self, name, value, uid):
        if not self._apex6("write_setting", name, value, uid):
            self.setting_written.emit(name, False)
            self.failed.emit("Controller changed; reload before writing Apex 6 settings")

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

    def _settings_read(self, block):
        """One command-3 reply, delivered to both pages that live off it.

        The screen's two toggles are two bits of this same block, so a read here
        keeps the Screen page current too rather than each page polling the pad
        for the same thirteen bytes.
        """
        self.settings_changed.emit(block)
        self.screen_status.emit(screen.screen_bits(block))

    @Slot()
    def refresh_settings(self):
        if self._apex6("refresh_settings"):
            return
        block = self._attempt(settings.read_status, "reading the device settings")
        if block:
            self._settings_read(block)

    @Slot(str, int)
    def write_setting(self, name, value):
        """Write one setting, then report the block as the pad reads it back.

        Never what was asked for: a command-19 ack echoes the value and never
        the sub-id, so nothing in a reply says which setting moved. Worse, a
        setting the pad does not support is acknowledged and changed anyway --
        measured, and asserted in `tests/test_settings.py`. Command 3 says what
        is actually true, which is why `settings.apply` ends in a read of it.

        **That is why this reads back and the dock's switches do not.** Each of
        those is its own command and the write raises unless the dock answers
        it, so there is nothing a read would add; here there is no such thing as
        the reply to one setting. The read costs one exchange and returns
        exactly this page's own state, so unlike the dock's it has nothing
        unrelated to overwrite -- see `set_dock_switch` for what that cost.
        """
        block = self._attempt(lambda ctrl: settings.apply(ctrl, name, value),
                              f"changing {SETTING_LABELS.get(name, name).lower()}")
        if block:
            self._settings_read(block)
            self.status.emit(describe_setting(name, block))
        # Either way, because the page moved the control the moment it was
        # touched. On success the block above has already corrected it and this
        # only releases it; on failure it is the only thing that will.
        self.setting_written.emit(name, bool(block))

    # -- screen ------------------------------------------------------------

    @Slot()
    def refresh_screen(self):
        """The screen's state, read as part of the whole settings block.

        Deliberately not `screen.read_screen_status`: that is the same command 3
        with everything but four bits thrown away, and this page and the device
        settings page would then take turns asking for it.
        """
        block = self._attempt(settings.read_status, "reading the screen state")
        if block:
            self._settings_read(block)

    @Slot(int, bool)
    def set_screen_setting(self, sub_id, value):
        """One command-19 sub-setting, then read the block back.

        Read back rather than trusted: the reply to command 19 echoes the value
        and never the sub-id, so an ack says "a setting was written" and not
        which one. Command 3 says what actually happened.
        """
        def work(ctrl):
            settings.set_feature(ctrl, sub_id, value)
            return settings.read_status(ctrl)

        block = self._attempt(work, "changing a screen setting")
        if block:
            self._settings_read(block)
            if sub_id == screen.SUB_OFF_SCREEN:
                self.status.emit("Screen keeps your picture up" if block["always_on"]
                                 else "Screen dark when idle")
            else:
                self.status.emit("Status bar always on"
                                 if block["status_bar_always_on"]
                                 else "Status bar hides itself")

    @Slot(list, int, bool, str, str)
    def upload_screen(self, frames, interval, restore, selector, code):
        """Put a picture on the screen, over Space Station's own serial route.

        Not routed through `_attempt`, and deliberately: that retries once, and
        retrying something that takes six minutes and has already switched the
        pad into upgrade mode is a decision for a person. A failure here leaves
        the pad reachable on its tty, so the honest thing is to say so and stop.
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
