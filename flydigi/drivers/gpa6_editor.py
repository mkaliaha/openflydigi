# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Claim-bound GPA6 editor and last-moment checks for persistent commands."""
from __future__ import annotations

from .. import identity, gpa6
from ..codecs.gpa6 import rules
from ..codecs.gpa6.blocks import RAM_BLOCKS
from ..domain.devices import Driver
from . import journal
from .gpa6_capture import build_id, read_domains, source, verified_uid
from .gpa6_write import MutationGate, check_active, check_ram, read_retry


class Gpa6Editor(gpa6.Protocol):
    """Claim-local target evidence for persistent configuration commands.

    Keep identification outside the sample loop. Only the configuration
    entry points use this editor. Runtime mode and grip output use their
    independent session and transport lifetimes.
    """

    def __init__(self, ctrl, expected_uid, info=None, *, driver, check_cancelled=None, dispatched=None, reader=None):
        self._gate = MutationGate(check_cancelled, dispatched)
        super().__init__(ctrl)
        self.bound = reader is not None
        self.cached_review = False
        if reader is not None:
            self.selected_uid = reader.uid
            self.formats = reader.versions
            info = reader.found["info"]
        else:
            if info is None:
                info = self.info()
            self.selected_uid = verified_uid(self, driver, expected_uid)
            self.formats = self.versions()
        self.device_info = info
        self.build = build_id(info)
        self.expected_slot = None
        self._other_slots = {}
        self._domains = None
        self.rules = rules.from_info(info)
        self.arm_step_guard(None)

    def check_source(self, origin):
        if (self.selected_uid != origin["uid"] or self.build != build_id(origin)
                or self.formats != tuple(origin["format_versions"])):
            raise gpa6.ReloadRequired("Controller or configuration formats changed before write")

    def bind(self, capture):
        """Freeze authority for a whole-slot transaction on this handle."""
        self._bind(source(capture))
        self._other_slots = {i: crc for i, crc in enumerate(capture["slot_crc16"]) if i != self.expected_slot}

    def bind_review(self, origin):
        """A routine desktop edit has the active blocks and a qualified handle."""
        if not self.bound:
            raise ValueError("A cached review requires the selected controller connection")
        self._bind(origin)
        self.cached_review = True

    def _bind(self, origin):
        if self.expected_slot is not None:
            raise ValueError("A controller editor can only be bound once")
        self.check_source(origin)
        self._domains = RAM_BLOCKS.keys()
        self.expected_slot = origin["slot"]
        self.arm_step_guard(None)

    def apply_steps(self, initial, steps, *, save=False):
        """Use the same journal for full reviews and standalone Apex edits."""
        journal.write_profile_steps(self, initial, steps, save=save)

    def _checked_state(self, when):
        return self.check_state(self.config_state(), when)

    def check_state(self, state, when):
        if state[0] != self.expected_slot or any(state[i + 1] != crc for i, crc in self._other_slots.items()):
            raise gpa6.ReloadRequired(f"active profile changed {when} or another slot changed")
        return state

    def verify_identity(self):
        # The journal brackets each full readback with a coherent identity.
        # A timeout here may repeat the reads, never the command itself.
        def verify():
            state = self._checked_state("during write")
            if self.bound:
                self.ctrl.check_connected()
                return state
            if self.versions() != self.formats:
                raise gpa6.ReloadRequired("Configuration formats changed during write")
            if build_id(self.info()) != self.build or self.uid() != self.selected_uid:
                raise identity.WrongDevice("Controller or firmware changed during write")
            return state
        return read_retry(verify)

    def check_abort(self):
        # Discard staging after local edits, but never on a different peer.
        self.arm_step_guard(None)
        if self.expected_slot is not None:
            self._checked_state("before abort")
        if not self.bound and self.versions() != self.formats:
            raise gpa6.ReloadRequired("Configuration formats changed before abort")
        self.check_destination(staging=True)

    def arm_step_guard(self, blocks, record=None, *, verified_ram=None):
        """Guard the start of one operation and record only the mutation.

        Consume the initial fingerprints at Begin. A separate commit
        guard can check them again without blocking a later A4 abort.
        """
        self._expected_blocks = None if blocks is None else dict(blocks)
        self._fingerprints = self._expected_blocks
        if self.cached_review and blocks is not None:
            # Reuse the previous step's final A3 under this same claim.
            # Check globals at Commit or with A1 for whole-slot saves.
            self._fingerprints = {ram: data for ram, data in blocks.items()
                                  if ram != verified_ram and not (ram == 1 and self.rules.verify_global_crc)}
        self._slot_checked = False
        self._gate.arm(record)

    def check_begin(self, ram_id, expected):
        if not self.cached_review:
            return super().check_begin(ram_id, expected)
        # Refuse stale lighting, mapping or motors before starting an upload.
        self.check_destination(staging=True)

    def _check_reviewed_ram(self, blocks):
        # Every A3 reply binds its CRC32 to the active slot. Check mapping
        # last to catch a remap while querying the other blocks.
        check_ram(self, self.expected_slot, blocks)
        self.ctrl.check_connected()
        self._slot_checked = True

    def check_direct_write(self):
        if self.cached_review and self._expected_blocks is not None:
            self._check_reviewed_ram(self._expected_blocks)
        else:
            super().check_direct_write()

    def check_commit(self, ram_id, expected, previous_mapping, *, reviewed):
        if self.rules.verify_staged and self._expected_blocks is not None:
            blocks = self._expected_blocks
            if self.cached_review:
                # Check the upload target again, plus both payloads that
                # A1 would cover. For a mapping upload this takes two A3s.
                self._check_reviewed_ram({ram: blocks[ram] for ram in (ram_id, 1, 5)})
                return
            check_ram(self, self.expected_slot, blocks)
        super().check_commit(ram_id, expected, previous_mapping, reviewed=reviewed)

    def verify_written(self, ram_id, data, expected):
        if not self.cached_review:
            return super().verify_written(ram_id, data, expected)
        if self.ram_info(ram_id) != expected:
            raise gpa6.ProtocolError("configuration write read-back mismatch")

    def check_dispatch(self, *, staging=False):
        # Every mutation requires a fresh slot check. Chunks need no reads.
        # Abort can discard the staging buffer even after a local remap.
        if self._expected_blocks is None or self._expected_blocks.keys() != self._domains:
            raise gpa6.ProtocolError("A write requires a fresh check of all reviewed RAM")
        if not staging and not self._slot_checked:
            raise gpa6.ProtocolError("Missing active profile check before mutation")
        if not staging:
            self._expected_blocks = None
        self._gate.before_send(staging=staging)
        # A failed preflight must not consume the next attempt's fingerprints.
        # After A4 Begin, only qualified builds can repeat A3 before commit.
        self._fingerprints = None

    def check_destination(self, when="before dispatch", *, staging=False):
        if not self.bound and not staging and self.versions() != self.formats:
            raise gpa6.ReloadRequired("Configuration formats changed before dispatch")
        if self._fingerprints is not None:
            check_ram(self, self.expected_slot, self._fingerprints, motors_first=self.bound)
        if not self.bound and build_id(self.info()) != self.build:
            raise identity.WrongDevice("Controller model, capabilities or firmware changed before dispatch")
        state = self._checked_state(when) if self.expected_slot is not None and not staging else None
        if state is not None and self._expected_blocks is not None:
            check_active(state, self.expected_slot, self._expected_blocks, self.rules)
        if self.bound:
            self.ctrl.check_connected()
        elif self.uid() != self.selected_uid:
            raise identity.WrongDevice("selected controller UUID changed before dispatch")
        self._slot_checked = state is not None
        return state


class ApexEditor(Gpa6Editor):
    """Apex also exposes narrow operations without a preceding full snapshot."""

    def __init__(self, ctrl, expected_uid, *, check_cancelled=None, dispatched=None, reader=None):
        info = identity.require(ctrl, "k6")["info"] if reader is None else None
        super().__init__(ctrl, expected_uid, info, driver=Driver.APEX6,
                         check_cancelled=check_cancelled, dispatched=dispatched, reader=reader)

    def read_domains(self, *domains, expected_slot=None):
        """A low-level Apply can work even when unrelated blocks are unreadable."""
        if domains not in ((4,), (5,), (5, 6)) or self.expected_slot is not None:
            raise ValueError("Expected a fresh lighting, mapping or feedback editor")
        self.expected_slot, blocks = read_domains(self, domains, expected_slot=expected_slot)
        self._domains = blocks.keys()
        self.verify_identity()
        return blocks
