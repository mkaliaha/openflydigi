# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex native profile operations on one claimed controller."""
from __future__ import annotations

import time
from functools import cached_property
from typing import Callable

from .. import gpa6, identity
from ..application.apex_profiles import plan_edit, plan_editor, plan_feedback_save, plan_profile
from ..codecs.gpa6.blocks import RAM_BLOCKS, inspect_block, global_config, global_field, restorable_global
from ..codecs.gpa6.feedback import HapticConfig
from ..domain.settings import GlobalRecovery, validate_global
from ..codecs.gpa6.profiles import DOMAINS, ProfileConfig, integer, validate
from ..domain.devices import Driver, Operation
from ..domain.native import EditResult, Snapshot
from .access import verify_handle
from . import gpa6_write
from .journal import report_restored, rollback_error
from .native import ApexEditor, read_snapshot
from .gpa6_pad import Gpa6Pad


def snapshot(ctrl, *, expected_uid=None, recheck_info=False):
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
                              schema="openflydigi.apex6.snapshot.v1", decode=inspect_block,
                              recheck_info=recheck_info)


def _from_snapshot(snapshot, name=None):
    source = {key: snapshot["info"][key] for key in ("device_type", "features_raw", "firmware")}
    source.update(uid=snapshot["uid"], slot=snapshot["active_slot"],
                  captured_at=snapshot["captured_at"], format_versions=snapshot["format_versions"])
    blobs = {name: bytes.fromhex(snapshot["blocks"][name]["data_hex"]) for name in DOMAINS}
    config = ProfileConfig(blobs["mapping"], blobs["lighting"], blobs["motors"], source,
                           observed_global=bytes.fromhex(snapshot["blocks"]["global"]["data_hex"]),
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


def read_config(ctrl, *, name=None, expected_uid=None, verify_global=False):
    if expected_uid is not None:
        config = Apex6(ctrl, expected_uid).read(verify_global=verify_global)
        if name:
            config.name = name
            validate(config)
        return config
    if verify_global:
        raise ValueError("A recovery read requires the original controller UID")
    return _from_snapshot(_read_retry(snapshot, ctrl, expected_uid=expected_uid), name)


def _write_protocol(ctrl, capture, *, check_cancelled, cancelled, dispatched):
    if cancelled is not None:
        raise TypeError("Apex cancellation requires the selection callback")
    uid, slot = capture["uid"], capture["active_slot"]
    protocol = _read_retry(ApexEditor, ctrl, uid, check_cancelled=check_cancelled, dispatched=dispatched)
    protocol.expected_slot = slot
    if not protocol.matches_capture(capture):
        raise gpa6.ReloadRequired("Apex controller or configuration formats changed before write")

    def check_identity():
        state = _read_retry(protocol.config_state)
        if state[0] != slot or _read_retry(protocol.versions) != protocol.formats:
            raise gpa6.ReloadRequired("slot/format changed during profile restore")
        if _read_retry(protocol.uid) != uid:
            raise identity.WrongDevice("UUID changed during profile restore")
        return state

    def read_ram(ram):
        return _read_retry(protocol.read_ram, ram)

    return gpa6_write.WriteProtocol(protocol, check_identity, read_ram,
                                    build=protocol.rules,
                                    arm_step_guard=protocol.arm_step_guard)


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
        capture = _read_retry(snapshot, ctrl, expected_uid=expected_uid, recheck_info=True)
        pad = Apex6(ctrl, capture["uid"])
        before = pad.from_snapshot(capture)
        slot = before.cfg_id
        if expected_slot is not None and slot != expected_slot:
            raise gpa6.ProtocolError("active slot differs from requested restore slot")
        baseline = before.freeze()
        if expected_config is not None and not baseline.same_baseline(expected_config.freeze()):
            raise gpa6.ProtocolError("profile changed before restore")
        plan = plan_profile(baseline, wanted.freeze(), trigger_haptic=capture["info"]["trigger_haptic"],
                            restore=restore, save=save)
        return pad._execute(capture, plan, publish_recovery=publish_recovery, check_cancelled=check_cancelled)


class Apex6(Gpa6Pad[ProfileConfig]):
    """Base and Pro share a native transport. Board flags qualify actuators."""

    @cached_property
    def reader(self):
        return gpa6.Protocol(self.ctrl)

    def _status_reader(self):
        return self.reader

    def snapshot(self):
        return _read_retry(snapshot, self.ctrl, expected_uid=self.uid, recheck_info=True)

    def from_snapshot(self, capture):
        return _from_snapshot(capture)

    def _plan_editor(self, edit, capture):
        return plan_editor(edit, trigger_haptic=capture["info"]["trigger_haptic"])

    def _authorize_switch(self, baseline):
        verify_handle(self.ctrl, expected_uid=self.uid, driver=Driver.APEX6, operation=Operation.SWITCH)

    def _selection_transport(self, destination):
        return self.ctrl

    def write_protocol(self, capture, *, check_cancelled, cancelled, dispatched):
        return _write_protocol(self.ctrl, capture, check_cancelled=check_cancelled,
                               cancelled=cancelled, dispatched=dispatched)


def switch_slot(ctrl, number: int, *, expected_uid: str, expected_config: Snapshot | None,
                publish_recovery: Callable[[ProfileConfig], object], expected_slot: int | None = None,
                check_cancelled: Callable[[], None] | None = None) -> ProfileConfig:
    return Apex6(ctrl, expected_uid).switch(
        number, expected_config=expected_config, expected_slot=expected_slot,
        publish_recovery=publish_recovery, check_cancelled=check_cancelled)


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
        slot = protocol.expected_slot = fingerprint[0]
        if save:
            # A7 covers the entire slot. Bind all domains before invoking
            # the edit, including on builds without an A1 mapping checksum.
            pad = Apex6(ctrl, uid)
            capture = pad.snapshot()
            current = pad.from_snapshot(capture)
            if current.cfg_id != slot or not protocol.matches_capture(capture):
                raise gpa6.ReloadRequired("active profile changed before save")
            if current.blocks()[ram_id] != before:
                raise gpa6.ReloadRequired(f"{RAM_BLOCKS[ram_id]} changed before save")
        edit = plan_edit(ram_id, before, versions[1], transform, save=save,
                         require_v110=require_v110, prepare_analog=prepare_analog)
        wanted = edit.data
        if save:
            candidate = current.copy()
            if ram_id == 4:
                candidate.lighting = wanted
            else:
                candidate.mapping.blob[:] = wanted
            plan = plan_profile(current.freeze(), candidate.freeze(), trigger_haptic=capture["info"]["trigger_haptic"],
                                restore=False, save=True)
            result = pad._execute(capture, plan, check_cancelled=check_cancelled)
            return EditResult(result.blocks()[ram_id], slot, True, plan.before, result.freeze())
        if wanted == before:
            return EditResult(wanted, slot, False)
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
        return EditResult(wanted, slot, False)


def save_feedback(ctrl, transform, *, expected_uid):
    """Preserve scene step order while guarding all four blocks for A7."""
    with ctrl.claim(timeout=0):
        capture = _read_retry(snapshot, ctrl, expected_uid=expected_uid, recheck_info=True)
        pad = Apex6(ctrl, capture["uid"])
        before = pad.from_snapshot(capture)
        info = capture["info"]

        def haptics(profile):
            return HapticConfig(profile.mapping.blob, profile.motors.blob, haptic_grip=info["haptic_grip"],
                                trigger_haptic=info["trigger_haptic"], cfg_id=profile.cfg_id)

        config = haptics(before)
        transform(config)
        plan = plan_feedback_save(before.freeze(), config, info)
        return haptics(pad._execute(capture, plan))


def set_setting(ctrl, name, value, **options):
    """Public convenience API for callers that only need the decoded fields."""
    fields, _ = write_global(ctrl, name, value, **options)
    return fields


def write_global(ctrl, name, value, *, expected_uid=None, check_cancelled=None, dispatched=None,
                 baseline: Snapshot | None = None,
                 publish_recovery: Callable[[GlobalRecovery], None] | None = None):
    """Apply one global field and verify all other global bytes are preserved."""
    validate_global(name, value)
    field, region = global_field(name)
    with ctrl.claim(timeout=0):
        protocol = ApexEditor(ctrl, expected_uid, check_cancelled=check_cancelled, dispatched=dispatched)
        uid = protocol.selected_uid
        version = protocol.formats[0]
        before = protocol.read_ram(1)
        decoded = global_config(before, version)
        old = restorable_global(before, name)
        encoded = int(value).to_bytes(len(old), "little")
        if before[0] != 1 or before[1] not in range(4):
            raise gpa6.ReloadRequired("Invalid global settings prefix. Reload before continuing.")
        protocol.expected_slot = before[1]
        if baseline is not None:
            # Even an edit of this same field can race the page. Check
            # opaque bytes too, before accepting a no-op or publishing.
            source = baseline.source()
            if (baseline.uid != uid or baseline.slot != protocol.expected_slot
                    or baseline.blocks().get(1) != before
                    or tuple(source["format_versions"]) != protocol.formats
                    or (source["device_type"], source["features_raw"], tuple(source["firmware"])) != protocol.build):
                raise gpa6.ReloadRequired("Controller settings changed since review. Reload before writing.")

        def verify(data):
            blocks = {1: data}
            protocol.arm_step_guard(blocks)
            state = protocol.check_destination()
            gpa6_write.check_active(state, protocol.expected_slot, blocks, protocol.rules)

        verify(before)
        if old == encoded:
            return decoded, before
        if check_cancelled is not None:
            check_cancelled()
        if publish_recovery is not None:
            sku, flags, firmware = protocol.build
            publish_recovery(GlobalRecovery(uid, sku, flags, firmware, protocol.formats, name, before))
        wanted = bytearray(before)
        wanted[region] = encoded
        # A retired selection can still cancel a pending write. After the
        # first A0, finish verification and any guarded rollback unconditionally.
        sent = False

        def committing():
            nonlocal sent
            sent = True

        try:
            # A local recovery publication can outlive the controller or a
            # competing edit. Check the original RAM again inside A0 dispatch.
            protocol.arm_step_guard({1: before}, committing)
            protocol.set_global(field, encoded)
            after = protocol.read_ram(1)
            verify(after)
            if after != wanted:
                raise gpa6.ProtocolError("settings read-back differs from the requested field edit")
            return global_config(after, version), after
        except BaseException as exc:
            if not sent:
                raise
            try:
                if protocol.uid() != uid:
                    raise identity.WrongDevice("UUID changed during settings write")
                current = protocol.read_ram(1)
                if current == wanted:
                    protocol.arm_step_guard({1: current})
                    protocol.set_global(field, old)
                    current = protocol.read_ram(1)
                if current != before:
                    # An unrelated field changed or a rollback was ignored.
                    # Never overwrite the other edit or allow a later blind A7.
                    raise gpa6.ProtocolError("original global settings could not be verified")
                verify(before)
            except Exception as cleanup:
                raise rollback_error(exc, cleanup) from exc
            report_restored(exc)
            raise
