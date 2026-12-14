# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Legacy macro pages and fixed-size stores, including transfer padding."""
from __future__ import annotations

from dataclasses import dataclass
import struct

from .layout import OFF_MACROS, OFF_MACRO_CYCLE, PROTO_V32, proto_version
from .framing import PKG_SIZE, ProtocolError
from .keys import KEY_IDS, KEY_NAMES, XINPUT_TARGETS
from ...domain.controls import MACRO_PRESS, MacroLimits


# -- macros -------------------------------------------------------------------
#
# A macro is a sequence of button events the *pad* plays: the key table entry
# for its trigger key holds TARGET_MACRO, and the firmware runs the steps with
# nothing on the host involved. `m_fdg_macro_unit_struct_t` (btn, count, type,
# step[64]) and `m_fdg_macro_state_struct_t` (active, a unit pointer, cur_step,
# cur_time, keystate) are the firmware's own structs, carried into the SDK --
# the second is a running state machine no host would keep.
#
# The page at 230 is `m_fdg_macro_page_struct_t`: a count byte, one offset per
# slot, then the bodies.
#
#     [0]           how many macros, 1..5; anything else means none
#     [1..6]        each macro's offset into the bodies, in 4-byte words
#     [6..538]      the bodies, each one
#                       [0] trigger key id   [1..3] step count, little endian
#                       [3] type             then 4 bytes per step:
#                       cumulative time (16-bit, in 10 ms ticks), key id, event
#
# Times are stored cumulative and read back as gaps, which is what Flydigi's
# own bean holds, so a step's `delay` here is the pause before it.
#
# **Where this lives depends on the protocol version.** From v3.2 the macros
# move out of the blob into their own store behind commands 172/173/174, with
# ten macros at 1 ms resolution. An Apex 5 reports v3.1 and keeps them here --
# confirmed by the hardware dump, which holds five cycle bytes at 820. That
# store is `MacroStore` further down; the constants here describe the v3.1 page
# and only the v3.1 page, which is why they are not the limits a caller asks
# for. `macro_limits` is.
MACRO_REGION = 538
MACRO_SLOTS = 5
MACRO_WORD = 4
MACRO_HEADER = 1 + MACRO_SLOTS
# 133 words for the bodies, and each macro spends one of them on its own header
# -- which is exactly Flydigi's pair of limits, five macros and 128 steps in
# total, rather than a second constraint on top of them.
MACRO_WORDS = (MACRO_REGION - MACRO_HEADER) // MACRO_WORD
MACRO_STEP_BUDGET = MACRO_WORDS - MACRO_SLOTS
MACRO_TICK_MS = 10         # the stored unit below protocol 3.2
MACRO_MAX_VERSION = 2      # (proto & 0xF) at or above this keeps macros elsewhere

# The repeat interval at 820, one byte per slot, stored as milliseconds / 10.
# 0xFF is what an untouched slot holds and is carried through as None rather
# than reported as 2550 ms.
MACRO_INTERVAL_UNSET = 0xFF
MACRO_INTERVAL_MAX = 2540

# -- how many macros, how many steps, how fine the clock ----------------------
#
# **All three move with the protocol version, and hardcoding v3.1's was wrong
# in a way a Vader 5 owner would see.** `MappingConfigParser.GetMaxMacroCount`,
# `GetMaxMacroActionCount` and `GetMinMacroInterval` are one-line functions over
# the same test, and a UI that reads them from a constant offers a v3.2 pad half
# the slots it has, half the steps, and a repeat gap ten times coarser than its
# firmware accepts.
#
# **The test is `ProtoVersion >= 770`, not `(ProtoVersion & 0xF) >= 2`.** Those
# agree on every version that exists -- 769 is v3.1 and 770 is v3.2 -- and they
# are copied from different functions, so both are kept as written rather than
# unified into whichever one reads better. `MACRO_MAX_VERSION` above is the
# *layout* test, `ParseDataToConfig`'s own `data[0] >= 2`, and it decides where
# the macros live; this one is the *capability* test and decides how many fit.


