# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""The open controller and all handle access live on the serialized I/O side."""
from __future__ import annotations

from threading import Event

from flydigi import blobs, device, gpa6, identity, settings
from flydigi.application import legacy_profiles as profiles
from flydigi.domain.devices import Driver, OperationCancelled
from flydigi.drivers.legacy_sessions import LegacyProfiles
from flydigi.runtime import controller
from ..apex6 import Backend as Apex6Backend
from . import reports


class DeviceExecutor:
    def __init__(self, publish, stopping: Event, check_cancelled):
        self.check_cancelled = check_cancelled
        self.publish = publish
        self.stopping = stopping
        self._sessions = {}
        self._session_error = ""
        self._ctrl = None
        self._binding = None
        # The open pad's DeviceCode, learned by the identify read `_controller`
        # already pays for and cleared with the handle. What it gates is the
        # force-trigger family: 81 and 82 are for hardware a Vader has none of,
        # and Space Station's own send returns early on the same capability.
        self._code = None
        self._uid = None
        # Discovery supplies a full UID. An empty picker cannot open a pad.
        self._selector = ""
        # Legacy 166 and GPA6 A7 may commit more than one editor's
        # changes. Retain uncertainty across reconnects and reject queued
        # mutations until this controller's complete active state is read.
        self._unverified_profiles = set()
        self._apex6_backend = None

    def _controller(self):
        """Open the pad, and refuse it if it is not the one this app drives.

        One identity read chooses the supported device family per connection.
        GPA6 jobs select a concrete handler; _attempt separately refuses a
        GPA6 handle before any legacy callback. Opening a supported controller
        is not permission to send another generation's profile format.
        """
        if self._ctrl is None:
            binding = controller.open_selected(
                self._selector, skip_busy=bool(self._sessions or self._session_error))
            self._binding = binding
            self._code, self._uid, self._ctrl = binding.code, binding.uid, binding.ctrl
            if binding.driver is Driver.LEGACY:
                self.publish(reports.BackendChanged(binding.code, binding.uid))
        return self._ctrl

    def connection(self):
        ctrl = self._controller()
        if self._binding is None:
            return controller.attached(ctrl, self._code, self._uid)
        self._binding.check(ctrl, self._code, self._uid)
        return self._binding

    def _drop(self):
        self._binding = None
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
                ctrl = self.connection().legacy()
                self.check_cancelled()
                return work(ctrl)
            except OperationCancelled:
                raise
            except profiles.ProfileWriteRefused as exc:
                self.publish(reports.ProfileWriteRefused(str(exc)))
                return None
            except identity.WrongDevice as exc:
                # Not a stale handle and not worth a second attempt: the pad
                # answered, and it is the wrong pad. Retrying would ask the same
                # device the same question and hide the answer behind a delay.
                self._drop()
                self.publish(reports.PadUnavailable())
                self.publish(reports.Failed(str(exc)))
                return None
            except (OSError, device.DeviceNotFound, device.DeviceBusy,
                    blobs.ProtocolError) as exc:
                self._drop()
                if not retry or attempt == 2 or self.stopping.is_set():
                    self.publish(reports.PadUnavailable())
                    self.publish(reports.Failed(f"{what}: {exc}"))
                    return None
            except Exception as exc:
                # Anything not in the tuple above is a bug rather than a sulking
                # pad, and used to escape the slot in silence: no reply, no
                # `failed`, nothing on screen, and the UI waiting forever. A
                # missing method on the fake pad hid a whole untested code path
                # this way. Report it and stop -- retrying a bug just repeats it.
                self._drop()
                self.publish(reports.PadUnavailable())
                self.publish(reports.Failed(f"{what}: {exc!r}"))
                return None
        return None

    def legacy_profiles(self, ctrl, uid=None, *, dispatched=None):
        return LegacyProfiles(ctrl, self._uid if uid is None else uid,
                              dispatched=dispatched, check_cancelled=self.check_cancelled)

    def _profile_target_matches(self, uid):
        # Reject a known picker mismatch before opening anything. Both
        # writers also verify the UUID on the handle before any mutation.
        if controller.matches_uid(self._selector, uid):
            if uid in self._unverified_profiles:
                self.publish(reports.ProfileWriteRefused("Profile state unverified. Reload the controller before writing."))
                return False
            return True
        self.publish(reports.ProfileWriteRefused("Controller changed. Reload before applying the profile."))
        return False

    def _gpa6_uncertain(self, uid, slot):
        # The UI cannot revoke requests that already reached this thread.
        self._unverified_profiles.add(uid)
        self.publish(reports.Gpa6ReloadRequired(uid, slot))

    def _require_verified_gpa6(self, uid):
        if uid in self._unverified_profiles:
            raise gpa6.ReloadRequired("Profile state unverified. Reload the controller before writing.")

    def _gpa6_target(self, selector):
        uid = controller.require_selection(selector, current=self._selector)
        return self.connection().apex(uid)

    def _cached_backend(self, binding, uid=None):
        if self._apex6_backend is None:
            backend = Apex6Backend(self, binding.ctrl, binding.uid)
            binding.check_peer(backend.pad, uid)
            self._apex6_backend = backend
            self.publish(reports.BackendChanged(binding.code, backend.uid))
        else:
            binding.check_peer(self._apex6_backend.pad, uid)
        return self._apex6_backend

    def editor_backend(self, uid):
        """Only lend the selected handle. A fixture may supply it without a picker."""
        if not controller.matches_uid(self._selector, uid):
            raise ValueError("Controller changed. Reload before applying the profile.")
        binding = self.connection()
        binding.require_editor(uid)
        return self._cached_backend(binding, uid)

    def gpa6_failure(self, exc, *, probe=False):
        cause = exc.__cause__ if isinstance(exc, gpa6.ReloadRequired) and exc.__cause__ else exc
        if isinstance(cause, (OSError, device.DeviceNotFound, identity.WrongDevice)):
            self._drop()
            self.publish(reports.PadUnavailable())
        elif probe:
            self.publish(reports.PadUnavailable())

    def settings_failure(self, exc):
        """SettingsReply carries the disconnection, only a read may retry."""
        cause = exc.__cause__ if isinstance(exc, gpa6.ReloadRequired) and exc.__cause__ else exc
        transient = isinstance(cause, (OSError, device.DeviceNotFound, device.DeviceBusy,
                                       blobs.ProtocolError, settings.SettingsError))
        disconnected = transient or isinstance(cause, identity.WrongDevice)
        if disconnected:
            self._drop()
        return transient, disconnected

    def run_gpa6(self, task, run):
        """Try the explicit GPA6 handler. A failed GPA6 job never falls back to legacy."""
        try:
            binding = self.connection()
            if binding.driver is Driver.LEGACY:
                return False
            backend = self._cached_backend(binding)
            self.check_cancelled()
            run(backend)
        except OperationCancelled:
            raise
        except Exception as exc:
            self.gpa6_failure(exc, probe=task.probe)
            self.publish(reports.Failed(f"{task.label}: {exc}"))
            task.reject(self.publish)
        return True
