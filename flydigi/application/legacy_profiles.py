# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Legacy profile operations. A read of a slot is also a physical selection."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import ContextManager, Protocol

from ..codecs import legacy
from ..domain.devices import Operation, ResolvedTarget
from ..domain.sessions import EditSession, Recovery


class ProfileWriteRefused(Exception):
    """The requested pad, slot or profile contents no longer match the edit."""


@dataclass(frozen=True)
class Status:
    raw: int
    versions: tuple[int, ...]

    @property
    def active(self) -> int:
        return legacy.logical_slot(self.raw)


@dataclass(frozen=True)
class EditorBaseline:
    """The full, previously verified contents command 166 would persist."""

    uid: str
    raw: int
    packed: bytes
    lighting: bytes

    def draft(self) -> legacy.MappingConfig:
        return legacy.unpack_config(self.packed, self.raw)


@dataclass(frozen=True)
class WriteResult:
    packets: int
    saved: bool = False
    macro_reapplied: bool = False
    engaged_sides: tuple[str, ...] = ()
    data_version: int | None = None
    verified: bytes | None = None
    committed: EditorBaseline | None = None


class LegacyDraft:
    """One mutable view of a packed profile, including any separate macro store.

    The session retains only immutable values. Replacing the view invalidates
    consumers before they can inspect the next revision.
    """

    def __init__(self) -> None:
        self.session = EditSession()
        self.current: legacy.MappingConfig | None = None

    @property
    def profile_dirty(self) -> bool:
        return self.session.dirty

    @property
    def can_commit(self) -> bool:
        return self.session.recovery not in (Recovery.CONFLICT, Recovery.RELOAD)

    @staticmethod
    def received_slot(raw: int, value: object) -> int | None:
        if not isinstance(value, (bytes, bytearray)):
            return None
        return legacy.logical_slot(raw)

    def replace(self, config: legacy.MappingConfig | None) -> None:
        self.current = config
        self.session.invalidate()

    def open(self, packed: bytes, raw: int) -> None:
        config = legacy.unpack_config(packed, raw)
        self.session.opened(bytes(packed), self.session.slot, raw, contents=legacy.profile_contents(config))
        self.replace(config)

    def snapshot(self) -> bytes:
        if self.current is None:
            raise ValueError("No open legacy profile.")
        return legacy.pack_config(self.current)

    def mark_changed(self) -> None:
        self.session.edited(self.snapshot() if self.current is not None and self.session.slot >= 0 else None)

    def confirm(self, submitted: bytes, raw: int, result: WriteResult) -> tuple[bytes, str]:
        """Adopt only device metadata in the live draft so later local edits survive."""
        if self.current is None or self.session.raw != raw:
            raise ProfileWriteRefused("The open profile changed. Reload before continuing.")
        verified = legacy.unpack_config(result.verified or submitted, raw)
        if result.data_version is not None:
            verified.data_version = result.data_version
        self.session.invalidate()
        self.current.adopt_metadata(verified)
        packed = legacy.pack_config(verified)
        self.session.verified_bytes(packed, saved=result.saved, contents=legacy.profile_contents(verified))
        self.mark_changed()
        return packed, verified.title


@dataclass(frozen=True)
class ProfileSnapshot:
    target: ResolvedTarget
    raw: int
    packed: bytes
    title: str

    def draft(self) -> legacy.MappingConfig:
        return legacy.unpack_config(self.packed, self.raw)


@dataclass(frozen=True)
class ProfileEdit:
    slot: int
    active: int
    previous: bytes
    candidate: bytes
    save: bool
    raw: int | None = None


@dataclass(frozen=True)
class Activation:
    acknowledged: bool
    engaged_sides: tuple[str, ...] = ()


@dataclass(frozen=True)
class Unreadable:
    reason: str


@dataclass(frozen=True)
class ResetResult:
    raw: int
    profile: bytes
    saved: bool

    @property
    def slot(self) -> int:
        return legacy.logical_slot(self.raw)


class Factory(Protocol):
    def for_slot(self, cfg_id: int, code: str) -> bytes | bytearray: ...
    def lighting_for_slot(self, device_type: int, cfg_id: int) -> bytes | None: ...


@dataclass(frozen=True)
class Lighting:
    slot: int  # Exact bank ID, including Switch aliases.
    data: bytes


@dataclass(frozen=True)
class EditorSnapshot:
    """Mapping, macros and lights verified together on one running bank."""
    profile: ProfileSnapshot
    lighting: Lighting

    @property
    def slot(self) -> int:
        return legacy.logical_slot(self.profile.raw)

    @property
    def uid(self) -> str:
        return self.profile.target.uid

    @property
    def baseline(self) -> EditorBaseline:
        if self.lighting.slot != self.profile.raw:
            raise ProfileWriteRefused("Lighting belongs to another profile. Reload before saving.")
        return EditorBaseline(self.uid, self.profile.raw, self.profile.packed, self.lighting.data)


