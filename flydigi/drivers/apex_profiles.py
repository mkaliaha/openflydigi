# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex native profile operations on one claimed controller."""
from __future__ import annotations

import time

from .. import gpa6, identity
from ..application.apex_profiles import plan_edit, plan_profile
from ..codecs.gpa6.blocks import inspect_block, global_config, global_field, restorable_global
from ..domain.settings import validate_global
from ..codecs.gpa6.profiles import DOMAINS, ProfileConfig, integer, validate
from ..domain.devices import Driver, Operation, OperationCancelled
from ..domain.native import EditResult
from .access import verify_handle
from .journal import report_restored, rollback_error, save_slot, write_profile_steps
from .native import ApexEditor, read_snapshot


def snapshot(ctrl, *, expected_uid=None):
    """Capture the active RAM, checking device and configuration consistency.

    Holds our advisory claim throughout; third-party programs and physical
    profile buttons can still act. Check all fingerprints again at the end,
    including A1's slot/global CRC16s and the complete device UUID.
    """
    with ctrl.claim(timeout=0):
        identity.require(ctrl, "k6")
        protocol = gpa6.Protocol(ctrl)
        uid = protocol.uid()
        if expected_uid is not None and uid != expected_uid:
            raise identity.WrongDevice("selected Apex 6 UUID changed before snapshot")
        info = protocol.info()
        return read_snapshot(protocol, uid, info, protocol.versions(),
                              schema="openflydigi.apex6.snapshot.v1", decode=inspect_block)


def _from_snapshot(snapshot, name=None):
    source = {key: snapshot["info"][key] for key in ("device_type", "features_raw", "firmware")}
    source.update(uid=snapshot["uid"], slot=snapshot["active_slot"],
                  captured_at=snapshot["captured_at"], format_versions=snapshot["format_versions"])
    blobs = {name: bytes.fromhex(snapshot["blocks"][name]["data_hex"]) for name in DOMAINS}
    config = ProfileConfig(blobs["mapping"], blobs["lighting"], blobs["motors"], source,
                           name=name or f"Profile {snapshot['active_slot'] + 1}", cfg_id=snapshot["active_slot"])
    validate(config)
    return config


def _read_retry(operation, *args, **kwargs):
    """Retry only unanswered read-only operations; never replay a mutation."""
    for attempt in range(3):
        try:
            return operation(*args, **kwargs)
        except gpa6.ReplyTimeout:
            if attempt == 2:
                raise
            time.sleep(.05)


def read_config(ctrl, *, name=None, expected_uid=None):
    return _from_snapshot(_read_retry(snapshot, ctrl, expected_uid=expected_uid), name)


def write_config(ctrl, config, *, save=False, expected_uid=None, expected_slot=None,
                 expected_config=None, publish_recovery=None, restore=False, check_cancelled=None):
    """Restore to the active slot with full preflight and exact-state rollback.

    publish_recovery receives a fresh recovery ProfileConfig before any mutation;
    the CLI persists it in the library. The callback must succeed before writes.
    Pass restore=True for a captured package, never for a new mapping edit.
    This permits a byte-exact 1.9 recovery on its original Pro slot.
    An explicit save failure reports uncertainty without rolling RAM back.
    The device does not offer an atomic transaction across these domains.
    """
    wanted = config.copy()
    validate(wanted)
    if expected_slot is not None and not integer(expected_slot, 0, 3):
        raise ValueError("expected slot must be an integer in 0..3")
    with ctrl.claim(timeout=0):
        protocol = _read_retry(ApexEditor, ctrl, expected_uid, check_cancelled=check_cancelled)
        uid = protocol.selected_uid
        capture = _read_retry(snapshot, ctrl, expected_uid=uid)
        before = _from_snapshot(capture)
        slot = protocol.expected_slot = before.cfg_id
        if expected_slot is not None and slot != expected_slot:
            raise gpa6.ProtocolError("active slot differs from requested restore slot")
        baseline = before.freeze()
        if expected_config is not None and not baseline.same_baseline(expected_config.freeze()):
            raise gpa6.ProtocolError("profile changed before restore")
        plan = plan_profile(baseline, wanted.freeze(), trigger_haptic=capture["info"]["trigger_haptic"],
                            restore=restore, save=save)
        expected = {block["ram_id"]: bytes.fromhex(block["data_hex"]) for block in capture["blocks"].values()}

        def check_identity():
            if _read_retry(protocol.uid) != uid:
                raise identity.WrongDevice("UUID changed during profile restore")
            state = _read_retry(protocol.config_state)
            if state[0] != slot or list(_read_retry(protocol.versions)) != before.source["format_versions"]:
                raise gpa6.ProtocolError("slot/format changed during profile restore")
            return state

        def read_ram(ram):
            return _read_retry(protocol.read_ram, ram)

        if (plan.steps or plan.save) and publish_recovery is not None:
            publish_recovery(before.copy())
        write_profile_steps(protocol, slot, expected, plan.steps,
            check_identity=check_identity, read_ram=read_ram, save=plan.save, verify_mapping_crc=protocol.verify_mapping_crc)
        return ProfileConfig.thaw(plan.wanted)


