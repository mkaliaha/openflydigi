# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Publish verified telemetry and present settings on the desktop."""
from flydigi.runtime.apex_telemetry import ApexTelemetry

from .jobs import reports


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
    """Translate complete samples into worker reports."""
    def __init__(self, worker, ctrl, verified_uid=None):
        self.worker = worker
        self.telemetry = ApexTelemetry(ctrl, verified_uid)
        self.pad = self.telemetry.pad
        self.ctrl, self.uid = self.pad.ctrl, self.pad.uid

    def refresh_info(self):
        info, state = self.telemetry.sample()
        self.worker.publish(reports.InfoChanged(info))
        self.worker.publish(reports.NativeStatus(state))

    def refresh_status(self):
        self.worker.publish(reports.NativeStatus(self.telemetry.status()))

    def refresh_transport(self):
        self.worker.publish(reports.VersionsChanged(self.telemetry.versions()))
