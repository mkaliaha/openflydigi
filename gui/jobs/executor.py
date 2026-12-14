# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""The open controller and all handle access live on the serialized I/O side."""
from __future__ import annotations

from threading import Event

from flydigi import blobs, device, gpa6, identity, registry, settings
from flydigi.application import legacy_profiles as profiles
from flydigi.domain.devices import OperationCancelled
from flydigi.drivers.legacy_sessions import LegacyProfiles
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
        self._apex6_backend = None

    def _controller(self):
        """Open the pad, and refuse it if it is not the one this app drives.

        One identity read chooses the supported device family per connection.
        Native jobs select a concrete handler; _attempt separately refuses a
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
                self.publish(reports.BackendChanged(self._code, uid))
        return self._ctrl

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
        if uid and (not self._selector or self._selector == f"uid:{uid}"):
            if uid in self._unverified_profiles:
                self.publish(reports.ProfileWriteRefused("Profile state unverified. Reload the controller before writing."))
                return False
            return True
        self.publish(reports.ProfileWriteRefused("Controller changed. Reload before applying the profile."))
        return False

    def _native_uncertain(self, uid, slot):
        # The UI cannot revoke requests that already reached this thread.
        self._unverified_profiles.add(uid)
        self.publish(reports.Apex6ReloadRequired(uid, slot))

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

    def _cached_backend(self, ctrl):
        if self._apex6_backend is None:
            self._apex6_backend = Apex6Backend(self, ctrl, self._uid)
            self.publish(reports.BackendChanged("k6", self._apex6_backend.uid))
        return self._apex6_backend

    def editor_backend(self, uid):
        """Only lend the selected handle. A fixture may supply it without a picker."""
        if self._selector and self._selector != f"uid:{uid}":
            raise ValueError("Controller changed. Reload before applying the profile.")
        ctrl = self._controller()
        if getattr(ctrl, "dialect", None) != "gpa6" or (self._uid and self._uid != uid):
            raise ValueError("Select the original Apex 6 controller.")
        backend = self._cached_backend(ctrl)
        if backend.ctrl is not ctrl or backend.uid != uid:
            raise identity.WrongDevice("Selected Apex 6 UUID changed.")
        return backend

    def native_failure(self, exc, *, probe=False):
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

    def native(self, task, run):
        """Try the explicit native handler. A failed native job never falls back to legacy."""
        try:
            ctrl = self._controller()
            if getattr(ctrl, "dialect", None) != "gpa6":
                return False
            backend = self._cached_backend(ctrl)
            self.check_cancelled()
            run(backend)
        except OperationCancelled:
            raise
        except Exception as exc:
            self.native_failure(exc, probe=task.probe)
            self.publish(reports.Failed(f"{task.label}: {exc}"))
            task.reject(self.publish)
        return True
