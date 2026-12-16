# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex GPA6 profile operations on one claimed controller."""
from __future__ import annotations

from .. import gpa6
from ..application.apex_profiles import edit_block, plan_feedback_edit
from ..application.gpa6_profiles import EditorWrite, plan_active, plan_profile
from ..codecs.gpa6.blocks import RAM_BLOCKS
from ..codecs.gpa6.profiles import ProfileConfig, integer, validate
from ..domain.devices import Driver
from ..domain.gpa6_profile import EditResult, RestoreScope, Step
from . import gpa6_capture, gpa6_write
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


def _write(ctrl, expected_uid, prepare, **options):
    """Direct Apex callers may identify the pad on this claim without discovery."""
    with ctrl.claim(timeout=0):
        capture = gpa6_write.read_retry(snapshot, ctrl, expected_uid=expected_uid, recheck_info=True)
        return Apex6(ctrl, capture["uid"])._execute(capture, prepare, **options)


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

    def prepare(baseline):
        if expected_slot is not None and baseline.slot != expected_slot:
            raise gpa6.ProtocolError("active slot differs from requested restore slot")
        if expected_config is not None and not baseline.same_baseline(expected_config.freeze()):
            raise gpa6.ProtocolError("profile changed before restore")
        scope = RestoreScope.APEX_FULL if full or edit_globals else RestoreScope.APEX_PROFILE
        return plan_profile(scope, baseline, wanted.freeze(), restore=restore, save=save)

    return _write(ctrl, expected_uid, prepare, publish_recovery=publish_recovery, check_cancelled=check_cancelled,
                  cancelled=cancelled, dispatched=dispatched)


class Apex6(Gpa6Pad[ProfileConfig]):
    """Base and Pro share a GPA6 transport. Board flags qualify actuators."""

    driver = Driver.APEX6
    config_type = ProfileConfig
    recovery_required = False

    def _editor(self, *, check_cancelled, dispatched):
        return ApexEditor(self.ctrl, self.uid, check_cancelled=check_cancelled, dispatched=dispatched,
                          reader=self.bound_reader())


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
        editor = ApexEditor(ctrl, expected_uid, check_cancelled=check_cancelled)
        blocks = editor.read_domains(ram_id, expected_slot=expected_slot)
        old = blocks[ram_id]
        slot = editor.expected_slot

        def apply():
            return edit_block(ram_id, old, editor.formats[1], transform,
                              require_v110=require_v110, prepare_analog=prepare_analog)

        if not save and publish_recovery is None:
            wanted = apply()
            if wanted != old:
                editor.apply_steps(blocks, (Step(ram_id, old, wanted),))
            return EditResult(wanted, slot, False)

        # A local shortcut can complete on the first A1. Keep the original
        # A3 bytes when widening this edit to a whole-slot review.
        reviewed = None

        def prepare(baseline):
            nonlocal reviewed
            editor.check_source(baseline.source())
            if baseline.slot != slot or baseline.block(ram_id) != old:
                raise gpa6.ReloadRequired(f"{RAM_BLOCKS[ram_id]} changed before save")
            reviewed = baseline
            candidate = ProfileConfig.thaw(baseline)
            if ram_id == 4:
                candidate.lighting = apply()
            else:
                candidate.mapping.blob[:] = apply()
            request = EditorWrite(baseline, candidate.freeze(), lighting=ram_id == 4, save=save)
            return plan_active(Driver.APEX6, request)

        pad = Apex6(ctrl, editor.selected_uid)
        result = pad._write(prepare, check_cancelled=check_cancelled, publish_recovery=publish_recovery)
        return EditResult(result.blocks()[ram_id], slot, save, reviewed, result.freeze())


def edit_feedback(ctrl, transform, *, expected_uid, expected_slot, save, publish_recovery):
    """Preserve scene step order while guarding all four blocks for A7."""
    def prepare(baseline):
        if expected_slot is not None and baseline.slot != expected_slot:
            raise gpa6.ReloadRequired("profile changed before feedback edit")
        return plan_feedback_edit(baseline, transform, save=save)

    return _write(ctrl, expected_uid, prepare, publish_recovery=publish_recovery).feedback()