# 128 steps is `MACRO_STEP_BUDGET` arrived at from the other end -- the page at
# 230 holds exactly that many -- and the two agreeing is the check that the
# region layout above and Flydigi's declared limit are the same fact.
#
# **`interval_max` is the field's ceiling and not a measured one**, on both
# rows. v3.1's 2540 ms is a byte of 10 ms units and has been on the pad here;
# v3.2's is a 16-bit millisecond field, so 65535 ms is what fits rather than
# what a Vader 5's firmware has been seen to accept. Flydigi clamp neither --
# their renderer bounds a *step's* delay to 8000 ms and leaves the repeat gap to
# the field.
MACRO_LIMITS_V31 = MacroLimits(MACRO_SLOTS, MACRO_STEP_BUDGET, MACRO_TICK_MS,
                               MACRO_INTERVAL_MAX)
MACRO_LIMITS_V32 = MacroLimits(slots=10, steps=256, tick_ms=1,
                               interval_max=0xFFFF)


def macro_limits(proto_version):
    """How many macros a profile of this version holds, and how finely.

    Take these off the config rather than off the model. A profile carries its
    own `ProtoVersion` and that is what Flydigi branch on, so a pad that ships
    v3.1 firmware and gains v3.2 in an update needs nothing here changed.
    """
    return MACRO_LIMITS_V32 if proto_version >= PROTO_V32 else MACRO_LIMITS_V31


# The embedded page and the separate store use the same key IDs.
def macro_key_name(key):
    name = key if isinstance(key, str) else KEY_NAMES.get(key)
    if name not in KEY_IDS:
        raise KeyError(f"no key {key!r}")
    return name


def _macro_key(key):
    """A trigger key id. Any key on the shell may run a macro."""
    if isinstance(key, int):
        return key & 0xFF
    return KEY_IDS[macro_key_name(key)]


def _macro_step_key(key):
    """A key id for one step, refusing the ones nothing can receive.

    M1-M4 and C/Z are remap *sources*: they have no XInput equivalent, so a
    step that presses one is a step the host never sees. Same reasoning as
    XINPUT_TARGETS, and the same failure if it is skipped -- a macro that
    plays perfectly and does nothing.
    """
    name = key if isinstance(key, str) else KEY_NAMES.get(key)
    if name not in XINPUT_TARGETS:
        raise ValueError(
            f"a macro step cannot send {key!r}: only {', '.join(XINPUT_TARGETS)} "
            "reach a host, the rest are remap sources with no XInput id")
    return KEY_IDS[name]


# MacroEnableType: what pressing the trigger key does.
MACRO_NONE, MACRO_ONCE, MACRO_WHILE_HELD, MACRO_TOGGLE = 0, 1, 2, 3
MACRO_TYPES = {
    MACRO_ONCE: "once",              # one pass per press
    MACRO_WHILE_HELD: "while held",  # repeats until the key is let go
    MACRO_TOGGLE: "toggle",          # a press starts it, another stops it
}