def select_slot(ctrl, number: int, *, expected_uid: str, expected_slot: int | None = None,
                check_cancelled=None) -> int:
    """An explicit A2 with a freshly verified previous slot. Never replay a switch."""
    if not integer(number, 0, 3):
        raise ValueError("slot must be an integer in 0..3")
    with ctrl.claim(timeout=0):
        verify_handle(ctrl, expected_uid=expected_uid, driver=Driver.APEX6, operation=Operation.SWITCH)
        protocol = ApexEditor(ctrl, expected_uid, check_cancelled=check_cancelled)
        previous = protocol.expected_slot = protocol.slot()
        if expected_slot is not None and previous != expected_slot:
            raise gpa6.ReloadRequired("profile changed before switch")
        if previous != number:
            try:
                protocol.select_slot(number, previous=previous)
            except OperationCancelled:
                raise
            except gpa6.CommandRejected as exc:
                if exc.command == 0xa2:
                    raise
                raise gpa6.ReloadRequired(f"Profile switch unconfirmed. {exc}") from exc
            except Exception as exc:
                raise gpa6.ReloadRequired(f"Profile switch unconfirmed. {exc}") from exc
        return number


def edit_ram(ctrl, ram_id, transform, *, save=False, expected_uid=None, require_v110=False,
             prepare_analog=False, expected_slot: int | None = None, check_cancelled=None) -> EditResult:
    """Edit one domain with optimistic checks and rollback of our own write.

    Unknown blocks are refused. On an ambiguous failure, rollback only if the
    same device/slot still contains our exact candidate; never overwrite a
    third-party edit. A7 save is an explicit caller choice, but A4 commits can
    already persist on the tested firmware; save=False is not a preview mode.
    """
    if ram_id not in (4, 5):
        raise ValueError("only lighting and mapping can be edited")
    if (require_v110 or prepare_analog) and ram_id != 5:
        raise ValueError("the XMUL version gate applies to mapping RAM")
    with ctrl.claim(timeout=0):
        protocol = ApexEditor(ctrl, expected_uid, check_cancelled=check_cancelled)
        uid = protocol.selected_uid
        versions = protocol.formats
        fingerprint = protocol.ram_info(ram_id)
        if expected_slot is not None and fingerprint[0] != expected_slot:
            raise gpa6.ReloadRequired("profile changed before edit")
        before = protocol.read_ram(ram_id, expected=fingerprint)
        edit = plan_edit(ram_id, before, versions[1], transform, save=save,
                         require_v110=require_v110, prepare_analog=prepare_analog)
        wanted, slot = edit.data, fingerprint[0]
        protocol.expected_slot = slot
        if len(edit.required_reads) > 1:
            current = read_config(ctrl, expected_uid=uid)
            if current.cfg_id != slot or current.lighting != before:
                raise gpa6.ProtocolError("active profile changed before save")
            candidate = current.copy()
            candidate.lighting = wanted
            result = write_config(ctrl, candidate, expected_uid=uid, expected_slot=slot,
                                  expected_config=current, save=save, check_cancelled=check_cancelled)
            return EditResult(wanted, slot, save, current.freeze(), result.freeze())
        save_mapping = wanted if ram_id == 5 and protocol.verify_mapping_crc else None
        if wanted == before:
            if save:
                save_slot(protocol, fingerprint[0], expected_mapping=save_mapping)
            return EditResult(wanted, slot, save)
        commit_attempted = False

        def committing():
            nonlocal commit_attempted
            commit_attempted = True

        try:
            protocol.write_ram(ram_id, wanted, expected=fingerprint,
                               previous_mapping=before if ram_id == 5 else None, on_commit=committing)
            if protocol.uid() != uid:
                raise identity.WrongDevice("UUID changed during configuration write")
        except BaseException as exc:
            if not commit_attempted:
                # The shortcut may have produced our exact proposal. Until
                # A4 commit is sent those bytes cannot belong to this edit.
                raise
            try:
                if protocol.uid() != uid or protocol.slot() != slot:
                    raise gpa6.ProtocolError("controller or profile changed")
                current = protocol.ram_info(ram_id)
                state = protocol.read_ram(ram_id, expected=current)
                if current[0] != slot or state not in (before, wanted):
                    raise gpa6.ProtocolError("another edit replaced the reviewed configuration")
                if state == wanted:
                    protocol.write_ram(ram_id, before, expected=current,
                                       previous_mapping=wanted if ram_id == 5 else None)
                if protocol.uid() != uid or protocol.slot() != slot:
                    raise gpa6.ProtocolError("controller or profile changed during rollback")
            except Exception as cleanup:
                raise rollback_error(exc, cleanup) from exc
            report_restored(exc)
            raise
        if save:
            # If the save acknowledgment is lost, report uncertainty. Rolling
            # RAM back cannot establish which bytes reached flash.
            save_slot(protocol, fingerprint[0], expected_mapping=save_mapping)
        return EditResult(wanted, slot, save)


