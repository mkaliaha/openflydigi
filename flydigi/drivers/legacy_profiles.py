# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Legacy mapping and macro-store exchanges on a caller-owned controller.

A config is one flat byte blob, transferred in fixed-size packets. Only the
NewXInput variants of the commands are implemented here, which is what the
Apex 5 speaks:

    read   163  [cfgId, pkgSize]              -> multi-packet reply
    apply  162  [cfgId]                       switch the pad to this config
    write  164  [cfgId, startIdx, nPkts, pkgSize] then 165 [pktNum, data...]
    save   166  [versionLo, versionHi]        commit to flash

From protocol 3.2 the macros are a second config beside the profile, addressed
by the same cfgId and moved by three commands of exactly the same shape:

    read   172  [cfgId, pkgSize]              -> multi-packet reply
    write  173  [cfgId, startIdx, nPkts, pkgSize] then 174 [pktNum, data...]
"""
from __future__ import annotations

import random
import struct
from typing import Any, Callable

from .. import blobs, identity, lighting
from ..domain.devices import Driver, valid_uid
from ..domain.models import LEGACY_SHARED_PACKET_BUILDS
from ..codecs.legacy import MappingConfig, MacroStore, ProtocolError
from ..codecs.legacy.framing import build_save_switch, checksummed as build
from ..codecs.legacy.layout import (
    CMD_APPLY, CMD_READ, CMD_READ_MACROS, CMD_RESET, CMD_SAVE, CMD_SAVE_SWITCH, CMD_STATUS,
    CMD_WRITE_MACROS_PACK, CMD_WRITE_MACROS_START, CMD_WRITE_PACK, CMD_WRITE_START,
    PROFILE_BYTES, SLOTS, SWITCH_BANK, logical_slot, profile_slots,
)
from ..codecs.legacy.macros import MACRO_STORE_SIZES


def read_status(ctrl, wait=1.0, slots=4, *, single_attempt=False):
    """Which profile is active, and a version id for each.

    Cheap, and unlike `select_and_read` it has no side effect -- worth preferring
    wherever it will do. The version ids are each config's `data_version`
    field. Onboard macro recording can change the store without changing
    this tag. 0xFFFF means the slot has never been written.
    """
    for body in blobs.replies(ctrl, build(CMD_STATUS, b""), wait,
                              blobs.answers(CMD_STATUS), single_attempt=single_attempt):
        if body[2] != CMD_STATUS:
            continue
        raw = body[5]
        # Slots are reported across two banks of four; the second bank reports
        # 4..7 for the same profiles.
        if raw >= SWITCH_BANK + SLOTS or len(body) < 6 + 2 * slots:
            continue
        active = logical_slot(raw)
        versions = [(body[7 + 2 * i] << 8) | body[6 + 2 * i] for i in range(slots)]
        return {"active": active, "raw_active": raw, "versions": versions}
    return None


def packet_guard(ctrl: Any, raw: int, uid: str, device_type: int | None, firmware: str | None,
                 *, refusal: type[Exception] = ProtocolError) -> Callable[[], None] | None:
    """Recheck UID and raw bank on builds verified to accept 4 and 161 mid-run.

    Numbered packets carry no destination. Even a replacement controller
    that never saw the header can accept the data into its active profile.
    """
    if (device_type, firmware) not in LEGACY_SHARED_PACKET_BUILDS:
        return None

    def check() -> None:
        if identity.read_uid(ctrl, single_attempt=True) != uid:
            raise refusal("Controller unavailable or changed during transfer. Reload before continuing.")
        status = read_status(ctrl, single_attempt=True)
        if status is None or status["raw_active"] != raw:
            raise refusal("Active profile unavailable or changed during transfer. Reload before continuing.")

    return check


def select_and_read(ctrl, cfg_id, wait=1.5, retries=3, macros=True, *, guard=None):
    """Read one stored config off the pad.

    The reply is a run of packets carrying (total, index, cfgId, 20 bytes). The
    pad sends them back to back, so collect until the last index arrives rather
    than issuing one request per packet.

    **This switches the pad to the config being read** -- the firmware pages it
    in as the live one, audibly re-seating the trigger motors. Confirmed on
    hardware: after reading config 2, `read_status` reports 2 as active. A
    caller that does not intend to change what the user is playing with must
    read the status first and re-apply the original afterwards; see
    `flydigi.application.legacy_profiles.browse_restoring`.

    **A v3.2 profile is two reads**, because from that version the macros are
    not in the blob -- so this follows with command 172 and attaches the store,
    which is what Space Station's own read does (`ControllerRepository:401`,
    a `ReadMacroConfigById` per slot after the mapping config). `macros=False`
    skips it for a caller that only wants the blob and is counting exchanges;
    such a config reports no macros rather than raising, and refuses to write
    any. Costs nothing on an Apex 5, which never takes this branch.
    """
    with ctrl.claim():
        blob = blobs.read_blob(ctrl, CMD_READ, cfg_id, f"config {cfg_id}",
                               wait=wait, retries=retries, valid_slots=profile_slots(cfg_id),
                               before_retry=guard)
        config = MappingConfig(blob, cfg_id)
        if macros and not config.macros_in_blob:
            if len(blob) != PROFILE_BYTES:
                raise ProtocolError(f"unexpected v3.2 profile size: {len(blob)} bytes")
            config.macro_store = select_and_read_macros(ctrl, cfg_id, wait=wait,
                                                        retries=retries, guard=guard)
        return config


def apply_config(ctrl, cfg_id, wait=0.5):
    """Switch the pad to a stored config."""
    for body in blobs.replies(ctrl, build(CMD_APPLY, bytes([cfg_id])), wait,
                              blobs.answers(CMD_APPLY)):
        if body[2] == CMD_APPLY:
            return True
    return False


def next_data_version(current=None):
    """A fresh change tag for a slot, different from the one it carries now.

    The tag is how anything holding a cached copy of a profile decides whether
    that copy is still good: `read_status` reports one per slot without reading
    a config at all. Space Station rerolls a random one on *every* save for
    exactly that reason -- `SaveConfig` loops on `Random.Next(65535)` until it
    differs from the current value -- and then trusts the tag thereafter.

    Which is why leaving it alone, as this module used to do, was wrong rather
    than merely conservative. A rename written with the old tag lands on the
    pad and every other application goes on showing the name it had cached,
    because the one flag that says "this changed" says it did not. Measured
    here: renaming a slot through the CLI left all four tags at their previous
    values.

    0xFFFF is skipped -- that is what an untouched slot reads, so handing it
    back would claim a written slot had never been written.
    """
    while True:
        value = random.randrange(0, 0xFFFF)
        if value != current:
            return value


def save_config(ctrl, version=0, wait=2.0):
    """Commit the working config to flash. Slow -- the pad takes seconds.

    `version` is the id `read_status` reports for the slot, and the same value
    the blob carries at OFF_DATA_VERSION. Flydigi's SDK gives this command a
    10 second timeout where every other command gets 500 ms, which is what a
    flash write looks like.

    Pass `next_data_version(config.data_version)`, not the config's own tag:
    the point of the field is to change when the profile does. Passing 0 -- the
    default -- claims the tag is zero, which is a lie of a different shape and
    is kept only because nothing has confirmed what the pad does with it.
    """
    payload = struct.pack("<H", version & 0xFFFF)
    for body in blobs.replies(ctrl, build(CMD_SAVE, payload), wait,
                              blobs.answers(CMD_SAVE)):
        if body[2] == CMD_SAVE:
            return True
    return False


def _require_uid(ctrl, expected_uid):
    if not valid_uid(expected_uid, Driver.LEGACY) or identity.read_uid(ctrl) != expected_uid:
        raise ProtocolError("Controller changed during factory reset.")


def reset_config(ctrl, cfg_id, wait=0.5, *, factory, expected_uid, check_cancelled=None,
                 require_active=False):
    """Restore **one** profile to factory. Returns (config, saved_to_flash).

    Not command 175, which ignores the slot it is given and resets all four --
    see `reset_all_configs`. Space Station restores a single slot by writing a
    factory profile into it and committing, from a `default_mapping_<DeviceType>`
    file they ship; this does the same from `flydigi/factory_config.py`.

    The slot has to be the running one, because command 166 commits whichever
    profile the pad is playing -- so this reads it first, and reading is what
    makes it live. The pad is left on the restored profile.

    Vader 5 restores the edition's RGB preset after the mapping and before the
    v3.2 macro store. Space Station supplies no RGB preset for its third slot.
    Apex 5 retains its separate lighting config across a single-profile reset.

    Refused on any model whose factory profile this project has not got. That is
    a data gate rather than a hardware one, and it is the dangerous kind to skip:
    an Apex 5's key table written to a Vader would map C and Z to nothing and
    call it factory. `tools/gen-factory-config` is how a model gets added.
    """
    # Asked of the pad rather than read off the handle: `device_code` is an
    # attribute one CLI happens to set, so a gate on it would pass by accident
    # there and refuse by accident everywhere else. One command-1 exchange, and
    # the refusal names the model -- and names which model's bytes to write,
    # which is the other half of why it is asked rather than assumed.
    with ctrl.claim():
        found = identity.require_capability(ctrl, "factory_profile")
        _require_uid(ctrl, expected_uid)
        restored = MappingConfig(factory.for_slot(cfg_id, found["code"]), cfg_id)
        rgb = factory.lighting_for_slot(found["device_type"], cfg_id)

        def guard():
            _require_uid(ctrl, expected_uid)
            status = read_status(ctrl, single_attempt=True)
            if (status is None or status["active"] != logical_slot(cfg_id)
                    or (require_active and status["raw_active"] != cfg_id)):
                raise ProtocolError("Active profile changed during factory reset.")
            return status["raw_active"]

        if require_active:
            guard()
        if check_cancelled is not None:
            check_cancelled()
        current = select_and_read(ctrl, cfg_id, wait=max(wait, 1.5), guard=guard)
        if not restored.macros_in_blob and current.macro_store is None:
            # A v3.1 slot can still have onboard recordings in command 172.
            # Restoring the v3.2 factory profile would activate them. Read
            # the store before any writes so we can clear it in its own format.
            current.macro_store = select_and_read_macros(ctrl, cfg_id, wait=max(wait, 1.5), guard=guard)
        if current.macro_store is not None:
            restored.macro_store = current.macro_store.empty_copy()
        raw = guard()

        def require_selected():
            if guard() != raw:
                raise ProtocolError("Active bank changed during factory reset.")

        write_config(ctrl, raw, restored, old=current, wait=wait, rgb=rgb, before_run=require_selected,
                     before_packet=packet_guard(ctrl, raw, expected_uid, found["device_type"], found["firmware"]))
        version = next_data_version(current.data_version)
        require_selected()
        saved = save_config(ctrl, version)
        if saved:
            restored.data_version = version
    return restored, saved


def reset_all_configs(ctrl, wait=10.0):
    """Restore **every** profile to factory. Slow -- a flash write, and no undo.

    Command 175. Flydigi call the factory `ResetMappingConfigByCfgId` and give
    it a slot argument, and the argument does nothing: **measured on the pad**,
    the four slots were named A1/B2/C3/D4 and saved, 175 was sent with
    `cfgId = 2`, and all four came back as the factory `配置1..4` with their
    tags at 0xFFFF. The honest name is the capability flag Flydigi gate it on,
    `ResetAllMappingUsable`.

    So Space Station's per-profile "restore default" -- which sends `cfgId` as
    the slot index plus one -- resets the whole pad as well. Anything offering
    this has to say so, and has to say that the **names** go too: the title is a
    field of the blob at OFF_TITLE, so factory settings come back with factory
    names, which on this pad are Chinese.

    The slot byte is sent as 0, matching the one path in their app that is
    honest about the scope -- their settings-page reset passes no id at all, and
    their service turns that into 0.
    """
    for body in blobs.replies(ctrl, build(CMD_RESET, bytes([0])), wait,
                              blobs.answers(CMD_RESET)):
        if body[2] == CMD_RESET:
            return True
    return False


def save_switch_config(ctrl, cfg_id, version, wait=10.0):
    """Commit the running config into a Switch-bank slot. Slow -- a flash write.

    Command 171, `SaveCurrentSwitchMappingConfigCommandFactory`. It is command
    166 with a target: 166 commits whichever profile the pad is running into the
    slot it came from, while 171 commits it into the slot you name. Flydigi only
    ever aim it at the Switch bank -- `ApplySwitchConfigAsync` refuses anything
    outside 4..7 -- and `cfg_id` here is checked the same way, because what the
    firmware does with 171 aimed at an XInput slot is unmeasured and the failure
    mode would be a profile silently overwritten.

    `version` is the slot's change tag, as for `save_config`; roll a fresh one
    with `next_data_version`.
    """
    if not SWITCH_BANK <= cfg_id < SWITCH_BANK + SLOTS:
        raise ValueError(
            f"cfg_id {cfg_id} is not a Switch slot; use switch_cfg_id() to get "
            f"one of {SWITCH_BANK}..{SWITCH_BANK + SLOTS - 1}")
    for body in blobs.replies(ctrl, build_save_switch(cfg_id, version), wait,
                              blobs.answers(CMD_SAVE_SWITCH)):
        if body[2] == CMD_SAVE_SWITCH:
            return True
    return False


def write_config(ctrl, cfg_id, config, old=None, wait=0.5, *, rgb=None, before_run=None,
                 before_packet=None):
    """Write a config to the pad, sending only the packets that changed.

    Flydigi diffs against the previously read config and transfers contiguous
    runs of changed packets. That is worth copying: a full config is 42 packets,
    and remapping one button touches one of them.

    Returns the number of packets sent. Call `save_config` afterwards to make
    it survive a power cycle.
    """
    sent = blobs.write_blob(ctrl, CMD_WRITE_START, CMD_WRITE_PACK, cfg_id,
                            config.blob, old.blob if old is not None else None,
                            wait=wait, before_run=before_run, before_packet=before_packet)
    # Space Station's single-slot reset writes mapping, full RGB, then macros.
    if rgb is not None:
        sent += lighting.write_config(ctrl, lighting.LedConfig(rgb, cfg_id), wait=wait,
                                      before_run=before_run, before_packet=before_packet)
    if config.macro_store is not None:
        sent += write_macro_store(
            ctrl, cfg_id, config.macro_store,
            old=old.macro_store if old is not None else None, wait=wait,
            before_run=before_run, before_packet=before_packet)
    return sent


def select_and_read_macros(ctrl, cfg_id, wait=1.5, retries=3, *, guard=None):
    """Read one profile's macro store. Command 172.

    Like command 163 this can switch the active profile.
    """
    # 172 is itself a selecting read even when following 163.
    if guard is not None:
        guard()
    blob = blobs.read_blob(ctrl, CMD_READ_MACROS, cfg_id,
                           f"macro store {cfg_id}", wait=wait, retries=retries,
                           valid_slots=profile_slots(cfg_id), before_retry=guard)
    if len(blob) not in MACRO_STORE_SIZES:
        raise ProtocolError(f"unexpected macro store size: {len(blob)} bytes")
    return MacroStore(blob, cfg_id)


def write_macro_store(ctrl, cfg_id, store, old=None, wait=0.5, *, before_run=None, before_packet=None):
    """Stage changed packets with 173/174. Save (166) rebuilds playback on 7.1.5.4."""
    return blobs.write_blob(ctrl, CMD_WRITE_MACROS_START, CMD_WRITE_MACROS_PACK,
                            cfg_id, store.blob,
                            old.blob if old is not None else None, wait=wait,
                            check_index=store.firmware_layout, before_run=before_run,
                            before_packet=before_packet)
