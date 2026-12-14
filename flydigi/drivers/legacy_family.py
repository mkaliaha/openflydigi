# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Guarded operations on one verified, claimed legacy controller."""
from __future__ import annotations

from abc import ABC, abstractmethod
from threading import Event
from typing import Any, Callable

from .. import effects, identity, lighting
from ..application.legacy_profiles import (
    EditorBaseline, Factory, Lighting, LightingResult, ProfileEdit, ProfileWriteRefused, Status, WriteResult,
)
from ..codecs import legacy
from ..codecs.legacy.macros import MACRO_STORE_DATA_BYTES
from ..domain.devices import ResolvedTarget
from . import legacy_profiles as packets


class LegacyPad(ABC):
    """One exact-bank workflow shared by all legacy models.

    The caller holds the HID claim for the entire lifetime of this object.
    No selecting I/O occurs between discovering a model and checking its UID.
    """

    def __init__(self, ctrl: Any, target: ResolvedTarget, dispatched: Event | None = None,
                 check_cancelled: Callable[[], None] | None = None) -> None:
        self.check_cancelled = check_cancelled
        self.ctrl = ctrl
        self.dispatched = dispatched
        self.target = target
        self.code = target.observation.code or ""
        self.adaptive = identity.can(self.code, "adaptive_triggers")

    def _dispatch(self) -> None:
        if self.check_cancelled is not None:
            self.check_cancelled()
            # Switch restoration is mandatory once normalization has begun.
            self.check_cancelled = None

    def _identity(self) -> None:
        if identity.read_uid(self.ctrl) != self.target.uid:
            raise ProfileWriteRefused("Controller changed. Reload the selected profile.")

    def status(self, *, guarded: bool = False) -> Status:
        state = packets.read_status(self.ctrl, single_attempt=guarded)
        if state is None:
            raise ProfileWriteRefused("Active profile unavailable.")
        return Status(state["raw_active"], tuple(state["versions"]))

    def require(self, raw: int) -> None:
        self._identity()
        if self.status(guarded=True).raw != raw:
            raise ProfileWriteRefused("Active profile changed. Use Reload from pad before continuing.")

    def _packet_guard(self, raw: int) -> Callable[[], None] | None:
        obs = self.target.observation
        return packets.packet_guard(self.ctrl, raw, self.target.uid, obs.device_type, obs.firmware,
                                    refusal=ProfileWriteRefused)

    def select(self, slot: int | None) -> legacy.MappingConfig:
        self._identity()
        # 163 selects its argument. For Reload, make 161 the last exchange
        # before dispatch and preserve even a bank hidden by the picker.
        raw = self.status(guarded=True).raw if slot is None else slot
        if self.check_cancelled is not None:
            self.check_cancelled()

        def guard() -> None:
            if slot is None:
                self.require(raw)
            else:
                self._selected(raw)
            if self.check_cancelled is not None:
                self.check_cancelled()

        config = packets.select_and_read(self.ctrl, raw, guard=guard)
        self._record_selection(raw, config)
        if slot is None and config.cfg_id != raw:
            raise ProfileWriteRefused("Active profile changed. Reload from pad.")
        return config

    def _record_selection(self, slot: int, config: legacy.MappingConfig) -> None:
        # A logical request may return an alias. Bind every later effect to
        # the exact bank observed after this selecting read.
        config.cfg_id = self._selected(slot)
        if config.macro_store is not None:
            config.macro_store.cfg_id = config.cfg_id

    def replay(self, config: legacy.MappingConfig) -> tuple[str, ...]:
        return ()

    @abstractmethod
    def reactivate_macros(self, raw: int, old: legacy.MappingConfig, new: legacy.MappingConfig) -> bool:
        """Whether the device acknowledged reactivation of this staged macro change."""

    def stage(self, slot: int, old: legacy.MappingConfig, new: legacy.MappingConfig) -> int:
        self.require(slot)
        if old.macro_store is not None and old.macro_store.firmware_layout:
            # The final four bytes are outside the firmware's storage buffer.
            # Late readback, not the reviewed transfer, supplies this padding.
            new = new.copy()
            new.macro_store.blob[MACRO_STORE_DATA_BYTES:] = old.macro_store.blob[MACRO_STORE_DATA_BYTES:]
        self._dispatch()
        return packets.write_config(self.ctrl, slot, new, old=old, before_run=lambda: self.require(slot),
                                    before_packet=self._packet_guard(slot))

    def commit_switch(self, destination: int, version: int) -> bool:
        self._dispatch()
        return packets.save_switch_config(self.ctrl, destination, version)

    def version_after(self, current: int) -> int:
        return packets.next_data_version(current)

    def activate(self, slot: int) -> bool:
        self._identity()
        self._dispatch()
        if not packets.apply_config(self.ctrl, slot):
            return False
        self._selected(slot)
        return True

    def _selected(self, slot: int) -> int:
        self._identity()
        observed = self.status(guarded=True)
        if slot not in (observed.raw, observed.active):
            raise ProfileWriteRefused("Active profile changed. Reload before continuing.")
        return observed.raw

    def reset_slot(self, slot: int, factory: Factory, *, require_active: bool) -> tuple[legacy.MappingConfig, bool]:
        config, saved = packets.reset_config(self.ctrl, slot, factory=factory,
                                            require_active=require_active,
                                            expected_uid=self.target.uid, check_cancelled=self._dispatch)
        self._record_selection(slot, config)
        return config, saved

    def reset_all(self) -> None:
        self._dispatch()
        if not packets.reset_all_configs(self.ctrl):
            raise legacy.ProtocolError("No reset acknowledgement. Reload and verify the profiles.")
        self._identity()

    def _guard_selection(self, raw: int) -> None:
        self.require(raw)
        if self.check_cancelled is not None:
            self.check_cancelled()

    def read_lighting(self, raw: int) -> Lighting:
        # Both 167 and 168 can switch profiles on Apex 5 and legacy Vader.
        self._guard_selection(raw)
        config = lighting.read_config(self.ctrl, raw, before_retry=lambda: self._guard_selection(raw))
        self.require(raw)
        return Lighting(raw, bytes(config.blob))

    def _mapping(self, raw: int) -> legacy.MappingConfig:
        # Check retirement after each status read, before the first selecting
        # packet, any retry and a separate macro transfer. Once a write has
        # started _dispatch leaves readback and replay mandatory.
        self._guard_selection(raw)
        current = packets.select_and_read(self.ctrl, raw, guard=lambda: self._guard_selection(raw))
        self._guard_selection(raw)
        return current

    def _verify(self, raw: int, expected: legacy.MappingConfig, lights: bytes | None,
                when: str, *, prior_lighting: bytes | None = None) -> legacy.MappingConfig:
        # An onboard recording need not change the tag. A status check alone
        # cannot protect a Save, even a zero-packet Save after an earlier Apply.
        current = self._mapping(raw)
        if legacy.profile_contents(current) != legacy.profile_contents(expected):
            self.replay(current)
            raise ProfileWriteRefused(f"Profile {when}. Reload before continuing.")
        if lights is not None:
            observed = self.read_lighting(raw).data
            if observed != lights:
                self.replay(current)
                # A rejected lighting stage with both original domains
                # intact is retryable. Partial changes still lock both.
                if observed == prior_lighting and self.dispatched is not None:
                    self.dispatched.clear()
                raise ProfileWriteRefused(f"Lighting {when}. Reload before continuing.")
        return current

    def _begin(self, raw: int) -> None:
        self.require(raw)
        self._dispatch()
        if self.dispatched is not None:
            self.dispatched.set()

    def _stage_lighting(self, raw: int, before: bytes, data: bytes) -> int:
        return lighting.write_config(self.ctrl, lighting.LedConfig(data, raw),
                                     old=lighting.LedConfig(before, raw),
                                     before_run=lambda: self.require(raw),
                                     before_packet=self._packet_guard(raw))

    def _write(self, raw: int, before: legacy.MappingConfig, candidate: legacy.MappingConfig | None,
               lights: bytes | None, changed_lights: bytes | None, *, save: bool) -> WriteResult:
        """Stage one domain. Command 166 commits the whole active profile.

        CLI and desktop Save supply both reviewed domains. The low-level
        profile-only writer also serves callers with no lighting transfer.
        """
        if candidate is not None:
            validate_mapping(before, candidate)
        current = self._verify(raw, before, lights, "changed on the pad")
        reapplied = False
        prior_lighting = lights if changed_lights is not None else None
        if candidate is not None:
            # Always inherit the live tag and transfer padding, never a backup's.
            candidate.adopt_metadata(current)
            self._begin(raw)
            count = packets.write_config(self.ctrl, raw, candidate, old=current,
                                         before_run=lambda: self.require(raw),
                                         before_packet=self._packet_guard(raw))
            self.require(raw)
            if count:
                reapplied = self.reactivate_macros(raw, current, candidate)
            expected = candidate
        else:
            if lights is None or changed_lights is None:
                raise ProfileWriteRefused("Missing lighting. Reload before saving.")
            self._begin(raw)
            count = self._stage_lighting(raw, lights, changed_lights)
            expected, lights = current, changed_lights

        if count or (save and lights is not None):
            current = self._verify(raw, expected, lights, "readback differs after Apply",
                                   prior_lighting=prior_lighting)
        saved = False
        committed = None
        if save:
            # A lighting-only edit keeps the live mapping tag. In the Switch
            # bank 161 reports the XInput tags, so use the mapping itself.
            version = current.data_version
            if candidate is not None:
                version = self.version_after(version)
            self.require(raw)
            saved = packets.save_config(self.ctrl, version)
            self.require(raw)
            if saved:
                expected.data_version = version
                current = self._verify(raw, expected, lights, "readback differs after Save")
                if lights is not None:
                    committed = EditorBaseline(self.target.uid, raw, legacy.pack_config(current), lights)

        replay = self.replay(current)
        return WriteResult(count, saved=saved, macro_reapplied=reapplied, engaged_sides=replay,
                           data_version=current.data_version,
                           verified=legacy.pack_config(current) if saved or not save else None,
                           committed=committed)

    def save_editor(self, before: EditorBaseline, *, profile: legacy.MappingConfig | None,
                    lighting: bytes | None) -> WriteResult:
        return self._write(before.raw, before.draft(), profile, before.lighting, lighting, save=True)

    def write_profile(self, edit: ProfileEdit, old: legacy.MappingConfig,
                      new: legacy.MappingConfig) -> WriteResult:
        self._identity()
        state = self.status(guarded=True)
        if (state.active != edit.active or (edit.raw is not None and state.raw != edit.raw)
                or edit.slot not in (state.raw, state.active)):
            raise ProfileWriteRefused("Active profile changed. Reload before applying.")
        return self._write(state.raw, old, new, None, None, save=edit.save)

    def write_lighting(self, before: Lighting, data: bytes, save: bool) -> LightingResult:
        raw = before.slot
        if save:
            # A standalone lighting operation has no reviewed mapping. Establish
            # the companion under this claim and guard it through commit.
            self.require(raw)
            result = self._write(raw, self._mapping(raw), None, before.data, data, save=True)
            return LightingResult(result.packets, result.saved, Lighting(raw, data))
        observed = self.read_lighting(raw)
        if observed != before:
            raise ProfileWriteRefused("Lighting changed on the pad. Reload before applying.")
        self._begin(raw)
        count = self._stage_lighting(raw, before.data, data)
        if count:
            observed = self.read_lighting(raw)
            if observed.data != data:
                if observed == before and self.dispatched is not None:
                    self.dispatched.clear()
                raise ProfileWriteRefused("Lighting readback differs after Apply. Reload before saving.")
        return LightingResult(count, False, observed)


