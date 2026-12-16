# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex GPA6 profile operations on one claimed controller."""
from __future__ import annotations

from .. import gpa6, identity
from ..application.apex_profiles import plan_edit, plan_feedback_edit
from ..application.gpa6_profiles import EditorWrite, plan_active, plan_profile
from ..codecs.gpa6.blocks import RAM_BLOCKS
from ..codecs.gpa6.profiles import ProfileConfig, integer, validate
from ..domain.devices import Driver
from ..domain.gpa6_profile import EditResult, RestoreScope
from . import gpa6_capture, gpa6_write
from .journal import report_restored, rollback_error
from .gpa6_editor import ApexEditor
from .gpa6_pad import Gpa6Pad


def snapshot(ctrl, *, expected_uid=None, recheck_info=False, operation=None):
    """Read the active RAM after identifying the selected Apex on this handle."""
    return gpa6_capture.read(ctrl, expected_uid=expected_uid, driver=Driver.APEX6, operation=operation,
                             recheck_info=recheck_info)


def read_config(ctrl, *, name=None, expected_uid=None, verify_global=False):
    if expected_uid is not None:
        config = Apex6(ctrl, expected_uid).read(verify_global=verify_global)
    else:
        if verify_global:
            raise ValueError("A recovery read requires the original controller UID")
        capture = gpa6_write.read_retry(snapshot, ctrl)
        config = Apex6(ctrl, capture["uid"]).from_snapshot(capture)
    if name:
        config.name = name
        config.validate()
    return config


def write_config(ctrl, config, *, save=False, expected_uid=None, expected_slot=None,
                 expected_config=None, publish_recovery=None, restore=False, full=False, edit_globals=False,
                 check_cancelled=None, cancelled=None, dispatched=None):
    """Restore to the active slot with full preflight and exact-state rollback.

    publish_recovery receives a fresh recovery ProfileConfig before any mutation;
    the CLI persists it in the library. The callback must succeed before writes.
    Pass restore=True for a captured package, never for a new mapping edit.
    This permits a byte-exact 1.9 recovery on its original Pro slot.
    An explicit save failure reports uncertainty without rolling RAM back.
    The device does not offer an atomic transaction across these domains.
    """
    if type(full) is not bool or (full and not restore):
        raise ValueError("Full recovery requires explicit restore intent")
    if type(edit_globals) is not bool or edit_globals and restore:
        raise ValueError("A local settings edit cannot be combined with restore")
    if (full or edit_globals) and (expected_config is None or not callable(publish_recovery)):
        raise ValueError("Global changes require a reviewed configuration and recovery backup")
    wanted = config.copy()
    validate(wanted)
    if expected_slot is not None and not integer(expected_slot, 0, 3):
        raise ValueError("expected slot must be an integer in 0..3")
    with ctrl.claim(timeout=0):
        capture = gpa6_write.read_retry(snapshot, ctrl, expected_uid=expected_uid, recheck_info=True)
        pad = Apex6(ctrl, capture["uid"])
        before = pad.from_snapshot(capture)
        slot = before.cfg_id
        if expected_slot is not None and slot != expected_slot:
            raise gpa6.ProtocolError("active slot differs from requested restore slot")
        baseline = before.freeze()
        if expected_config is not None and not baseline.same_baseline(expected_config.freeze()):
            raise gpa6.ProtocolError("profile changed before restore")
        scope = RestoreScope.APEX_FULL if full or edit_globals else RestoreScope.APEX_PROFILE
        plan = plan_profile(scope, baseline, wanted.freeze(), restore=restore, save=save)
        return pad._execute(capture, plan, publish_recovery=publish_recovery, check_cancelled=check_cancelled,
                            cancelled=cancelled, dispatched=dispatched)


class Apex6(Gpa6Pad[ProfileConfig]):
    """Base and Pro share a GPA6 transport. Board flags qualify actuators."""

    driver = Driver.APEX6
    config_type = ProfileConfig
    recovery_required = False

    def _editor(self, *, check_cancelled, dispatched):
        return ApexEditor(self.ctrl, self.uid, check_cancelled=check_cancelled, dispatched=dispatched)


def edit_ram(ctrl, ram_id, transform, *, save=False, expected_uid=None, require_v110=False,
             prepare_analog=False, expected_slot: int | None = None, check_cancelled=None,
             publish_recovery=None) -> EditResult:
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
        reviewed = save or publish_recovery is not None
        if reviewed:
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
        if reviewed:
            candidate = current.copy()
            if ram_id == 4:
                candidate.lighting = wanted
            else:
                candidate.mapping.blob[:] = wanted
            edit_request = EditorWrite(current.freeze(), candidate.freeze(), lighting=ram_id == 4, save=save)
            plan = plan_active(pad.driver, edit_request)
            result = pad._execute(capture, plan, check_cancelled=check_cancelled, publish_recovery=publish_recovery)
            return EditResult(result.blocks()[ram_id], slot, save, plan.before, result.freeze())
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


def edit_feedback(ctrl, transform, *, expected_uid, expected_slot, save, publish_recovery):
    """Preserve scene step order while guarding all four blocks for A7."""
    with ctrl.claim(timeout=0):
        capture = gpa6_write.read_retry(snapshot, ctrl, expected_uid=expected_uid, recheck_info=True)
        pad = Apex6(ctrl, capture["uid"])
        before = pad.from_snapshot(capture)
        if expected_slot is not None and before.cfg_id != expected_slot:
            raise gpa6.ReloadRequired("profile changed before feedback edit")
        config = before.feedback()
        transform(config)
        plan = plan_feedback_edit(before.freeze(), config, capture["info"], save=save)
        return pad._execute(capture, plan, publish_recovery=publish_recovery).feedback()
