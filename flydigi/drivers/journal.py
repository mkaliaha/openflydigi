# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Verify each ordered effect and roll back only this transaction's exact bytes."""
import zlib

from .. import gpa6
from ..domain.devices import OperationCancelled
from ..codecs.gpa6.blocks import RAM_BLOCKS, global_field
from ..codecs.gpa6.motors import MotorConfig, SIDES


class RolledBack(gpa6.ProtocolError):
    """The operation failed and the original RAM was verified again."""


class RollbackTimeout(gpa6.ReplyTimeout, RolledBack):
    """The original failure was a lost acknowledgement."""


class RollbackIncomplete(gpa6.ReloadRequired):
    """The reviewed state could not be established after a possible effect."""


class UnrecoveredTimeout(gpa6.ReplyTimeout, RollbackIncomplete):
    """A missing acknowledgement left RAM uncertain."""


def rollback_error(exc, cleanup):
    kind = UnrecoveredTimeout if isinstance(exc, gpa6.ReplyTimeout) else RollbackIncomplete
    return kind(f"{exc}; rollback incomplete: {cleanup}")


def report_restored(exc):
    # Preserve cancellation, disconnect, identity and stale-selection handling.
    if isinstance(exc, gpa6.ProtocolError) and not isinstance(exc, gpa6.ReloadRequired):
        kind = RollbackTimeout if isinstance(exc, gpa6.ReplyTimeout) else RolledBack
        raise kind(f"{exc}. Original RAM verified after rollback.") from exc


class SaveUnconfirmed(gpa6.ReloadRequired):
    """RAM verification cannot prove flash persistence after a missing reply."""


class SaveTimeout(gpa6.ReplyTimeout, SaveUnconfirmed):
    """A missing Save reply still counts as a timeout for protocol callers."""


def _save_slot(protocol, slot, *, verify, expected_mapping):
    # This stage is outside the rollback journal. Even a refused Save can
    # follow changes that are already active in RAM.
    try:
        verify()
        protocol.save_slot(slot, expected_mapping=expected_mapping)
    except (OperationCancelled, gpa6.ReloadRequired):
        # Keep the more specific stale-state or cancellation report.
        # Neither authorizes retry or rollback.
        raise
    except Exception as exc:
        error = SaveTimeout if isinstance(exc, gpa6.ReplyTimeout) else SaveUnconfirmed
        raise error(f"Save unconfirmed. Reload and verify after reconnect. {exc}") from exc


def write_profile_steps(protocol, slot, initial, steps, *, check_identity, read_ram, save=False,
                        verify_staged=False, arm_step_guard=None, verify_mapping_crc=False):
    """Apply ordered global, mapping, lighting and trigger writes under the caller's claim.

    The caller supplies its participating blocks and read/identity guards.
    For verify_mapping_crc, include RAM 5 and return A1 from check_identity.
    Journal each mutation before sending it, since a lost ACK can follow a
    successful write. A guarded transport calls the supplied callback after
    its final check, just before transmission. An aborted staging transfer
    cannot own a concurrent change even if the bytes match the proposal.
    """

    if save and arm_step_guard is None:
        raise ValueError("A full-slot dispatch guard is required for Save")

    def read_state():
        check_identity()
        state = {ram: read_ram(ram) for ram in initial}
        # A local remap can finish while RAM 6 is being read. Use the
        # guard's A1 reply to catch it on builds with a known checksum.
        active = check_identity()
        if verify_mapping_crc:
            gpa6.check_mapping_crc(active, state[5], "during profile verification")
        return state

    def verify(expected):
        observed = read_state()
        changed = [RAM_BLOCKS[ram] for ram, value in expected.items() if observed[ram] != value]
        if changed:
            raise gpa6.ReloadRequired(f"{', '.join(changed)} changed during configuration write")

    def write(ram, selector, prior, after, *, rollback=False):
        def record():
            journal.append((ram, selector, prior, after))

        if arm_step_guard is not None:
            # Arm any transport-level guards for this direction of the step,
            # including a rollback after a lost acknowledgment.
            arm_step_guard(prior, None if rollback else record)
        on_dispatch = record if arm_step_guard is None and not rollback else None
        old, new = prior[ram], after[ram]
        if ram == 1:
            field, region = global_field(selector)
            protocol.set_global(field, new[region], on_dispatch=on_dispatch)
        elif ram == 6:
            trigger = MotorConfig(new).trigger(selector)
            protocol.configure_trigger(SIDES.index(selector), trigger["mode"], trigger["params"],
                                       on_dispatch=on_dispatch)
        else:
            # Only measured builds can guarantee A3 preserves A4 staging.
            # Keep the final dispatch guard after the full comparison.
            protocol.write_ram(ram, new, expected=(slot, len(old), zlib.crc32(old)),
                               before_commit=(lambda: verify(prior)) if verify_staged else None,
                               previous_mapping=prior.get(5),
                               on_commit=on_dispatch)

    expected = initial
    journal = []
    try:
        for ram, old, new, selector in steps:
            if old != expected[ram]:
                raise gpa6.ProtocolError("inconsistent configuration write sequence")
            # Full-profile writes recheck every fingerprint at dispatch, so
            # reuse the preceding read-back between adjacent guarded steps.
            # Narrow edits without such a guard still need a fresh preflight.
            if arm_step_guard is None or expected is initial:
                verify(expected)
            prior = expected
            expected = {**prior, ram: new}
            write(ram, selector, prior, expected)
            verify(expected)
        if not steps:
            verify(expected)
    except BaseException as exc:
        try:
            for ram, selector, prior, after in reversed(journal):
                current = read_state()
                if current == prior:
                    continue
                if current != after:
                    raise gpa6.ProtocolError("concurrent or partial profile change; automatic rollback refused")
                write(ram, selector, after, prior, rollback=True)
                verify(prior)
        except BaseException as cleanup:
            raise rollback_error(exc, cleanup) from exc
        if journal:
            report_restored(exc)
        raise

    if save:
        # Even a failed A7 can follow already persisted edits. Keep Save
        # outside rollback, re-read before it, and arm a last check inside
        # dispatch in case another writer acts after the full read.
        arm_step_guard(expected, None)
        _save_slot(protocol, slot, verify=lambda: verify(expected),
                   expected_mapping=expected[5] if verify_mapping_crc else None)
