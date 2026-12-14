# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apex 6 desktop adapter. No legacy commands or Qt dependencies live here."""
from .jobs import gpa6 as jobs, reports
from .jobs.gpa6_sessions import ApexSession

from flydigi import gpa6, identity
from flydigi.domain.devices import Driver
from flydigi.drivers import apex_profiles
from flydigi.storage import apex6 as packages, native_settings
from flydigi.storage.apex6 import Library


SETTING_FIELDS = {
    "sleep_minutes": "sleep_time",
    "quick_switch": "quick_switch",
    "auto_calibration": "stick_center_auto_adjust",
    "mapping_switch": "local_mapping",
    "precision": "stick_resolution",
    "report_rate": "usb_report_rate_hz",
    "xbox_home": "xinput_home",
    "third_party": "allow_third_party",
}
BOOL_SETTINGS = {"quick_switch", "auto_calibration", "mapping_switch",
                 "xbox_home", "third_party"}


def settings_state(raw):
    state = {key: raw[field] for key, field in SETTING_FIELDS.items()}
    state.update({key + "_usable": True for key in BOOL_SETTINGS})
    state["apex6"] = True
    return state


class Backend:
    """Worker-side adapter bound to a full UUID for the life of the handle."""
    def __init__(self, worker, ctrl, verified_uid=None):
        self.worker, self.ctrl = worker, ctrl
        self.uid = verified_uid or gpa6.Protocol(ctrl).uid()
        self.pad = apex_profiles.Apex6(ctrl, self.uid)
        self.protocol = self.pad.reader

    def _status(self):
        request = jobs.NativeRequest(Driver.APEX6, self.uid, jobs.Poll())
        return jobs.dispatch(request, ApexSession(self.pad)).state

    def refresh_info(self):
        with self.ctrl.claim():
            info = self.protocol.info()
            state = self._status()
        info["battery_steps"] = 10
        self.worker.publish(reports.InfoChanged(info))
        self.worker.publish(reports.NativeStatus(state))

    def refresh_status(self):
        self.worker.publish(reports.NativeStatus(self._status()))

    def refresh_transport(self):
        with self.ctrl.claim():
            info = self.protocol.info()
            if self.protocol.uid() != self.uid:
                raise identity.WrongDevice("Selected Apex 6 UUID changed.")
        version = info["firmware"][0]
        self.worker.publish(reports.VersionsChanged({
            "main": ".".join(str((version >> shift) & 15) for shift in (12, 8, 4, 0)),
            "third_party_available": False}))
        # Settings refresh supplies takeover permission. There is no native
        # equivalent of the legacy holder string, so do not guess one.

    @staticmethod
    def _recover_switch(outgoing):
        try:
            library = Library()
            return library.path(library.publish_recovery(outgoing, operation="switch"))
        except (OSError, ValueError) as exc:
            # A local filesystem failure says nothing about USB connectivity.
            raise ValueError(f"Could not create the recovery backup. No switch was sent. {exc}") from exc

    def editor_session(self, job, check, recovery):
        if isinstance(job.operation, jobs.Setting):
            return ApexSession(self.pad, cancelled=job.cancelled, dispatched=job.dispatched,
                               publish_recovery=recovery.track(native_settings.publish_recovery))
        publish = self._recover_switch if isinstance(job.operation, jobs.Switch) else self._recover
        return ApexSession(self.pad, check_cancelled=check, dispatched=job.dispatched,
                           publish_recovery=recovery.track(publish) if job.mutates else None,
                           verify_global=job.uid in self.worker._unverified_profiles)

    @staticmethod
    def _recover(before):
        try:
            return packages.publish_recovery(before)
        except (OSError, ValueError) as exc:
            # A local publication failure must not disconnect the device.
            raise ValueError(f"Could not verify the recovery backup. No changes were sent. {exc}") from exc
