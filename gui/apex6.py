# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apex 6 desktop adapter. No legacy commands or Qt dependencies live here."""
from .jobs.requests import ApexSwitch, ProfileWrite

from .jobs import reports

from flydigi import gpa6, identity
from flydigi.codecs.gpa6 import blocks
from flydigi.application.gpa6_profiles import EditorWrite
from flydigi.domain.native import EditResult, Snapshot
from flydigi.drivers import apex_profiles
from flydigi.storage import apex6 as packages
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

    def _check(self, uid=None, slot=None):
        if (uid is not None and uid != self.uid) or self.protocol.uid() != self.uid:
            raise gpa6.ProtocolError("Controller changed; reload before writing")
        if slot is not None and self.protocol.slot() != slot:
            raise gpa6.ProtocolError("Active profile changed; reload before writing")

    def refresh_info(self):
        with self.ctrl.claim():
            info = self.protocol.info()
            state = self.pad.status()
        info["battery_steps"] = 10
        self.worker.publish(reports.InfoChanged(info))
        self.worker.publish(reports.NativeStatus(state))

    def refresh_status(self):
        self.worker.publish(reports.NativeStatus(self.pad.status()))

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

    def switch_profile(self, request: ApexSwitch):
        def recover(outgoing):
            try:
                Library().publish_recovery(outgoing, operation="switch")
            except (OSError, ValueError) as exc:
                # A local filesystem failure says nothing about USB connectivity.
                raise ValueError(f"Could not create the recovery backup. No switch was sent. {exc}") from exc

        config = apex_profiles.switch_slot(
            self.ctrl, request.destination, expected_uid=self.uid, expected_config=request.baseline,
            publish_recovery=recover, check_cancelled=self.worker.check_cancelled)
        self.worker.publish(reports.CurrentProfileLoaded(request, config.freeze()))

    def load_current_profile(self, request, *, verify_global=False):
        config = apex_profiles.read_config(self.ctrl, expected_uid=self.uid, verify_global=verify_global)
        self.worker.publish(reports.CurrentProfileLoaded(request, config.freeze()))

    @staticmethod
    def _recover(before):
        try:
            return packages.publish_recovery(before)
        except (OSError, ValueError) as exc:
            # A local publication failure must not disconnect the device.
            raise ValueError(f"Could not verify the recovery backup. No changes were sent. {exc}") from exc

    def write_profile(self, request: ProfileWrite):
        edit = EditorWrite(request.baseline, request.candidate, lighting=False, save=request.save)
        verified = self.pad.write_editor(
            edit, publish_recovery=self._recover, check_cancelled=self.worker.check_cancelled)
        self.worker.publish(reports.Apex6ProfileWritten(request, verified.freeze()))

    def load_lighting(self):
        with self.ctrl.claim(timeout=0):
            self._check()
            fingerprint = self.protocol.ram_info(4)
            data = self.protocol.read_ram(4, expected=fingerprint)
            blocks.lighting_config(data)
            self._check(slot=fingerprint[0])
        self.worker.publish(reports.Apex6LightingLoaded(data, self.uid, fingerprint[0]))

    def write_lighting(self, blob, previous, save, uid, slot, reviewed):
        if uid != self.uid:
            raise gpa6.ProtocolError("Controller changed. Reload before writing.")
        if (not isinstance(reviewed, Snapshot) or (reviewed.uid, reviewed.slot) != (uid, slot)
                or reviewed.block(4) != previous):
            raise gpa6.ProtocolError("Reload the active profile before editing lighting.")
        edit = EditorWrite.for_lighting(reviewed, blob, save=save)
        verified = self.pad.write_editor(
            edit, publish_recovery=self._recover, check_cancelled=self.worker.check_cancelled)
        result = EditResult(verified.lighting, slot, save, reviewed, verified.freeze())
        self.worker.publish(reports.Apex6LightingWritten(result, uid))
        self.worker.publish(reports.Status("Lighting verified" + (" and profile save acknowledged" if result.save_acknowledged else
                                "; the controller may retain applied changes without saving")))