# -- the macro store, from protocol 3.2 ---------------------------------------
#
# From v3.2 the macro page leaves the profile and becomes a store of its own,
# moved by three commands with exactly the shape of 163/164/165:
#
#     read        172  [cfgId, pkgSize]                    -> N packets
#     write start 173  [cfgId, startIdx, nPkts, pkgSize]
#     write pack  174  [pktNum, data...]                   x N
#
# The 4.x SDK writes 81 packets. Vader 5 Pro 7.1.5.4 transfers 83,
# including four bytes beyond the 1,656-byte storage buffer. Keep the
# transfer size the controller returned throughout the edit and backup.
# See docs/protocol/profiles.md for the firmware replay and its limits.
#
#     [0..2]    version, little endian -- the store's own, echoed back on write
#     [2..4]    how many macros, little endian; 1..10, anything else means none
#     [4..24]   ten offsets into the bodies, 16-bit, in 4-byte words from 24.
#               only the first count offsets are active
#     [24..]    the bodies, each one
#                   [0]      trigger key id
#                   [1..3]   step count, little endian
#                   [3]      type, MacroEnableType
#                   [4..6]   repeat interval, little endian, milliseconds
#                   [6..12]  padding (SDK 0xFF, recorder 0x00)
#                   [12..32] a name, UTF-8 with the same padding
#                   [32..]   4 bytes per step: cumulative time (16-bit),
#                            key id, event
#
# Three things here are **not** what the v3.1 page does, and each is a way to
# get a v3.2 pad subtly wrong:
#
#   * **A step's time is in milliseconds, not 10 ms ticks.** The multiplier is
#     `GetMinMacroInterval`, which is 1 from 770 on. Writing 10 ms ticks into
#     this field would shorten delays tenfold.
#   * **The repeat interval belongs to the macro, not to the slot.** It is a
#     field of the body here, where v3.1 keeps five bytes at blob offset 820 --
#     and it is **milliseconds in both**, which is settled rather than assumed:
#     `MappingConfigParserV31` scales that byte by ten on the way into the bean
#     and by ten on the way out, and this store reads and writes it raw.
#   * **A macro can be named**, twenty bytes of it, which the v3.1 page has no
#     room for at all. Flydigi fill it with the name of the local macro file a
#     slot was loaded from.

MACRO_STORE_PACKETS = 83
MACRO_STORE_BYTES = MACRO_STORE_PACKETS * PKG_SIZE
MACRO_STORE_DATA_BYTES = 1656
MACRO_STORE_SIZES = (81 * PKG_SIZE, MACRO_STORE_BYTES)
MACRO_STORE_HEADER = 24
# Ten offsets whatever the limit, because the header is a fixed 24 bytes: the
# offset table is the shape of the store, and `MACRO_LIMITS_V32.slots` is how
# many of them a caller may fill.
MACRO_STORE_SLOTS = 10
MACRO_STORE_BODY = 32
MACRO_RECORD_STEPS = 64
MACRO_RECORD_BYTES = MACRO_STORE_BODY + MACRO_RECORD_STEPS * MACRO_WORD
MACRO_NAME_BYTES = 20
MACRO_OFFSET_UNSET = 0xFFFF


def _macro_ranges(data, *, separate, strict=False):
    """Return (slot, start, end) once per distinct, readable body.

    The recorder can leave offsets out of order or repeat one. Firmware
    looks them up independently. Bound a read by the next higher address,
    retaining table order for the inline page's per-slot repeat intervals.
    Never rebuild a store from a partial or ambiguous view of its contents.
    """
    header = MACRO_STORE_HEADER if separate else MACRO_HEADER
    body = MACRO_STORE_BODY if separate else MACRO_WORD
    firmware = separate and len(data) == MACRO_STORE_BYTES
    end = min(len(data), MACRO_STORE_DATA_BYTES) if separate else len(data)
    if end < header:
        if strict:
            raise ValueError("Incomplete macro header.")
        return []
    if separate:
        count, *offsets = struct.unpack_from(f"<{1 + MACRO_STORE_SLOTS}H", data, 2)
    else:
        count, *offsets = data[:header]
    if count > len(offsets):
        # Older empty pages can be erased throughout, including the count.
        first = 2 if separate else 0
        if strict and any(value != 0xff for value in data[first:end]):
            raise ValueError("Invalid macro count.")
        return []

    # 7.1.5.4 checks room for a full 288-byte record at *each start*
    # even when the SDK placed short records closer together (0x10a00).
    required = MACRO_RECORD_BYTES if firmware else body
    starts = {}
    for slot, offset in enumerate(offsets[:count]):
        start = header + offset * MACRO_WORD
        if start + required > end or start in starts:
            if strict:
                raise ValueError("Invalid or duplicate macro offset.")
            continue
        starts[start] = slot
    ranges = []
    for start, slot in starts.items():
        stop = min((other for other in starts if other > start), default=end)
        if stop - start >= body:
            ranges.append((slot, start, stop))
        elif strict:
            raise ValueError("Overlapping macro headers.")
    return ranges


