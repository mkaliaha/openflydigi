# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Publish verified telemetry on the desktop."""
from flydigi.runtime.apex_telemetry import ApexTelemetry

from .jobs import reports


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
        self.worker.publish(reports.Gpa6Status(state))

    def refresh_status(self):
        self.worker.publish(reports.Gpa6Status(self.telemetry.status()))

    def refresh_transport(self):
        self.worker.publish(reports.VersionsChanged(self.telemetry.versions()))
