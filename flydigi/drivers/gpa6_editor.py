# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Claim-bound GPA6 editor and last-moment checks for persistent commands."""
from __future__ import annotations

import zlib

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
        if state[0] != self.expected_slot:
            raise gpa6.ReloadRequired(f"Active profile changed {when}")
        return state

    def verify_slot(self):
        # The full identity is qualified on this claimed handle. Only the
        # active slot and the profile contents can change in place.
        self.ctrl.check_connected()
        return read_retry(self._checked_state, "during write")

    def check_abort(self):
        # Staging belongs to the interface even after a slot shortcut.
        self.arm_step_guard(None)
        self.ctrl.check_connected()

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
            # check_destination includes the target's fingerprint.
            if self._fingerprints is None or ram_id not in self._fingerprints:
                raise gpa6.ProtocolError("Missing reviewed upload target")
            data = self._fingerprints[ram_id]
            if expected != (self.expected_slot, len(data), zlib.crc32(data)):
                raise gpa6.ReloadRequired("Upload differs from the reviewed target")
            self.check_destination()
            return
        # Begin and data packets affect staging only. On qualified builds
        # check the target, globals and mapping once, immediately before Commit.
        if self.rules.verify_staged and self._fingerprints is not None:
            self._fingerprints = {ram: data for ram, data in self._fingerprints.items()
                                  if ram not in (ram_id, 1, 5)} or None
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
                # Mapping is last so a local remap during staging is visible.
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
        if self._fingerprints is not None:
            check_ram(self, self.expected_slot, self._fingerprints, motors_first=self.bound)
        state = self._checked_state(when) if self.expected_slot is not None and not staging else None
        if state is not None and self._expected_blocks is not None:
            check_active(state, self.expected_slot, self._expected_blocks, self.rules)
        self.ctrl.check_connected()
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
        self.verify_slot()
        return blocks
