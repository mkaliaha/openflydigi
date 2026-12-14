# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apex 6 desktop adapter. No legacy commands or Qt dependencies live here."""
from dataclasses import dataclass

from flydigi import gpa6
from flydigi.codecs.gpa6 import blocks
from flydigi.codecs.gpa6.profiles import ProfileConfig
from flydigi.domain.native import Snapshot
from flydigi.drivers import apex_profiles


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


@dataclass(frozen=True, eq=False)
class ProfileWrite:
    """One exact submission. Conversion belongs to the writer's plan."""
    baseline: Snapshot
    candidate: Snapshot
    save: bool


class Backend:
    """Worker-side adapter bound to a full UUID for the life of the handle."""
    def __init__(self, worker, ctrl, verified_uid=None):
        self.worker, self.ctrl = worker, ctrl
        self.protocol = gpa6.Protocol(ctrl)
        self.uid = verified_uid or self.protocol.uid()

    def _check(self, uid=None, slot=None):
        if (uid is not None and uid != self.uid) or self.protocol.uid() != self.uid:
            raise gpa6.ProtocolError("Controller changed; reload before writing")
        if slot is not None and self.protocol.slot() != slot:
            raise gpa6.ProtocolError("Active profile changed; reload before writing")

    def refresh_info(self):
        info = self.protocol.info()
        info["battery_steps"] = 10
        self.worker.info_changed.emit(info)
        self.refresh_status()

    def refresh_status(self):
        self.worker.active_changed.emit(self.protocol.slot())

    def refresh_transport(self):
        info = self.protocol.info()
        version = info["firmware"][0]
        self.worker.versions_changed.emit({
            "main": ".".join(str((version >> shift) & 15) for shift in (12, 8, 4, 0)),
            "third_party_available": False})
        # Settings refresh supplies takeover permission. There is no native
        # equivalent of the legacy holder string, so do not guess one.

    def load_profile(self, slot):
        with self.ctrl.claim(timeout=0):
            self._check()
            previous = self.protocol.slot()
            try:
                if previous != slot:
                    apex_profiles.select_slot(self.ctrl, slot, expected_uid=self.uid, expected_slot=previous)
                config = apex_profiles.read_config(self.ctrl, expected_uid=self.uid)
                if config.cfg_id != slot:
                    raise gpa6.ReloadRequired("Active profile changed during read")
            except Exception as exc:
                if previous == slot or (isinstance(exc, gpa6.CommandRejected) and exc.command == 0xa2):
                    raise
                raise gpa6.ReloadRequired(f"Profile switch unconfirmed. Reload the active profile. {exc}") from exc
        self.worker.profile_loaded.emit(slot, config.freeze(), config.name)
        self.worker.active_changed.emit(slot)
        self.worker.apex6_lighting_loaded.emit(config.lighting, self.uid, slot)
        self.worker.status.emit(f"Profile {slot + 1} read")

    def load_current_profile(self, request):
        config = apex_profiles.read_config(self.ctrl, expected_uid=self.uid)
        self.worker.apex6_current_profile_loaded.emit(request, config.freeze())

    def write_profile(self, request: ProfileWrite):
        old = ProfileConfig.thaw(request.baseline)
        config = ProfileConfig.thaw(request.candidate)
        uid, slot = request.baseline.uid, request.baseline.slot
        if slot is None or (old.source["uid"], old.source["slot"]) != (uid, slot):
            raise gpa6.ProtocolError("Profile source changed. Reload before writing.")
        if config.cfg_id != slot or config.source != old.source or config.lighting != old.lighting:
            raise gpa6.ProtocolError("This editor only changes the current profile's mappings and feedback")
        self._check(uid, slot)
        verified = apex_profiles.write_config(self.ctrl, config, save=request.save, expected_uid=self.uid,
                                            expected_slot=slot, expected_config=old)
        self.worker.apex6_profile_written.emit(request, verified.freeze())

    def load_lighting(self):
        with self.ctrl.claim(timeout=0):
            self._check()
            fingerprint = self.protocol.ram_info(4)
            data = self.protocol.read_ram(4, expected=fingerprint)
            blocks.lighting_config(data)
            self._check(slot=fingerprint[0])
        self.worker.apex6_lighting_loaded.emit(data, self.uid, fingerprint[0])

    def write_lighting(self, blob, previous, save, uid, slot):
        def edit(current):
            if current != previous:
                raise gpa6.ProtocolError("Lighting changed on the pad. Reload before writing.")
            return blob

        if uid != self.uid:
            raise gpa6.ProtocolError("Controller changed. Reload before writing.")
        result = apex_profiles.edit_ram(self.ctrl, 4, edit, save=save, expected_uid=uid, expected_slot=slot)
        self.worker.apex6_lighting_written.emit(result, uid)
        self.worker.status.emit("Lighting verified" + (" and profile save acknowledged" if result.save_acknowledged else
                                "; the controller may retain applied changes without saving"))