def _validate_macro_page(data, *, separate):
    """Check that the entire page is safe to repack or import as a backup."""
    limits = MACRO_LIMITS_V32 if separate else MACRO_LIMITS_V31
    body = MACRO_STORE_BODY if separate else MACRO_WORD
    triggers = set()
    total = 0
    for _, start, end in _macro_ranges(data, separate=separate, strict=True):
        key, count, kind = struct.unpack_from("<BHB", data, start)
        if key in triggers:
            raise ValueError("Multiple macros have the same trigger.")
        triggers.add(key)
        if separate and len(data) == MACRO_STORE_BYTES and count > MACRO_RECORD_STEPS:
            raise ValueError(f"This firmware plays at most {MACRO_RECORD_STEPS} steps per macro.")
        steps = start + body
        if steps + count * MACRO_WORD > end:
            raise ValueError("Truncated or overlapping macro steps.")
        total += count
        if total > limits.steps:
            raise ValueError(f"This profile holds at most {limits.steps} macro steps.")
        previous = 0
        for at in range(steps, steps + count * MACRO_WORD, MACRO_WORD):
            when = struct.unpack_from("<H", data, at)[0]
            if when < previous:
                raise ValueError("Macro timestamps are out of order.")
            previous = when
        if separate and kind in (MACRO_WHILE_HELD, MACRO_TOGGLE):
            interval = struct.unpack_from("<H", data, start + 4)[0]
            if previous + interval > 0xffff:
                raise ValueError("Macro duration plus repeat gap cannot exceed 65535 ms.")


def _macro_name(raw):
    """The name field as text, or "" -- which is what an unwritten one is.

    **Flydigi's own reader cannot do this**, and the divergence is deliberate.
    Their writer fills the twenty bytes with 0xFF and copies the name over the
    front; their reader then calls `Encoding.UTF8.GetString` on the lot and
    trims `'\\uffff'`, which is not the character 0xFF decodes to -- .NET
    substitutes U+FFFD, the replacement character, and the trim does not match
    it. So a name shorter than the field comes back from their own parser with
    up to nineteen replacement characters welded to the end of it.

    Padding is stripped here before decoding rather than after, which is the
    same fix `read_nickname` needed for the same reason: a field is text up to
    its filler, and the filler is not text.
    """
    raw = bytes(raw).split(b"\xff", 1)[0].split(b"\x00", 1)[0]
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return ""


