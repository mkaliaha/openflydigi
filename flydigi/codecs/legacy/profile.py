# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""One byte-preserving legacy profile and its attached macro store.

**Blob layout** (protocol version 3.x). Offsets are into the assembled blob,
not into any packet:

    0..2     protocol version, little endian
    2        package count: 79 for v3.0, 84 for v3.1+
    3..13    legacy LED config
    13..109  key table -- 32 entries of 3 bytes, indexed by key id
    109..123 joystick curves
    123..137 trigger travel curves
    137..145 motion
    145..154 grip vibration
    154..183 trigger motors
    183..185 wheel
    185..225 force trigger (2 x 20)
    225..227 data version, little endian
    230..768 macros
    770..790 title, UTF-16LE
    790..840 v3.1+: joystick extra, macro cycle, motion curve

Everything this module does not interpret is carried through byte-for-byte, so
writing a config back cannot disturb settings it does not understand.
"""
import struct

from . import curves, motion, motors
from .layout import (
    KEY_ENTRY, KEY_SLOTS, OFF_DATA_VERSION, OFF_KEY_TABLE, OFF_PACKAGE_COUNT, OFF_TITLE,
    PROFILE_BYTES, TITLE_BYTES, proto_version,
)
from .framing import PKG_SIZE, ProtocolError
from .keys import (
    APEX5_KEYS, KEY_IDS, KEY_NAMES, TARGET_IDENTITY, TARGET_KEYBOARD, TARGET_MACRO, TURBO_OFF,
)
from .macros import (
    MACRO_ONCE, MACRO_STORE_DATA_BYTES, MACRO_STORE_SIZES, MacroPage, MacroStore,
    macro_key_name,
)


def pack_config(config):
    """A profile and its macro store as one byte string. See `unpack_config`.

    **Why this exists.** A profile used to be one blob, and everything that
    carries one around -- the desktop app's worker signals, its per-slot cache,
    its dirty compare, and the backup files a user keeps -- carries `bytes` and
    nothing else. From v3.2 a profile is *two* transfers, and threading a second
    argument through all of that would leave every one of those places able to
    forget it. One value cannot be half-carried.

    The v3.2 profile always occupies the first 840 bytes. Its byte 2
    can be 77, and the trailing transfer can be either 81 or 83 packets.
    """
    if config.macro_store is None:
        return bytes(config.blob)
    return bytes(config.blob) + bytes(config.macro_store.blob)


def profile_contents(config):
    """All stored bytes, excluding the four extra transfer bytes on 7.1.5.4."""
    return pack_config(config)[:PROFILE_BYTES + MACRO_STORE_DATA_BYTES]


def unpack_config(data, cfg_id=None):
    """Split desktop transfers and backups at the end of the profile."""
    if len(data) <= PROFILE_BYTES:
        return MappingConfig(data, cfg_id)
    if len(data) - PROFILE_BYTES not in MACRO_STORE_SIZES:
        raise ProtocolError(f"unexpected packed profile size: {len(data)} bytes")
    return MappingConfig(data[:PROFILE_BYTES], cfg_id,
                         MacroStore(data[PROFILE_BYTES:], cfg_id))


class MappingConfig:
    """One stored profile. Wraps the raw blob and edits it in place."""

    def __init__(self, blob, cfg_id=None, macro_store=None):
        self.blob = bytearray(blob)
        self.cfg_id = cfg_id
        # From v3.2 the macros are not
        # in this blob at all -- they are a second transfer against the same
        # cfg_id. Carrying it here is what keeps `macros()` and `set_macros()`
        # meaning the same thing on both protocol versions, so the CLI, the GUI
        # and the tests do not each grow a branch on the version. None on a
        # v3.1 profile, where the page at 230 is the whole story.
        self.macro_store = macro_store

    def copy(self):
        return MappingConfig(
            self.blob, self.cfg_id,
            None if self.macro_store is None else self.macro_store.copy())

    def packets(self, size=PKG_SIZE):
        return [bytes(self.blob[i : i + size]) for i in range(0, len(self.blob), size)]

    @property
    def proto_version(self):
        return proto_version(self.blob)

    @property
    def package_count(self):
        return self.blob[OFF_PACKAGE_COUNT]

    @property
    def data_version(self):
        return struct.unpack_from("<H", self.blob, OFF_DATA_VERSION)[0]

    @data_version.setter
    def data_version(self, value):
        # Kept in step with what command 166 was told, so a caller's own copy
        # agrees with what `read_status` will report for the slot afterwards.
        struct.pack_into("<H", self.blob, OFF_DATA_VERSION, int(value) & 0xFFFF)

    def adopt_metadata(self, target: "MappingConfig") -> None:
        """Keep slot-owned fields in a draft with the same transfer layout.

        Command 172 returns four bytes beyond the firmware storage buffer on
        the 83-packet layout. They may change even on an unmodified slot.
        """
        self.data_version = target.data_version
        if self.macro_store is not None and target.macro_store is not None:
            self.macro_store.version = target.macro_store.version
            if self.macro_store.firmware_layout and target.macro_store.firmware_layout:
                end = MACRO_STORE_DATA_BYTES
                self.macro_store.blob[end:] = target.macro_store.blob[end:]

    def normalise_for_switch(self):
        """Strip what a Switch cannot run, and say what was stripped.

        Copied from what Flydigi's own `SaveSwitchConfig` does to a config
        before it writes one: every key bound to a keyboard key goes back to
        sending itself, and both sticks are forced to act as sticks. Neither
        binding means anything to a Switch -- the keyboard half is host-side
        injection this project does not do at all, and a stick set to something
        that is not a stick carries `CENTER_NOT_A_STICK` where its dead zone
        belongs.

        **`TARGET_KEYBOARD` carries no key code, but it is not inert on the
        pad.** This used to say "a bare sentinel", which was half right and
        misleading about the half that matters. Measured with
        `tools/keyboard-target-probe`: with A's target byte set to 254 the pad
        stops reporting `BTN_SOUTH` at all, and with the same byte set to 200 --
        just as undefined -- it goes on reporting normally. So this is not a
        firmware discarding targets it cannot resolve; it recognises the keyboard
        sentinel in particular and suppresses its own gamepad output for that one
        value. What it does not do is type -- there is no code to type, in the
        blob or anywhere else,
        and `MappingConfigParser` zeroes both companion bytes on the very branch
        that writes 254. That is the whole feature on Windows: the pad stops
        sending the button and Flydigi's own kernel filter driver puts a
        keystroke in its place. On Linux nothing does, so a key left on 254 is a
        key that does nothing, which is exactly why this strips them.

        So this matters for profiles that came from Space Station rather than
        for ones made here, which is exactly why it is not optional: the slot
        being copied is whatever the pad is running.

        Returns the list of things changed, so a caller can tell the user what
        their Switch profile will not have. Edits in place.
        """
        stripped = []
        for name in KEY_NAMES.values():
            try:
                offset, key_id = self._entry(name)
            except KeyError:
                continue
            if self.blob[offset] == TARGET_KEYBOARD:
                self.set_mapping(name, None)
                stripped.append(f"{name} was bound to a keyboard key")
        for side in ("left", "right"):
            if not self.stick(side)["is_stick"]:
                self.set_stick(side, center=0)
                stripped.append(f"the {side} stick was not acting as a stick")
        return stripped

    @property
    def title(self):
        raw = bytes(self.blob[OFF_TITLE : OFF_TITLE + TITLE_BYTES])
        return raw.decode("utf-16-le", "replace").rstrip("￿\x00")

    @title.setter
    def title(self, value):
        raw = value.encode("utf-16-le")[:TITLE_BYTES]
        # A final high surrogate means the cut split a two-unit character.
        if raw and 0xd8 <= raw[-1] <= 0xdb:
            raw = raw[:-2]
        self.blob[OFF_TITLE : OFF_TITLE + TITLE_BYTES] = raw.ljust(TITLE_BYTES, b"\x00")

    def _entry(self, key):
        key_id = KEY_IDS[key] if isinstance(key, str) else key
        if not 0 <= key_id < KEY_SLOTS:
            raise KeyError(f"no key slot {key!r}")
        return OFF_KEY_TABLE + key_id * KEY_ENTRY, key_id

    def mapping(self, key):
        """What this physical key currently does.

        Returns (target, turbo_mode, effective_frequency). A default binding
        reports the physical key's name, including with onboard Turbo.
        Macro and keyboard bindings report "macro" and "keyboard".
        """
        offset, key_id = self._entry(key)
        target, mode, frequency = self.blob[offset : offset + KEY_ENTRY]
        # The onboard recorder can leave the table at identity. Playback
        # finds the trigger by key ID in the store before consulting the table.
        if target == TARGET_MACRO or (target == TARGET_IDENTITY
                                      and self.macro_store is not None
                                      and self.macro_store.has_trigger(key_id)):
            return "macro", TURBO_OFF, 0
        if frequency > 0:
            # Turbo + button on the pad can leave the default target (0xff)
            # in place. It repeats the physical button, just like its own id.
            if target == TARGET_IDENTITY:
                target = key_id
            # The next press disables Turbo but retains the last rate.
            if mode == TURBO_OFF:
                frequency = 0
            return KEY_NAMES.get(target, target), mode, frequency
        if target == TARGET_KEYBOARD:
            return "keyboard", TURBO_OFF, 0
        # Anything above the key range means "unchanged", stored as 255 -- and
        # that is the firmware's rule and not merely this reader's, which
        # nothing had checked. Measured with `tools/keyboard-target-probe`:
        # A with a target byte of 200, undefined in every table, goes on
        # arriving as `BTN_SOUTH`. So an unrecognised target is identity on the
        # pad exactly as it is decoded here.
        if target > TARGET_MACRO:
            target = key_id
        return KEY_NAMES.get(target, target), TURBO_OFF, 0

    def set_mapping(self, key, target, turbo_mode=TURBO_OFF, frequency=0):
        """Remap a physical key. `target` may be a key name, id, or None.

        None (or the key's own name) restores the default, which the pad stores
        as 255 rather than as the key's own id.
        """
        offset, key_id = self._entry(key)
        # Pointing a key at something other than its macro orphans the body,
        # and the firmware goes on playing it: the macro page and the key table
        # are read independently, so the key sends its new binding *and* runs
        # the old macro underneath it. Measured -- M1 remapped to A with a body
        # of three X taps gives `press a`, `x x x`, `release a`. Flydigi's own
        # repository drops the macro at exactly this moment, and this is the
        # only place that can see the change happen.
        #
        # **Wherever the body is kept.** Their cleanup is a bean edit and so
        # runs on both versions -- it is `WriteMacroConfigPartial` that is gated
        # on 770, not the removal. The test here is therefore "are the macros
        # reachable", not "are they in the blob": a v3.2 profile read without
        # its store cannot tidy up after itself and must not pretend to.
        if target not in ("macro", TARGET_MACRO) and (
                (self.macros_in_blob and self.blob[offset] == TARGET_MACRO)
                or (self.macro_store is not None and self.macro_store.has_trigger(key_id))):
            name = KEY_NAMES.get(key_id)
            self.set_macros([m for m in self.macros() if m["key"] != name])
        if target is None:
            target_id = TARGET_IDENTITY
        elif isinstance(target, str):
            if target == "macro":
                target_id = TARGET_MACRO
            elif target == "keyboard":
                target_id = TARGET_KEYBOARD
            else:
                target_id = KEY_IDS[target]
        else:
            target_id = target
        if target_id == key_id:
            target_id = TARGET_IDENTITY
        if frequency > 0:
            # Keep writing explicit Turbo targets like Space Station.
            if target_id in (TARGET_IDENTITY, TARGET_KEYBOARD):
                target_id = key_id
            self.blob[offset : offset + KEY_ENTRY] = bytes(
                [target_id, turbo_mode, min(255, frequency)])
        else:
            self.blob[offset : offset + KEY_ENTRY] = bytes([target_id, 0, 0])

    def mappings(self, keys=None):
        """Every populated key, as {name: (target, mode, frequency)}."""
        return {key: self.mapping(key) for key in (keys or APEX5_KEYS)}

    def remapped(self, keys=None):
        """Only the keys that differ from the default -- what a UI should mark.

        **Pass the pad's own keys.** A blob has no idea which model it came off,
        and the default here is the Apex 5's list, so a caller that leaves it
        out on any other pad silently reports nothing about the buttons that
        model has and this one does not -- a Vader's C and Z. Use
        `keys_for(code)`, where `code` is what `identity.require` already
        returned to whoever opened the pad.
        """
        out = {}
        for key in keys or APEX5_KEYS:
            target, mode, frequency = self.mapping(key)
            if target != key or frequency:
                out[key] = (target, mode, frequency)
        return out

    @property
    def _page(self) -> MacroPage:
        return MacroPage(self.blob, self.macro_store)

    @property
    def macro_limits(self):
        return self._page.macro_limits

    @property
    def macro_page(self):
        return self._page.macro_page

    @property
    def macros_in_blob(self):
        return self._page.macros_in_blob

    def validate_macros(self):
        return self._page.validate_macros()

    @property
    def macro_warning(self):
        return self._page.macro_warning

    def macros(self):
        return self._page.macros()

    def macro(self, key):
        return self._page.macro(key)

    def set_macros(self, macros):
        return self._page.set_macros(macros)

    def set_macro(self, key, steps, macro_type=MACRO_ONCE, interval=None,
                  name=None):
        """Bind a macro to one key, replacing any macro already on it.

        Set the explicit macro target as well as the body. The target
        suppresses the button's ordinary output on Vader 5 Pro.

        `name` is a v3.2 field and is dropped on a v3.1 profile, whose page has
        no room for one. Silently, because a name is a label on a macro and not
        the macro: refusing the write would cost the user the macro to keep the
        label.
        """
        wanted = macro_key_name(key)
        limits = self.macro_limits
        if not self.macros_in_blob and self.macro_store is not None:
            self.macro_store.set_macro(wanted, steps, macro_type, interval, name, limits)
            self.set_mapping(wanted, "macro")
            return
        macros = [m for m in self.macros() if m["key"] != wanted]
        if len(macros) >= limits.slots:
            raise ValueError(
                f"all {limits.slots} macro slots are taken; clear one first")
        macros.append({"key": wanted, "type": macro_type, "interval": interval,
                       "name": name, "steps": list(steps)})
        self.set_macros(macros)
        self.set_mapping(wanted, "macro")

    def clear_macro(self, key):
        """Drop the macro on a key and give the key back to itself."""
        name = macro_key_name(key)
        macros = [m for m in self.macros() if m["key"] != name]
        self.set_macros(macros)
        # The body is already gone, so `set_mapping` finds nothing to clean up
        # and this is a plain key-table write.
        if self.mapping(name)[0] == "macro":
            self.set_mapping(name, None)

    def motion(self):
        return motion.motion(self.blob)

    def set_motion(self, target=None, enable_type=None, keys=None,
                   sensitivity=None, dead_zone=None, use_mode=None):
        return motion.set_motion(self.blob, target, enable_type, keys, sensitivity, dead_zone, use_mode)

    def motion_curve(self):
        return motion.motion_curve(self.blob)

    def set_motion_curve(self, zero=None, point1=None, point2=None, end=None):
        return motion.set_motion_curve(self.blob, zero, point1, point2, end)

    def vibration(self, side):
        return motors.vibration(self.blob, side)

    def set_vibration(self, side, enabled=None, minimum=None, maximum=None,
                      scale=None):
        return motors.set_vibration(self.blob, side, enabled, minimum, maximum, scale)

    @property
    def vibration_enabled(self):
        return motors.vibration_enabled(self.blob)

    @vibration_enabled.setter
    def vibration_enabled(self, value):
        return motors.set_vibration_enabled(self.blob, value)

    def trigger_effect(self, side):
        return motors.trigger_effect(self.blob, side)

    def trigger_bind(self, side):
        return motors.trigger_bind(self.blob, side)

    def set_trigger_effect(self, side, mode, params=None, bind=None):
        return motors.set_trigger_effect(self.blob, side, mode, params, bind)

    def trigger_curve(self, side):
        return curves.trigger_curve(self.blob, side)

    def set_trigger_curve(self, side, zero=None, end=None, mirror_points=True):
        return curves.set_trigger_curve(self.blob, side, zero, end, mirror_points)

    def joystick_curve(self, side):
        return curves.joystick_curve(self.blob, side)

    def joystick_shape(self, side):
        return curves.joystick_shape(self.blob, side)

    def set_joystick_curve(self, side, curve_type=None, center=None,
                           point1=None, point2=None):
        return curves.set_joystick_curve(self.blob, side, curve_type, center, point1, point2)

    def set_joystick_shape(self, side, bank=None, circular=None, edge=None):
        return curves.set_joystick_shape(self.blob, side, bank, circular, edge)

    def stick(self, side):
        return curves.stick(self.blob, side)

    def set_stick(self, side, curve_type=None, center=None, edge=None,
                  point1=None, point2=None, circular=None):
        return curves.set_stick(self.blob, side, curve_type, center, edge, point1, point2, circular)

    def trigger_motor(self, side):
        return motors.trigger_motor(self.blob, side)

    def set_trigger_motor(self, side, enabled=None, minimum=None, maximum=None,
                          scale=None, block=None):
        return motors.set_trigger_motor(self.blob, side, enabled, minimum, maximum, scale, block)

    def __repr__(self):
        version = f"{self.proto_version >> 8}.{self.proto_version & 0xF}"
        return (f"<MappingConfig cfg={self.cfg_id} v{version} "
                f"{len(self.blob)}B title={self.title!r}>")
