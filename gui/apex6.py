# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apex 6 desktop adapter. No legacy commands or Qt dependencies live here."""
from .jobs import gpa6 as jobs, reports
from .jobs.gpa6_sessions import ApexSession

from flydigi import gpa6, identity
from flydigi.domain.devices import Driver
from flydigi.drivers import apex_profiles
from flydigi.storage.catalog import Catalog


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

    def editor_session(self, job, check, recovery):
        if isinstance(job.operation, jobs.Setting):
            return ApexSession(self.pad, cancelled=job.cancelled, dispatched=job.dispatched,
                               publish_recovery=recovery.track(Catalog(job.driver).publisher()))
        publish = None
        if job.mutates:
            action = "switch" if isinstance(job.operation, jobs.Switch) else "edit"
            publish = recovery.track(Catalog(job.driver).publisher(action))
        return ApexSession(self.pad, check_cancelled=check, dispatched=job.dispatched,
                           publish_recovery=publish,
                           verify_global=job.uid in self.worker._unverified_profiles)