class MacroStore:
    """One v3.2 profile's separate macro transfer, including packet padding."""

    def __init__(self, blob=None, cfg_id=None):
        self.blob = bytearray(blob if blob is not None
                              else b"\xff" * MACRO_STORE_BYTES)
        self.cfg_id = cfg_id

    def copy(self):
        return MacroStore(self.blob, self.cfg_id)

    @property
    def firmware_layout(self):
        """The 83-packet layout observed on Vader 5 Pro 7.1.5.4."""
        return len(self.blob) == MACRO_STORE_BYTES

    def empty_copy(self):
        """Reset bodies without changing the slot's version or transfer size."""
        store = self.copy()
        store.blob[2:4] = b"\0\0"
        end = min(len(store.blob), MACRO_STORE_DATA_BYTES)
        store.blob[4:end] = b"\xff" * (end - 4)
        return store

    @property
    def version(self):
        """The store's own version word, 0x0100 after the 7.1.5.4 parser runs."""
        return struct.unpack_from("<H", self.blob, 0)[0]

    @version.setter
    def version(self, value):
        struct.pack_into("<H", self.blob, 0, int(value) & 0xFFFF)

    def macros(self):
        """Every macro in slot order, preserving unknown keys and events."""
        return [macro for _, macro in self._records()]

    def has_trigger(self, key_id):
        """Check the Buttons page binding without decoding all steps per key."""
        return any(self.blob[start] == key_id
                   for _, start, _ in _macro_ranges(self.blob, separate=True))

    def _records(self):
        """Yield body positions alongside decoded records for lossless edits."""
        for _, start, end in _macro_ranges(self.blob, separate=True):
            body = self.blob[start:end]
            claimed = body[1] | (body[2] << 8)
            steps = min(claimed, (len(body) - MACRO_STORE_BODY) // MACRO_WORD)
            actions, previous = [], 0
            for index in range(steps):
                at = MACRO_STORE_BODY + index * MACRO_WORD
                when = body[at] | (body[at + 1] << 8)
                actions.append({
                    "delay": when - previous,
                    "key": KEY_NAMES.get(body[at + 2], body[at + 2]),
                    "event": body[at + 3],
                })
                previous = when
            yield start, {
                "key": KEY_NAMES.get(body[0], body[0]),
                "type": body[3],
                "interval": struct.unpack_from("<H", body, 4)[0],
                "name": _macro_name(body[12 : 12 + MACRO_NAME_BYTES]),
                "steps": actions,
            }

    def macro(self, key):
        """The macro bound to one key, or None."""
        name = KEY_NAMES.get(key, key) if not isinstance(key, str) else key
        return next((m for m in self.macros() if m["key"] == name), None)

    def set_macros(self, macros, limits=MACRO_LIMITS_V32):
        """Replace the whole store, the same read-modify-write as everywhere.

        A macro may carry a `name`; anything longer than twenty **bytes** is
        refused rather than truncated, for the reason `identity.NICKNAME_MAX` is
        -- a name silently shortened on the device is worse than a rejected one.
        """
        _validate_macro_page(self.blob, separate=True)
        macros = list(macros)
        if len(macros) > limits.slots:
            raise ValueError(
                f"the store holds {limits.slots} macros, got {len(macros)}")
        total = sum(len(m.get("steps", ())) for m in macros)
        if total > limits.steps:
            raise ValueError(
                f"{total} steps across {len(macros)} macro(s); the store holds "
                f"{limits.steps} in total")

        # The onboard recorder appends and removes whole 288-byte records.
        # Keep that stride while it fits. The SDK packs by actual length,
        # which also allows all ten slots to fit under the 256-step budget.
        space = min(len(self.blob), MACRO_STORE_DATA_BYTES)
        fixed = self.firmware_layout and len(macros) * MACRO_RECORD_BYTES <= space - MACRO_STORE_HEADER
        previous = {m["key"]: (start, m) for start, m in self._records()}
        blob = self.blob.copy()
        for start, record in previous.values():
            end = start + MACRO_STORE_BODY + MACRO_WORD * len(record["steps"])
            blob[start:end] = b"\xff" * (end - start)
        struct.pack_into("<H", blob, 2, len(macros))
        for slot in range(len(macros), len(previous)):
            struct.pack_into("<H", blob, 4 + 2 * slot, MACRO_OFFSET_UNSET)

        pos = MACRO_STORE_HEADER
        for slot, macro in enumerate(macros):
            steps = list(macro.get("steps", ()))
            if self.firmware_layout and len(steps) > MACRO_RECORD_STEPS:
                raise ValueError(f"this firmware plays at most {MACRO_RECORD_STEPS} steps per macro")
            size = MACRO_STORE_BODY + len(steps) * MACRO_WORD
            old = previous.get(macro.get("key"))
            if old and macro == old[1]:
                # An unrelated recording may contain stick events or bytes
                # in the name/padding that the editor cannot reproduce.
                body = self.blob[old[0]:old[0] + size]
            else:
                body = self._encode(macro, steps)
            if pos + size > space:
                raise ValueError("macros exceed the space in this store")
            struct.pack_into("<H", blob, 4 + 2 * slot, (pos - MACRO_STORE_HEADER) // MACRO_WORD)
            blob[pos:pos + size] = body
            pos += MACRO_RECORD_BYTES if fixed else size
        _validate_macro_page(blob, separate=True)
        self.blob = blob

    @staticmethod
    def _encode(macro, steps):
        body = bytearray(b"\xff" * MACRO_STORE_BODY)
        kind = int(macro.get("type", MACRO_ONCE)) & 0xFF
        interval = max(0, min(0xFFFF, int(macro.get("interval") or 0)))
        struct.pack_into("<BHBH", body, 0, _macro_key(macro.get("key")),
                         len(steps), kind, interval)
        raw = str(macro.get("name") or "").encode("utf-8")
        if len(raw) > MACRO_NAME_BYTES:
            raise ValueError(
                f"the macro name {macro.get('name')!r} is {len(raw)} bytes "
                f"and the field holds {MACRO_NAME_BYTES}")
        body[12:12 + len(raw)] = raw
        when = 0
        for step in steps:
            when += max(0, int(step.get("delay", 0)))
            if when > 0xFFFF:
                raise ValueError("a macro cannot last longer than 65535 ms")
            body += struct.pack("<HBB", when, _macro_step_key(step.get("key")),
                                int(step.get("event", MACRO_PRESS)) & 0xFF)
        if kind in (MACRO_WHILE_HELD, MACRO_TOGGLE) and when + interval > 0xFFFF:
            raise ValueError("macro duration plus repeat gap cannot exceed 65535 ms")
        return body

    def set_macro(self, key, steps, macro_type=MACRO_ONCE, interval=None,
                  name=None, limits=MACRO_LIMITS_V32):
        """Bind a macro to one key, replacing any macro already on it.

        Unlike `MappingConfig.set_macro` this writes no key table -- the store
        does not have one. A caller binding a key to its macro does both, which
        is what `MappingConfig.set_macro` is for on a v3.2 profile.
        """
        wanted = macro_key_name(key)
        macros = self.macros()
        replacement = {"key": wanted, "type": macro_type, "interval": interval,
                       "name": name, "steps": list(steps)}
        for index, macro in enumerate(macros):
            if macro["key"] == wanted:
                macros[index] = replacement
                break
        else:
            macros.append(replacement)
        if len(macros) > limits.slots:
            raise ValueError(
                f"all {limits.slots} macro slots are taken; clear one first")
        self.set_macros(macros, limits=limits)

    def clear_macro(self, key):
        """Drop the macro on a key. Leaves the key table to the caller."""
        wanted = macro_key_name(key)
        self.set_macros([m for m in self.macros() if m["key"] != wanted])


@dataclass(frozen=True)
class MacroPage:
    """A view into the profile and optional separate store. Never copies either."""

    blob: bytearray
    macro_store: MacroStore | None

    @property
    def proto_version(self) -> int:
        return proto_version(self.blob)

    # -- macros ------------------------------------------------------------
    #
    # See the block comment beside OFF_MACROS for the page layout. A macro is
    # a dict:
    #
    #     {"key": "m1", "type": MACRO_ONCE, "interval": 30,
    #      "steps": [{"delay": 0, "key": "a", "event": MACRO_PRESS}, ...]}
    #
    # `delay` is the pause in milliseconds before that step, quantised to 10 ms
    # on the wire. `interval` is Flydigi's own per-slot field, the one the
    # factory leaves at 30 ms; None means the slot has never been written.

    @property
    def macro_limits(self):
        """How many macros this profile holds, how many steps, how fine. See
        `macro_limits`, which this reads off the profile's own version."""
        return macro_limits(self.proto_version)

    @property
    def macro_page(self):
        """The stored macro bytes, for asking whether they have changed.

        Apex 5 needs 162 after a change. Vader 5 Pro 7.1.5.4 rebuilds
        playback on save (166), even if the key table stayed unchanged.
        """
        if not self.macros_in_blob:
            return b"" if self.macro_store is None else bytes(self.macro_store.blob)
        page = bytes(self.blob[OFF_MACROS : OFF_MACROS + MACRO_REGION])
        cycles = bytes(self.blob[OFF_MACRO_CYCLE : OFF_MACRO_CYCLE + MACRO_SLOTS])
        return page + cycles

    @property
    def macros_in_blob(self):
        """Whether this profile is one that carries its macros at 230.

        False from protocol 3.2, where they move to their own command family.
        Reading is allowed either way -- an older blob still parses -- but
        writing is not, because on such a pad this region is not what the
        firmware plays.
        """
        return (self.proto_version & 0xF) < MACRO_MAX_VERSION

    def _macro_intervals(self):
        """The five repeat intervals, in ms, or None where never written."""
        base = OFF_MACRO_CYCLE
        if len(self.blob) < base + MACRO_SLOTS:
            return [None] * MACRO_SLOTS
        return [None if raw == MACRO_INTERVAL_UNSET else raw * MACRO_TICK_MS
                for raw in self.blob[base : base + MACRO_SLOTS]]

    def validate_macros(self):
        """Raise ValueError if the attached macros cannot be safely restored or edited."""
        if self.macros_in_blob:
            _validate_macro_page(self.blob[OFF_MACROS:OFF_MACROS + MACRO_REGION], separate=False)
        elif self.macro_store is not None:
            _validate_macro_page(self.macro_store.blob, separate=True)

    @property
    def macro_warning(self):
        """Explain a read-only macro view while keeping the raw backup available."""
        try:
            self.validate_macros()
        except ValueError as exc:
            return f"{exc} Macros are read-only. Back up the profile before making changes."
        return ""

    def macros(self):
        """Every macro stored in this profile, in slot order.

        Permissive on purpose: a step whose key id is not one a host can
        receive is reported as the raw id rather than refused, so a profile
        written by something else reads back as what it is. `set_macros` is
        the strict half.

        From v3.2 this is the attached store's list. A v3.2 profile with no
        store attached reports no macros rather than raising: it has not been
        asked for, and a profile read without one is a profile whose macros
        were not fetched, not a profile with none.
        """
        if not self.macros_in_blob:
            return [] if self.macro_store is None else self.macro_store.macros()
        data = self.blob[OFF_MACROS : OFF_MACROS + MACRO_REGION]
        intervals = self._macro_intervals()
        out = []
        for slot, start, end in _macro_ranges(data, separate=False):
            body = data[start:end]
            steps_stored = body[1] | (body[2] << 8)
            # Trust the space, not the count: a truncated body would otherwise
            # read past its own end into the next macro's first step.
            steps = min(steps_stored, (len(body) - MACRO_WORD) // MACRO_WORD)
            actions, previous = [], 0
            for index in range(steps):
                at = MACRO_WORD + index * MACRO_WORD
                when = (body[at] | (body[at + 1] << 8)) * MACRO_TICK_MS
                actions.append({
                    "delay": when - previous,
                    "key": KEY_NAMES.get(body[at + 2], body[at + 2]),
                    "event": body[at + 3],
                })
                previous = when
            out.append({
                "key": KEY_NAMES.get(body[0], body[0]),
                "type": body[3],
                "interval": intervals[slot],
                "steps": actions,
            })
        return out

    def macro(self, key):
        """The macro bound to one key, or None."""
        name = KEY_NAMES.get(key, key) if not isinstance(key, str) else key
        return next((m for m in self.macros() if m["key"] == name), None)

    def set_macros(self, macros):
        """Replace the whole macro page.

        Everything is written from this list, so a caller edits by reading
        `macros()`, changing it, and passing it back -- the same read-modify-
        write the rest of this module uses for blocks with more than one field.

        The key table is left alone. Binding a key to its macro is
        `set_mapping(key, "macro")`, and `set_macro` does both.
        """
        limits = self.macro_limits
        if not self.macros_in_blob:
            if self.macro_store is None:
                raise ProtocolError(
                    f"protocol {self.proto_version >> 8}.{self.proto_version & 0xF} "
                    "keeps macros in their own store, not in the profile, and "
                    "this config has none attached -- read one with "
                    "read_macro_store(), or let read_config() do it")
            return self.macro_store.set_macros(macros, limits=limits)
        self.validate_macros()
        macros = list(macros)
        if len(macros) > limits.slots:
            raise ValueError(f"the pad holds {limits.slots} macros, got {len(macros)}")
        total = sum(len(m.get("steps", ())) for m in macros)
        if total > limits.steps:
            raise ValueError(
                f"{total} steps across {len(macros)} macro(s); the page holds "
                f"{limits.steps} in total")

        header = bytearray(MACRO_HEADER)
        header[0] = len(macros)
        body = bytearray()
        word = 0
        for slot, macro in enumerate(macros):
            header[1 + slot] = word
            steps = list(macro.get("steps", ()))
            body += bytes([_macro_key(macro.get("key")),
                           len(steps) & 0xFF, (len(steps) >> 8) & 0xFF,
                           int(macro.get("type", MACRO_ONCE)) & 0xFF])
            ticks = 0
            for step in steps:
                # Each gap is quantised on its own and the ticks accumulated,
                # which is what Flydigi's writer does. Summing first and
                # dividing once would drift away from what their app produces
                # for the same recording.
                ticks = min(0xFFFF, ticks + max(0, int(step.get("delay", 0)))
                            // MACRO_TICK_MS)
                body += bytes([ticks & 0xFF, ticks >> 8,
                               _macro_step_key(step.get("key")),
                               int(step.get("event", MACRO_PRESS)) & 0xFF])
            word += 1 + len(steps)

        # 0xFF fill behind the bodies, as their writer emits -- so a page we
        # write matches one Space Station wrote byte for byte.
        region = bytearray(b"\xff" * MACRO_REGION)
        region[: len(header) + len(body)] = header + body
        _validate_macro_page(region, separate=False)
        self.blob[OFF_MACROS : OFF_MACROS + MACRO_REGION] = region

        # The intervals belong to the slots rather than to the macros in them,
        # and Flydigi's writer re-emits all five from the read -- so a slot
        # nobody set keeps its byte instead of being blanked. Passing None
        # therefore means "leave this slot alone", which is what a factory 30 ms
        # survives on.
        #
        # **"Leave it alone" means a slot that still holds a macro.** A slot the
        # list no longer reaches holds a number belonging to a macro that is
        # gone, and the next macro to land there inherits it -- which is not a
        # theory. Traced on the factory blob: `set_macro("m1", interval=100)`,
        # `set_macro("m2", interval=2000)`, `clear_macro("m1")` leaves the bytes
        # at `[200, 200, 3, 3, 3]` because clearing shifts m2 down into slot 0
        # and never touches slot 1; a following `set_macro("m3", steps)` with no
        # interval then reports 2000 ms that nobody set. So the tail is blanked
        # to `MACRO_INTERVAL_UNSET`, which is the value `_macro_intervals` reads
        # back as None -- "never written", which is what a vacated slot is.
        #
        # This is the one place here that does not simply reproduce what their
        # writer emits, and it is a deliberate divergence: the alternative is a
        # byte that is provably wrong about the macro reading it. The 0xFF fill
        # above, which *is* byte-for-byte parity, is the macro page at 230; this
        # is the cycle block at 820 and a different question.
        if len(self.blob) >= OFF_MACRO_CYCLE + MACRO_SLOTS:
            for slot, macro in enumerate(macros):
                interval = macro.get("interval")
                if interval is not None:
                    self.blob[OFF_MACRO_CYCLE + slot] = max(
                        0, min(MACRO_INTERVAL_MAX, int(interval))) // MACRO_TICK_MS
            for slot in range(len(macros), MACRO_SLOTS):
                self.blob[OFF_MACRO_CYCLE + slot] = MACRO_INTERVAL_UNSET