@dataclass(frozen=True)
class LightingResult:
    packets: int
    saved: bool
    observed: Lighting


class Claim(Protocol):
    """A verified handle which stays claimed through all checks and cleanup."""
    target: ResolvedTarget
    adaptive: bool

    def activate(self, slot: int) -> bool: ...
    def write_profile(self, edit: ProfileEdit, old: legacy.MappingConfig,
                      new: legacy.MappingConfig) -> WriteResult: ...
    def save_editor(self, before: EditorBaseline, *, profile: legacy.MappingConfig | None,
                    lighting: bytes | None) -> WriteResult: ...
    def reset_slot(self, slot: int, factory: Factory, *, require_active: bool) -> tuple[legacy.MappingConfig, bool]: ...
    def reset_all(self) -> None: ...
    def read_lighting(self, raw: int) -> Lighting: ...
    def write_lighting(self, before: Lighting, data: bytes, save: bool) -> LightingResult: ...
    def status(self) -> Status: ...
    def require(self, raw: int) -> None: ...
    def select(self, slot: int | None) -> legacy.MappingConfig: ...
    def replay(self, config: legacy.MappingConfig) -> tuple[str, ...]: ...
    def stage(self, slot: int, old: legacy.MappingConfig, new: legacy.MappingConfig) -> int: ...
    def commit_switch(self, destination: int, version: int) -> bool: ...
    def version_after(self, current: int) -> int: ...


class Port(Protocol):
    def claim(self, operation: Operation) -> ContextManager[Claim]: ...


def _slot(slot: int, *, xinput: bool = False) -> int:
    limit = legacy.SLOTS if xinput else legacy.SWITCH_BANK + legacy.SLOTS
    if type(slot) is not int or not 0 <= slot < limit:
        raise ValueError(f"profile slot must be 0..{limit - 1}")
    return slot


def read_status(port: Port) -> Status:
    """Passive. Neither select a profile nor start its live effects."""
    with port.claim(Operation.INSPECT) as session:
        return session.status()


def select_and_read(port: Port, slot: int) -> ProfileSnapshot:
    """Leave this slot active with its stored trigger effects engaged."""
    _slot(slot)
    with port.claim(Operation.SWITCH) as session:
        config = session.select(slot)
        session.replay(config)
        return ProfileSnapshot(session.target, config.cfg_id, legacy.pack_config(config), config.title)


def read_editor(port: Port, *, select: int | None = None) -> EditorSnapshot:
    """Only a picker click supplies a destination. Reload follows the pad.

    Both 163 and 167 can select their target. Resolve the running bank under
    the same claim as the transfers and never combine different banks.
    """
    if select is not None:
        _slot(select)
    with port.claim(Operation.SWITCH) as session:
        config = session.select(select)
        session.replay(config)
        lights = session.read_lighting(config.cfg_id)
        profile = ProfileSnapshot(session.target, config.cfg_id, legacy.pack_config(config), config.title)
        return EditorSnapshot(profile, lights)


def _activate(session: Claim, slot: int) -> Activation:
    if not session.activate(slot):
        return Activation(False)
    replayed: tuple[str, ...] = ()
    if session.adaptive:
        replayed = session.replay(session.select(slot))
    return Activation(True, replayed)


def activate(port: Port, slot: int) -> Activation:
    _slot(slot)
    with port.claim(Operation.SWITCH) as session:
        return _activate(session, slot)


def browse_restoring(port: Port, count: int) -> tuple[legacy.MappingConfig | Unreadable, ...]:
    """Browse the first count slots and restore the original bank and effects."""
    if type(count) is not int or count < 1:
        raise ValueError("expected a positive profile count")
    _slot(count - 1)
    rows, _restored = browse_slots(port, tuple(range(count)))
    return rows


def browse_slots(
    port: Port, slots: tuple[int, ...],
) -> tuple[tuple[legacy.MappingConfig | Unreadable, ...], int | None]:
    """Visit the requested slots, returning each result and the restored raw slot.

    Slot selection can discard unsaved changes on either model. Restoring a
    selection cannot recover those bytes. Never override an unrelated switch.
    Return None for the restored slot when no reactivation was necessary.
    """
    if not slots:
        raise ValueError("expected at least one profile slot")
    for slot in slots:
        _slot(slot)
    rows: list[legacy.MappingConfig | Unreadable] = []
    with port.claim(Operation.SWITCH) as session:
        previous = session.status().raw
        expected = previous
        try:
            for slot in slots:
                session.require(expected)
                try:
                    rows.append(session.select(slot))
                except legacy.ProtocolError as exc:
                    rows.append(Unreadable(str(exc)))
                finally:
                    # Even a failed transfer may already have selected its slot.
                    current = session.status()
                    if current.raw == slot or current.active == slot:
                        expected = current.raw
        finally:
            session.require(expected)
            if previous != expected:
                if not _activate(session, previous).acknowledged:
                    raise ProfileWriteRefused("Original profile selection unconfirmed. Check the controller.")
                session.require(previous)
            elif session.adaptive:
                session.replay(session.select(previous))
    return tuple(rows), previous if previous != expected else None


