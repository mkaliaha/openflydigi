# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apply a legacy mapping profile and its live effects on the same controller."""
from dataclasses import dataclass

from . import effects, identity, mapping


class ProfileWriteRefused(Exception):
    """The requested pad or active slot no longer matches the edit."""


@dataclass(frozen=True)
class WriteResult:
    packets: int
    saved: bool = False
    macro_reapplied: bool = False
    engaged_sides: tuple[str, ...] = ()


def _require_active(ctrl, expected):
    status = mapping.read_status(ctrl)
    if status is None or status["active"] != expected:
        raise ProfileWriteRefused("Active profile changed or unavailable. Reload before applying.")


def write_profile(ctrl, cfg_id, new, old, *, code, save, expected_active, expected_uid=None):
    """Write changed packets, reactivate edited macros, optionally save, and replay effects.

    The CLI reads the target slot before editing, which makes it active. The
    desktop can retain a draft for an inactive slot, so its observed active
    slot can differ from the write destination. Only addressed packet writes
    are valid in that case. The caller keeps its verified handle or, when a
    queued edit can outlive the handle, supplies the submitting controller UID.
    """
    if old is not None and new.proto_version != old.proto_version:
        raise ProfileWriteRefused("This profile uses a different format from the controller.")
    target = mapping.logical_slot(cfg_id)
    with ctrl.claim():
        if expected_uid is not None and identity.read_uid(ctrl) != expected_uid:
            raise ProfileWriteRefused("Controller changed. Reload before applying the profile.")
        _require_active(ctrl, expected_active)
        if target != expected_active:
            if save:
                raise ProfileWriteRefused("Switch to the edited profile before saving.")
            if not new.macros_in_blob:
                # Vader 5 Pro write headers can load the addressed slot.
                raise ProfileWriteRefused("Switch to the edited profile before applying.")

        packets = mapping.write_config(ctrl, cfg_id, new, old=old)
        if target != expected_active:
            return WriteResult(packets)

        # The pad's own profile buttons can change slots even under our claim.
        _require_active(ctrl, expected_active)
        reapplied = False
        if packets and new.macros_in_blob and (old is None or new.macro_page != old.macro_page):
            # Apex 5 reparses on 162. Vader 5 Pro ignores a same-slot
            # selection and rebuilds its playback table on 166 below.
            reapplied = mapping.apply_config(ctrl, cfg_id)
            _require_active(ctrl, expected_active)

        saved = False
        if save:
            # Command 166 commits the running slot and records its version tag.
            version = mapping.next_data_version(new.data_version)
            saved = mapping.save_config(ctrl, version)
            if saved:
                new.data_version = version
            _require_active(ctrl, expected_active)

        # Stored trigger effects need a separate live command on capable pads.
        replay = effects.engage_stored(ctrl, new, code)
        return WriteResult(packets, saved=saved, macro_reapplied=reapplied,
                           engaged_sides=tuple(side for side, ok in replay if ok))
