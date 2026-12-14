# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apply a legacy mapping profile and its live effects on the same controller."""
from __future__ import annotations

from . import effects, identity
from .codecs import legacy
from .codecs.legacy.macros import MACRO_STORE_DATA_BYTES
from .drivers import legacy_profiles as transfers
from .application.legacy_profiles import ProfileWriteRefused, WriteResult


def _require_identity(ctrl, uid):
    if uid is not None and identity.read_uid(ctrl) != uid:
        raise ProfileWriteRefused("Controller changed. Reload before applying the profile.")


def _require_active(ctrl, expected, raw=None):
    status = transfers.read_status(ctrl)
    if (status is None or status["active"] != expected
            or (raw is not None and status["raw_active"] != raw)):
        raise ProfileWriteRefused("Active profile changed or unavailable. Reload before applying.")
    return status["raw_active"]


def replay_stored(ctrl, config, code, raw, uid):
    """Engage effects only while the same controller and raw bank remain active."""
    def guard():
        _require_identity(ctrl, uid)
        _require_active(ctrl, legacy.logical_slot(raw), raw)

    replay = effects.engage_stored(ctrl, config, code, guard=guard)
    if replay:
        guard()
    return tuple(side for side, ok in replay if ok)


def _verify(ctrl, raw, expected, code, uid, message):
    # Onboard recordings need not change the tag. A status check alone
    # cannot protect an edit, even a zero-packet Save after an earlier Apply.
    _require_identity(ctrl, uid)
    current = transfers.select_and_read(ctrl, raw)
    _require_identity(ctrl, uid)
    _require_active(ctrl, legacy.logical_slot(raw), raw)
    if legacy.profile_contents(current) != legacy.profile_contents(expected):
        # A read re-seats Apex 5 triggers. Restore the *actual* live effects,
        # never the rejected draft's, before handing control back to the UI.
        replay_stored(ctrl, current, code, raw, uid)
        raise ProfileWriteRefused(message)
    return current


def write_profile(ctrl, cfg_id, new, old, *, code, save, expected_active, expected_uid=None,
                  expected_raw=None, dispatched=None, check_cancelled=None):
    """Compare, stage, verify and optionally persist one legacy profile.

    Reading an inactive slot would switch profiles and re-seat the pad's
    trigger motors. Only verify the running slot, including on an Apex 5
    whose addressed writes alone would otherwise allow an inactive Apply.
    """
    if old is None:
        raise ProfileWriteRefused("Reload the profile before applying edits.")
    if new.proto_version != old.proto_version:
        raise ProfileWriteRefused("This profile uses a different format from the controller.")
    target = legacy.logical_slot(cfg_id)
    if target != expected_active:
        raise ProfileWriteRefused("Switch to the edited profile before applying or saving.")
    if not new.macros_in_blob and (old.macro_store is None or new.macro_store is None
                                  or len(old.macro_page) != len(new.macro_page)):
        raise ProfileWriteRefused("Missing or incompatible macro store. Reload the profile.")
    if new.macro_page != old.macro_page:
        try:
            new.validate_macros()
        except ValueError as exc:
            raise ProfileWriteRefused(str(exc)) from exc

    with ctrl.claim():
        _require_identity(ctrl, expected_uid)
        raw = _require_active(ctrl, expected_active, expected_raw)
        if cfg_id >= legacy.SWITCH_BANK and cfg_id != raw:
            raise ProfileWriteRefused("The requested Switch bank is not active.")
        live = _verify(ctrl, raw, old, code, expected_uid,
                       "Profile changed on the pad. Reload before applying edits.")
        if new.macro_store is not None and new.macro_store.firmware_layout:
            # 172 includes four bytes past the firmware's storage buffer.
            # Never diff against or write back an old copy of that padding.
            new.macro_store.version = live.macro_store.version
            end = MACRO_STORE_DATA_BYTES
            new.macro_store.blob[end:] = live.macro_store.blob[end:]
        # A backup's tag identifies its source, not the current slot.
        new.data_version = live.data_version
        # A refusal before this point leaves the edit retryable. Once a
        # transfer starts, even a missing first reply can mean changed RAM.
        if check_cancelled is not None:
            check_cancelled()
        if dispatched is not None:
            dispatched.set()
        packets = transfers.write_config(ctrl, raw, new, old=live)
        _require_identity(ctrl, expected_uid)
        _require_active(ctrl, expected_active, raw)
        reapplied = False
        if packets and code != "f5" and new.macros_in_blob and new.macro_page != old.macro_page:
            # Apex 5 reparses on 162. Vader 5 Pro ignores a same-slot
            # selection and rebuilds its playback table on 166 below.
            reapplied = transfers.apply_config(ctrl, raw)
            _require_active(ctrl, expected_active, raw)

        if packets:
            live = _verify(ctrl, raw, new, code, expected_uid,
                           "Profile readback differs after Apply. Reload before saving.")
        saved = False
        if save:
            version = transfers.next_data_version(new.data_version)
            _require_identity(ctrl, expected_uid)
            saved = transfers.save_config(ctrl, version)
            _require_identity(ctrl, expected_uid)
            _require_active(ctrl, expected_active, raw)
            if saved:
                new.data_version = version
                live = _verify(ctrl, raw, new, code, expected_uid,
                               "Profile readback differs after Save. Reload and check the pad.")

        replay = replay_stored(ctrl, new, code, raw, expected_uid)
        return WriteResult(packets, saved=saved, macro_reapplied=reapplied,
                           engaged_sides=replay,
                           data_version=new.data_version,
                           verified=legacy.pack_config(live) if saved or not save else None)