def apply_profile(port: Port, edit: ProfileEdit) -> WriteResult:
    """Validate the submitted snapshot before accessing the running bank."""
    _slot(edit.slot)
    _slot(edit.active, xinput=True)
    if legacy.logical_slot(edit.slot) != edit.active:
        raise ProfileWriteRefused("Switch to the edited profile before applying or saving.")
    if type(edit.save) is not bool or not edit.previous or len(edit.candidate) != len(edit.previous):
        raise ProfileWriteRefused("Missing or incompatible profile. Reload before applying.")
    old = legacy.unpack_config(edit.previous, edit.slot)
    new = legacy.unpack_config(edit.candidate, edit.slot)
    if len(new.blob) != legacy.PROFILE_BYTES:
        raise ProfileWriteRefused("Incomplete profile. Reload before applying.")
    with port.claim(Operation.SAVE if edit.save else Operation.EDIT) as session:
        if edit.raw is not None:
            session.require(_slot(edit.raw))
        return session.write_profile(edit, old, new)


def save_editor(port: Port, before: EditorBaseline, *, profile: bytes | None = None,
                lighting: bytes | None = None) -> WriteResult:
    """Stage only the submitted domain and verify both sides of the shared Save.

    The other editor may have newer local edits. Only its last verified
    baseline, including an earlier Apply, belongs in this operation.
    """
    raw = _slot(before.raw)
    if (profile is None) == (lighting is None):
        raise ProfileWriteRefused("Choose one editor to save.")
    if (not before.lighting or len(before.packed) < legacy.PROFILE_BYTES
            or (profile is not None and len(profile) != len(before.packed))
            or (lighting is not None and len(lighting) != len(before.lighting))):
        raise ProfileWriteRefused("Incomplete profile or lighting. Reload before saving.")
    candidate = legacy.unpack_config(profile, raw) if profile is not None else None
    with port.claim(Operation.SAVE) as session:
        if session.target.uid != before.uid:
            raise ProfileWriteRefused("Controller changed. Reload before saving.")
        session.require(raw)
        return session.save_editor(before, profile=candidate, lighting=lighting)


def reset_profile(port: Port, slot: int, factory: Factory, *, require_active: bool = False) -> ResetResult:
    """Select and replace a single slot with the model's factory data."""
    _slot(slot, xinput=True)
    with port.claim(Operation.RESTORE) as session:
        config, saved = session.reset_slot(slot, factory, require_active=require_active)
        session.replay(config)
        return ResetResult(config.cfg_id, legacy.pack_config(config), saved)


def reset_all_profiles(port: Port) -> ResetResult:
    """Firmware reset always covers every slot. Never infer a slot from its ACK."""
    with port.claim(Operation.RESTORE) as session:
        session.reset_all()
        status = session.status()
        config = session.select(status.raw)
        session.replay(config)
        return ResetResult(config.cfg_id, legacy.pack_config(config), True)


def read_lighting(port: Port, active: int, *, expected_raw: int | None = None) -> Lighting:
    with port.claim(Operation.INSPECT) as session:
        observed = session.status()
        if (active not in (observed.active, observed.raw)
                or (expected_raw is not None and observed.raw != expected_raw)):
            raise ProfileWriteRefused("Active profile changed. Reload from pad.")
        return session.read_lighting(observed.raw)


def apply_lighting(port: Port, before: Lighting, data: bytes, *, save: bool) -> LightingResult:
    _slot(before.slot)
    if type(save) is not bool or not before.data or len(data) != len(before.data):
        raise ProfileWriteRefused("Missing or incompatible lighting. Reload before applying.")
    with port.claim(Operation.SAVE if save else Operation.EDIT) as session:
        return session.write_lighting(before, data, save)


class Destination(Enum):
    UNSENT = "not sent"
    UNCONFIRMED = "copy unconfirmed"
    ACKNOWLEDGED = "copy acknowledged"


@dataclass(frozen=True)
class SwitchCopy:
    target: ResolvedTarget
    slot: int
    version: int
    stripped: tuple[str, ...]
    packets: int
    destination: Destination
    source_verified: bool
    issues: tuple[str, ...]