def set_setting(ctrl, name, value, *, expected_uid=None, check_cancelled=None):
    """Apply one global field and verify all other global bytes are preserved."""
    validate_global(name, value)
    field, region = global_field(name)
    with ctrl.claim(timeout=0):
        protocol = ApexEditor(ctrl, expected_uid, check_cancelled=check_cancelled)
        uid = protocol.selected_uid
        version = protocol.formats[0]
        before = protocol.read_ram(1)
        decoded = global_config(before, version)
        old = restorable_global(before, name)
        encoded = int(value).to_bytes(len(old), "little")
        if old == encoded:
            return decoded
        wanted = bytearray(before)
        wanted[region] = encoded
        # A retired selection can still cancel a pending write. After the
        # first A0, finish verification and any guarded rollback unconditionally.
        dispatched = False

        def committing():
            nonlocal dispatched
            dispatched = True

        try:
            protocol.set_global(field, encoded, on_dispatch=committing)
            after = protocol.read_ram(1)
            if protocol.uid() != uid:
                raise identity.WrongDevice("UUID changed during settings write")
            if after != wanted:
                raise gpa6.ProtocolError("settings read-back differs from the requested field edit")
            return global_config(after, version)
        except BaseException as exc:
            if not dispatched:
                raise
            try:
                if protocol.uid() == uid:
                    current = protocol.read_ram(1)
                    if current == wanted:
                        protocol.set_global(field, old)
                        if protocol.read_ram(1) != before:
                            raise gpa6.ProtocolError("global setting rollback did not verify")
            except Exception as cleanup:
                raise gpa6.ProtocolError(f"{exc}; setting rollback failed: {cleanup}") from exc
            raise
