# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Existing legacy handles and guarded RAM operations for the CLI and Qt."""
from __future__ import annotations

from contextlib import contextmanager
from threading import Event
from typing import Any, Callable, Iterator

from .. import identity, lighting, profile_write
from ..codecs import legacy
from ..codecs.legacy.macros import MACRO_STORE_DATA_BYTES
from . import legacy_profiles as packets
from ..application.legacy_profiles import (
    Claim, Factory, Lighting, LightingResult, ProfileEdit, ProfileWriteRefused, Status, WriteResult,
)
from ..domain.devices import Driver, Operation, ResolvedTarget
from .access import verify_handle


class LegacyProfiles:
    """A caller-owned handle bound to the identity selected before queuing."""

    def __init__(self, ctrl: Any, uid: str, *, dispatched: Event | None = None,
                 check_cancelled: Callable[[], None] | None = None) -> None:
        self.check_cancelled = check_cancelled
        self.ctrl = ctrl
        self.uid = uid
        self.dispatched = dispatched

    @contextmanager
    def claim(self, operation: Operation) -> Iterator[Claim]:
        with self.ctrl.claim():
            target = verify_handle(self.ctrl, expected_uid=self.uid, driver=Driver.LEGACY,
                                   operation=operation)
            if self.check_cancelled is not None:
                self.check_cancelled()
            yield _Session(self.ctrl, target, self.dispatched, self.check_cancelled)


class _Session:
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

    def status(self) -> Status:
        state = packets.read_status(self.ctrl)
        if state is None:
            raise ProfileWriteRefused("Active profile unavailable.")
        return Status(state["raw_active"], tuple(state["versions"]))

    def require(self, raw: int) -> None:
        self._identity()
        if self.status().raw != raw:
            raise ProfileWriteRefused("Active profile changed. Reload before continuing.")

    def select(self, slot: int) -> legacy.MappingConfig:
        self._identity()
        if self.check_cancelled is not None:
            self.check_cancelled()
        config = packets.select_and_read(self.ctrl, slot)
        self._record_selection(slot, config)
        return config

    def _record_selection(self, slot: int, config: legacy.MappingConfig) -> None:
        # A logical request may return an alias. Bind every later effect to
        # the exact bank observed after this selecting read.
        config.cfg_id = self._selected(slot)
        if config.macro_store is not None:
            config.macro_store.cfg_id = config.cfg_id

    def replay(self, config: legacy.MappingConfig) -> tuple[str, ...]:
        return profile_write.replay_stored(self.ctrl, config, self.code, config.cfg_id, self.target.uid)

    def stage(self, slot: int, old: legacy.MappingConfig, new: legacy.MappingConfig) -> int:
        self.require(slot)
        if old.macro_store is not None and old.macro_store.firmware_layout:
            # The final four bytes are outside the firmware's storage buffer.
            # Late readback, not the reviewed transfer, supplies this padding.
            new = new.copy()
            new.macro_store.blob[MACRO_STORE_DATA_BYTES:] = old.macro_store.blob[MACRO_STORE_DATA_BYTES:]
        self._dispatch()
        return packets.write_config(self.ctrl, slot, new, old=old)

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
        observed = self.status()
        if slot not in (observed.raw, observed.active):
            raise ProfileWriteRefused("Active profile changed. Reload before continuing.")
        return observed.raw

    def write_profile(self, edit: ProfileEdit, old: legacy.MappingConfig,
                      new: legacy.MappingConfig) -> WriteResult:
        return profile_write.write_profile(
            self.ctrl, edit.slot, new, old, code=self.code, save=edit.save,
            expected_active=edit.active, expected_raw=edit.raw, expected_uid=self.target.uid,
            dispatched=self.dispatched, check_cancelled=self._dispatch)

    def reset_slot(self, slot: int, factory: Factory) -> tuple[legacy.MappingConfig, bool]:
        config, saved = packets.reset_config(self.ctrl, slot, factory=factory,
                                            expected_uid=self.target.uid, check_cancelled=self._dispatch)
        self._record_selection(slot, config)
        return config, saved

    def reset_all(self) -> None:
        self._dispatch()
        if not packets.reset_all_configs(self.ctrl):
            raise legacy.ProtocolError("No reset acknowledgement. Reload and verify the profiles.")
        self._identity()

    def read_lighting(self, active: int) -> Lighting:
        raw = -1
        if self.code == "f5":
            # Vader LEDs use the same raw bank as the profile. Reading with
            # the wrong ID would select it and discard unsaved working bytes.
            observed = self.status()
            if observed.active != active:
                raise ProfileWriteRefused("Active profile changed. Reload lighting.")
            raw = observed.raw
        return self._lights(raw)

    def _lights(self, raw: int) -> Lighting:
        if raw >= 0:
            self.require(raw)
        config = lighting.read_config(self.ctrl, max(raw, 0))
        self._identity()
        if raw >= 0:
            self.require(raw)
        return Lighting(raw, bytes(config.blob))

    def _save_lighting(self, raw: int) -> bool:
        # Command 166 also commits the active mapping. Keep its change tag.
        # Command 161 only reports tags for the XInput bank.
        self.require(raw)
        current = self.status()
        if current.raw != raw:
            raise ProfileWriteRefused("Active profile changed. Reload lighting.")
        version = current.versions[current.active]
        if self.code == "f5" and raw >= legacy.SWITCH_BANK:
            version = packets.select_and_read(self.ctrl, raw, macros=False).data_version
            self.require(raw)
        saved = packets.save_config(self.ctrl, version)
        self.require(raw)
        return saved

    def write_lighting(self, before: Lighting, data: bytes, save: bool) -> LightingResult:
        raw = before.slot
        if (self.code == "f5") != (raw >= 0):
            raise ProfileWriteRefused("Lighting scope changed. Reload lighting.")
        active = self.status().raw if save and raw == -1 else raw
        observed = self._lights(raw)
        if observed != before:
            raise ProfileWriteRefused("Lighting changed on the pad. Reload before applying.")
        if active >= 0:
            self.require(active)
        transfer = max(raw, 0)
        self._dispatch()
        if self.dispatched is not None:
            self.dispatched.set()
        sent = lighting.write_config(self.ctrl, lighting.LedConfig(data, transfer),
                                     old=lighting.LedConfig(before.data, transfer))
        if sent:
            observed = self._lights(raw)
            if observed.data != data:
                # A verified, unchanged baseline is safe to retry. Unknown or
                # partially changed bytes could be persisted by a profile save.
                if observed == before and self.dispatched is not None:
                    self.dispatched.clear()
                raise ProfileWriteRefused("Lighting readback differs from the edit. Reload before saving.")
        saved = save and self._save_lighting(active)
        if saved:
            observed = self._lights(raw)
            if observed.data != data:
                raise ProfileWriteRefused("Lighting readback differs after Save. Reload and check the pad.")
        return LightingResult(sent, saved, observed)