def _working(session: Claim, slot: int) -> legacy.MappingConfig:
    # Never use the selecting read itself to test whether the source is active.
    session.require(slot)
    current = session.select(slot)
    session.require(slot)
    return current


def _steps(original: legacy.MappingConfig, normalized: legacy.MappingConfig
           ) -> list[legacy.MappingConfig]:
    """Each step changes one packet, including on a separate macro transfer.

    A lost acknowledgement leaves exactly two acceptable states. A larger
    unjournalled diff could leave any prefix applied to the running source.
    """
    before = bytearray(legacy.pack_config(original))
    wanted = legacy.pack_config(normalized)
    if len(before) != len(wanted):
        raise ProfileWriteRefused("Switch copy would resize the active profile.")
    steps = []
    for offset in range(0, len(wanted), legacy.PKG_SIZE):
        packet = slice(offset, offset + legacy.PKG_SIZE)
        if before[packet] != wanted[packet]:
            before[packet] = wanted[packet]
            steps.append(legacy.unpack_config(bytes(before), original.cfg_id))
    return steps


def _restore(session: Claim, slot: int, original: legacy.MappingConfig,
             expected: tuple[bytes, ...], issues: list[str]) -> bool:
    """Never use Save or reselect the old bank to undo a RAM-only change."""
    before = legacy.profile_contents(original)
    current = _working(session, slot)
    if legacy.profile_contents(current) != before:
        if legacy.profile_contents(current) not in expected:
            raise ProfileWriteRefused("Running bytes changed outside this copy. Reload the source.")
        # Restoration can span several packets. Recheck the exact running
        # image between them, just as when normalizing the source. Otherwise
        # a replacement pad or a new edit could receive the rest of the diff.
        for step in _steps(current, original):
            try:
                session.stage(slot, current, step)
            except Exception as exc:
                # A missing reply can still mean the packet landed. The
                # guarded read below decides whether the next step is safe.
                issues.append(f"Source restoration reply failed: {exc}")
            current = _working(session, slot)
            if legacy.profile_contents(current) != legacy.profile_contents(step):
                raise ProfileWriteRefused("Source restoration did not verify. Reload the source.")
    try:
        engaged = session.replay(current)
    except ProfileWriteRefused:
        # The source itself changed while the motors were settling.
        raise
    except Exception as exc:
        session.require(slot)
        issues.append(f"Source trigger replay failed: {exc}")
    else:
        if session.adaptive:
            missing = [side for side in ("left", "right") if side not in engaged]
            if missing:
                issues.append(f"Source trigger replay unconfirmed for {', '.join(missing)}.")
    return True


def copy_to_switch(port: Port, slot: int, *, select_source: bool,
                   reviewed: bytes | None = None) -> SwitchCopy:
    """Copy the running XInput profile once, leaving the source unmodified.

    The CLI explicitly selects its source. A desktop request requires the
    reviewed source to still be running, including its exact bank and bytes.
    """
    destination = legacy.switch_cfg_id(_slot(slot, xinput=True))
    if type(select_source) is not bool or (not select_source and not reviewed):
        raise ProfileWriteRefused("Select and review the source profile before copying.")
    with port.claim(Operation.SAVE) as session:
        if not select_source:
            session.require(slot)
        original = session.select(slot)
        session.require(slot)
        before = legacy.profile_contents(original)
        if reviewed is not None and before != legacy.profile_contents(legacy.unpack_config(reviewed, slot)):
            session.replay(original)
            raise ProfileWriteRefused("Profile changed on the pad. Reload before copying.")
        normalized = original.copy()
        stripped = tuple(normalized.normalise_for_switch())
        version = session.version_after(original.data_version)
        state = Destination.UNSENT
        expected: tuple[bytes, ...] = (before,)
        packets = 0
        issues: list[str] = []
        verified = False
        try:
            current = original
            for step in _steps(original, normalized):
                expected = (legacy.profile_contents(current), legacy.profile_contents(step))
                packets += session.stage(slot, current, step)
                current = _working(session, slot)
                if legacy.profile_contents(current) != expected[1]:
                    raise ProfileWriteRefused("Source normalization did not verify.")
                expected = (expected[1],)
            session.require(slot)
            state = Destination.UNCONFIRMED
            if session.commit_switch(destination, version):
                state = Destination.ACKNOWLEDGED
        except Exception as exc:
            issues.append(str(exc))
        finally:
            # Also run on Ctrl-C. Never turn cleanup failure into a claim
            # that an acknowledged destination write was undone or retried.
            try:
                verified = _restore(session, slot, original, expected, issues)
            except Exception as exc:
                issues.append(f"Source unconfirmed: {exc}")
        return SwitchCopy(session.target, destination, version, stripped, packets,
                          state, verified, tuple(issues))
