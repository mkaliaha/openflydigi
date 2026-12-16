# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Verify each ordered effect and roll back only this transaction's exact bytes."""
import zlib

from .. import gpa6
from ..domain.devices import OperationCancelled
from ..codecs.gpa6.blocks import RAM_BLOCKS, global_field
from ..codecs.gpa6.motors import MotorConfig, SIDES
from .gpa6_write import check_active, check_ram, read_retry


class WriteTimeout(gpa6.ReplyTimeout, gpa6.ReloadRequired):
    """One edit may have landed. Never repeat or undo it on a timeout."""

    def __init__(self, cause):
        super().__init__(f"Write unconfirmed. Reload before editing again. {cause}")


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


def _save_slot(protocol, slot, *, expected_mapping):
    # This stage is outside the rollback journal. Even a refused Save can
    # follow changes that are already active in RAM.
    try:
        protocol.save_slot(slot, expected_mapping=expected_mapping)
    except (OperationCancelled, gpa6.ReloadRequired):
        # Keep the more specific stale-state or cancellation report.
        # Neither authorizes retry or rollback.
        raise
    except Exception as exc:
        error = SaveTimeout if isinstance(exc, gpa6.ReplyTimeout) else SaveUnconfirmed
        raise error(f"Save unconfirmed. Reload and verify after reconnect. {exc}") from exc


def write_profile_steps(protocol, initial, steps, *, save=False):
    """Apply ordered writes on a claim-bound editor, including narrow Apply.

    Record a mutation after the final dispatch guard, before transmission.
    A lost acknowledgement can follow a successful write, but an aborted
    staging transfer cannot own an external edit with matching bytes.
    """
    slot = protocol.expected_slot
    verify_mapping_crc = 5 in initial and protocol.rules.verify_mapping_crc
    if save and initial.keys() != RAM_BLOCKS.keys():
        raise ValueError("A full-slot dispatch guard is required for Save")

    def read_state():
        state = {ram: read_retry(protocol.read_ram, ram) for ram in initial}
        # A local remap can finish while RAM 6 is being read. Use the
        # guard's A1 reply to catch it on builds with a known checksum.
        active = protocol.verify_slot()
        if verify_mapping_crc:
            gpa6.check_mapping_crc(active, state[5], "during profile verification")
        return state

    def verify(expected):
        if protocol.bound:
            # Verify every block by slot, length and CRC32.
            check_ram(protocol, slot, expected, motors_first=True)
            check_active(protocol.verify_slot(), slot, expected, protocol.rules)
            return
        observed = read_state()
        changed = [RAM_BLOCKS[ram] for ram, value in expected.items() if observed[ram] != value]
        if changed:
            raise gpa6.ReloadRequired(f"{', '.join(changed)} changed during configuration write")

    def write(ram, selector, prior, after, *, rollback=False):
        def record():
            journal.append((ram, selector, prior, after))

        protocol.arm_step_guard(prior, None if rollback else record,
                                verified_ram=None if rollback else verified_ram)
        old, new = prior[ram], after[ram]
        if ram == 1:
            field, region = global_field(selector)
            protocol.set_global(field, new[region])
        elif ram == 6:
            trigger = MotorConfig(new).trigger(selector)
            protocol.configure_trigger(SIDES.index(selector), trigger["mode"], trigger["params"])
        else:
            # Connected editors check staging in check_commit on qualified builds.
            compare_staging = protocol.rules.verify_staged and not protocol.bound
            protocol.write_ram(ram, new, expected=(slot, len(old), zlib.crc32(old)),
                               before_commit=(lambda: verify(prior)) if compare_staging else None,
                               previous_mapping=prior.get(5))

    expected = initial
    journal = []
    verified_ram = None
    try:
        for ram, old, new, selector in steps:
            if old != expected[ram]:
                raise gpa6.ProtocolError("inconsistent configuration write sequence")
            if expected is initial and not protocol.bound:
                verify(expected)
            prior = expected
            expected = {**prior, ram: new}
            write(ram, selector, prior, expected)
            if protocol.cached_review:
                # A4 verifies the upload. A0 and trigger commands need
                # a separate fingerprint of the changed block.
                if ram in (1, 6):
                    check_ram(protocol, slot, {ram: new})
                verified_ram = ram
            else:
                verify(expected)
        if not steps and not save and (not protocol.bound or protocol.cached_review):
            verify(expected)
    except BaseException as exc:
        # A standalone edit has no earlier steps to repair. In particular
        # a lost reply can mean the requested bytes are already active.
        if len(steps) == 1:
            if journal and isinstance(exc, gpa6.ReplyTimeout):
                raise WriteTimeout(exc) from exc
            raise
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
        # A7 stays outside rollback. The desktop checks all fingerprints
        # and the active slot in save_slot immediately before dispatch.
        protocol.arm_step_guard(expected, verified_ram=verified_ram)
        _save_slot(protocol, slot, expected_mapping=expected[5] if verify_mapping_crc else None)