class Apex5(LegacyPad):
    """Selecting reads re-seat this model's adaptive triggers."""

    def replay(self, config: legacy.MappingConfig) -> tuple[str, ...]:
        def guard() -> None:
            self._guard_selection(config.cfg_id)

        replay = effects.engage_stored(self.ctrl, config, self.code, guard=guard)
        if replay:
            guard()
        return tuple(side for side, ok in replay if ok)

    def reactivate_macros(self, raw: int, old: legacy.MappingConfig, new: legacy.MappingConfig) -> bool:
        # Preserve Apex 5’s inline reactivation request. A same-slot ACK
        # alone does not prove that the engine now plays the new macro.
        if not new.macros_in_blob or new.macro_page == old.macro_page:
            return False
        acknowledged = packets.apply_config(self.ctrl, raw)
        self.require(raw)
        return acknowledged


class LegacyVader5(LegacyPad):
    """No force effects. Command 166 rebuilds the playback table on 7.1.5.4."""

    def reactivate_macros(self, raw: int, old: legacy.MappingConfig, new: legacy.MappingConfig) -> bool:
        # Same-slot 162 skips loading, even for an old inline slot.
        return False


def claimed_pad(ctrl: Any, target: ResolvedTarget, dispatched: Event | None,
                check_cancelled: Callable[[], None] | None) -> LegacyPad:
    model = {"k5": Apex5, "f5": LegacyVader5}.get(target.observation.code or "")
    if model is None:
        raise identity.WrongDevice("Unsupported legacy controller")
    return model(ctrl, target, dispatched, check_cancelled)


def validate_mapping(old: legacy.MappingConfig, new: legacy.MappingConfig) -> None:
    if new.proto_version != old.proto_version:
        raise ProfileWriteRefused("This profile uses a different format from the controller.")
    if not new.macros_in_blob and (old.macro_store is None or new.macro_store is None
                                  or len(old.macro_page) != len(new.macro_page)):
        raise ProfileWriteRefused("Missing or incompatible macro store. Reload the profile.")
    if new.macro_page != old.macro_page:
        try:
            new.validate_macros()
        except ValueError as exc:
            raise ProfileWriteRefused(str(exc)) from exc
