# GPA6 configuration protocol

Apex 6 and Apex 6 Pro use GPA6, including the Phantom Blade Zero and
Zenless Zone Zero editions of the Pro. The driver applies the [same firmware
rules](../research/apex6.md#what-the-new-haptics-expose) to all three Pro
editions. For Vader 5 Pro 7.2.2.8 see the [separate compatibility results](../research/vader5.md).
Start with
[transport](#transport-and-configuration-commands), then check the format versions
before decoding [global settings](#global-settings-ram-1-formats-22-and-25),
[XMUL mappings](#mapping-profiles-ram-5-xmul-versions) or [LGHT lighting](#lighting-ram-4-lght-v2).
See [motor waveforms and trigger presets](waveforms.md) for live effects
and [screen uploads](screen.md) for display transfers.

**Back up before writing.** On Pro firmware 9.0.6.8, a mapping edit persisted
through a restart without an explicit save. [Backup and recovery](../reference/apex6-cli.md#back-up-and-restore)

## Configuration format reference

This section consolidates the formats used by `flydigi/gpa6.py` and
`flydigi/codecs/gpa6/`. Layouts come from the pinned vendor
[core, codec and contract](../research/apex6.md#evidence-and-versions). The [hardware findings](../research/apex6.md#apex-6-pro-hardware-findings-2026-11-07) distinguish what was
actually exercised on Pro firmware 9.0.6.8. A recovered field or enum does not
by itself mean its physical behavior has been tested or that the editor exposes
it. Reserved and uninterpreted bytes must be preserved.

All offsets and enum values below are **decimal**, except numbers prefixed with
`0x` and byte strings in code blocks. `u8`, `u16` and `u32` mean unsigned integers;
multi-byte configuration values are little-endian. Offsets in an XMUL or LGHT
body start at its four-byte magic, excluding the optional outer envelope.

### Transport and configuration commands

The 32-byte GPA6 request body, excluding any HID report-ID prefix, is:

| Body offset | Size | Meaning |
|---|---|---|
| 0 | 2 | Magic `5a a5` |
| 2 | 1 | Command |
| 3 | 1 | Payload length + 2 |
| 4 | 0–27 | Payload, then zero padding through offset 30 |
| 31 | 1 | Sum of bytes 2–30, modulo 256 |

On the measured receiver descriptor, hidraw writes prepend `00` to this body;
input reports are unnumbered and arrive without that byte. Other report layouts
must be derived from the HID descriptor, not borrowed from Apex 5.

Normal success replies have prefix `5a a5 command 01 00`, then the command's
payload. A3/A4 use the vendor's v21 reply variant, whose payload starts directly
after `5a a5 command`. Payload length comes from the command format, not a
request-style length byte. Compact replies place the checksum immediately after
the payload. Padded replies normally put it at offset 31. The reader also
accepts a checksum in the last byte of a longer report. The checksum sums bytes from
offset 2 up to, but excluding, the checksum. Padding is zero. Normal error
replies use byte 3 = 0 and an error byte at body offset 5.

**Timing on Pro firmware 9.0.6.8.** Allow 100 ms before repeating an
identical control request. The controller suppressed faster duplicates.
Waveform frames keep their 8 ms cadence. [Receiver tests](../research/apex6.md#apex-6-pro-hardware-findings-2026-11-07)

| Command | Request payload | Success payload |
|---|---|---|
| `0x07` | Empty | Global, mapping and LED protocol versions: three `u16`; observed `(22, 19, 10)` and `(25, 110, 10)` |
| `0xA0` | `fieldId:u8, encodedValue...` | `0, fieldId` |
| `0xA1` | Empty | `activeSlot:u8, slotCRC16[4]:u16, globalCRC16:u16` (11 bytes) |
| `0xA2` | `slot:u8` | Same state layout as A1 |
| `0xA3` query | `1, ramId` | `1, status, ramId, slot, length:u16, crc32:u32` |
| `0xA3` chunk | `0, ramId, chunkIndex, 16` | `0, status, ramId, slot, totalLength:u16, chunkIndex:u8, count:u8, data...` |
| `0xA4` begin | `0, ramId, length:u16, crc32:u32` | `op, status, ramId, slot, length:u16, crc32:u32` |
| `0xA4` chunk | `1, byteOffset:u16, count:u8, data...` (up to 16 bytes) | Same layout, length reports the highest end offset reached |
| `0xA4` commit | `2, length:u16, crc32:u32` | Same layout, echoes length and CRC32 |
| `0xA4` abort | `3` | 10-byte v21 reply. Check only the leading `3, 0` and ignore the remaining fields. |
| `0xA7` | `1, slot` | `0` |
| `0xAF` | `0xFF` (controller-wide factory reset) | `0` before the reset task runs |

The AF request body starts with `5a a5 af 03 ff` and ends in checksum
`b1`. The [paired replay](../../tools/firmware_acceptance/gpa6_profiles.py)
on Apex 6 Pro 9.0.8.6 and Vader 5 Pro 7.2.2.8 observes the acknowledgement
while storage and unsaved RAM are still unchanged. Never replay AF after
a timeout or disconnect.

The [full reset replay in issue 20](https://github.com/mkaliaha/openflydigi/issues/20)
covered DeviceTypes 149, 150, 152 and 153 on 9.0.8.6 and 130 on 7.2.2.8.
The firmware restored all four profiles and globals, selected slot 0 and
requested a restart. Reloading showed user stick and IMU calibration gone
and factory stick calibration retained. Radio pairing loss and reconnect
timing still require physical tests.

A3 status 0 means success. Chunk indices address 16-byte units; the final
chunk can be short or padded, so trim to the total length before checking CRC32.
The one-byte index limits this reader to 4096 bytes.

In offline replay, Vader 5 Pro 7.2.2.8 and Apex 6 Pro 9.0.8.6 cache one
A3 block. A query, chunk zero or a change of RAM ID refreshes the bytes.
Switching slots between chunks changes the slot in the reply header while
the length and data can still belong to the previous slot. Reject a changed
slot even when the data and CRC match the original query.

On Vader 5 Pro 7.2.2.8 and Apex 6 Pro SKU 150 on 9.0.6.8 and 9.0.8.6,
A1's active slot CRC16 matches bytes 2–3 of the wrapped XMUL block.
The global CRC16 is CRC16-CCITT (initial value `0xffff`) over ASCII
`XMUL` followed by the 80 bytes of RAM 1 after the `01, activeSlot`
prefix. This matched 165 recorded Pro snapshots and the Vader dispatcher.
An inactive Vader slot reports zero both for a missing mapping record and
for a stored mapping with CRC16 zero. The [slot replay](../research/vader5.md#guarded-configuration)
verifies both cases by switching back and comparing the original bytes.
Lighting and motor edits can leave A1 unchanged. [Desktop saves](../development/gpa6-session.md)
use A3 to check the slot, length and CRC32 against the reviewed bytes
and verify each changed block. On builds with verified staging support,
the editor queries the upload target, globals and mapping before Commit,
checking each distinct block once. A7 keeps the combined A1 check.
After a single edit times out, reload before writing again. A commit
consumes the staged data. Only an interrupted upload needs an abort.
Rollback of a multi-step edit requires full byte comparisons.

**Slot numbering.** The wire uses 0–3. Both CLIs use 1–4 for `slot NUMBER`.
The optional Apex 6 `restore --slot` and `library restore --slot` guards
use 0–3. Vader requires `--from-slot` for selection and `--slot` for
apply and restore, all in 1–4. The guards check the active slot.

RAM IDs are **1 global, 4 lighting, 5 mapping, 6 motors**. OpenFlydigi
limits A4 writes to lighting (4) and mapping (5). Use A0 for global fields
and command `0x53` area 0 for supported persistent trigger settings.

A4 stages a full block and commits it to active RAM. Verify the result by
reading the block back with A3. A4 uses byte offsets, while A3 uses 16-byte
chunk indices. A duplicate last A4 chunk was idempotent on the tested Pro.
OpenFlydigi retries timed-out chunks up to three attempts and never
automatically repeats begin or commit.

[Paired replay](../../tools/firmware_acceptance/parity.py) on Apex 6 Pro
150 9.0.8.6 and Vader 5 Pro 7.2.2.8 found that A4 can overwrite an earlier
offset. An incomplete commit returns status 4 with the received length and
CRC and consumes the staging buffer. A late commit after abort or refusal
returns `00 00 02` followed by seven zeros. Check the operation and slot
as well as the status. Both builds preserved staging across A3 reads, so
the driver can recheck the complete review before committing on those
builds. A switch after the last check can still redirect a commit.

### Profile selection and storage

A2 selects a resident slot. Its immediate reply contains the requested
slot and the outgoing checksums. **Only a valid queued A1 naming the
destination confirms activation.** The desktop and CLI keep the A2 receive
window open for that report. They send no confirmation query and never
repeat A2. An explicit rejection ends selection.

The [firmware replay](../../tools/firmware_acceptance/gpa6_profiles.py)
uses Apex 6 and Pro 9.0.8.6 and Vader 5 Pro 7.2.2.8. The switch task sets
one pending flag. The report service clears it and builds A1 from the
current state. Delivery to the host depends on the transport.

| Selection | Queued reports per board |
|---|---|
| Different slot, service between changes | One A1 per change across all 12 source and destination pairs |
| Current slot | None across all four slots |
| Two changes before the service runs | One A1 for the latest slot |

| Firmware | A1 report service | Transmit queue entry |
|---|---|---|
| Apex 6 and Pro 9.0.8.6 | `0x08018DB4` | `0x080176D4` |
| Vader 5 Pro 7.2.2.8 | `0x0801EBDC` | `0x0801D36C` |

**Apex 6 Pro 9.0.8.6 receiver measurements.** Each trial uses one A3
query and a 230 ms receive window with no further host requests.

| Query timing | Profile changes | Duplicate A3 replies |
|---|---|---|
| Immediately after the A2 acknowledgement | Profile 2 → 3 | 2 of 2 trials |
| After the matching A1 | 11 changes, including four from Profile 2 → 3 | 0 of 11 trials |

A duplicate can affect either RAM 1 or RAM 4. The observed sequence is
A3, 0x36, A1, identical A3. The capture cannot identify which component
produces the second copy.

A2 can store the outgoing slot. A7 requests a flush of the **active**
profile on the next save task pass, even with a stale slot argument.
Both operations can persist global settings. The [live review](../development/gpa6-session.md)
covers all four blocks, including RAM 1. Portable profiles contain only
RAM 4, 5 and 6.

**A4 edits can persist without A7.** The
[Apex 6 Pro](../research/apex6.md#profile-and-motor-state-in-pro-9086-replay)
and [Vader 5 Pro](../research/vader5.md#configuration-and-persistence)
firmware images schedule delayed writes. Exact flash timing on hardware
is unknown. Neither switching slots nor restarting guarantees rollback.
[Pro persistence measurements](../research/apex6.md#apex-6-pro-hardware-findings-2026-11-07)
cover same-slot selection and switching away and back. A4 and A7 cannot
write an Apex 5 profile blob.

### XMUL/LGHT outer envelope

The captured RAM 4/5 blocks have this envelope; the format readers also accept
bare bodies beginning with their magic:

| Block offset | Size | Meaning |
|---|---|---|
| 0 | 2 | Total block length, including this four-byte envelope |
| 2 | 2 | CRC16-CCITT of the body, polynomial `0x1021`, initial value `0xffff`, no final XOR |
| 4 | Remaining | XMUL or LGHT body |

A3/A4 CRC32 covers the **entire block**, including this envelope, using the
standard reflected IEEE CRC32 (`zlib.crc32`). These checksums are independent of
the GPA6 packet checksum and LGHT's inner sums.

### Global settings: RAM 1, formats 22 and 25

The block is 82 bytes: a two-byte prefix and an 80-byte payload. The captured
prefix is `01 00`; it is **not** the XMUL/LGHT length/CRC envelope, and its
semantics are not established. The table's offsets start at the 80-byte payload;
add two for an offset in the full RAM block. A0 field IDs are independent of
those offsets. Values/ranges listed are what the current editor accepts.

| Payload offset | Size | Field | A0 field ID | Encoding / editor values |
|---|---|---|---|---|
| 3 | 1 | Sleep time | 32 | Minutes, integer 0–255; special meaning of zero not hardware-tested |
| 4 | 1 | Quick switching | 20 | Boolean, write 0/1 |
| 7 | 32 | Display name | Not exposed | UTF-8 up to first NUL; read only |
| 39 | 1 | Stick center auto-adjust | 25 | Boolean, write 0/1 |
| 40 | 1 | Local mapping | 23 | Boolean, write 0/1 |
| 41 | 2 | USB report rate | 33 | `u16` Hz: 125, 250, 500, 1000 |
| 43 | 1 | Stick resolution | 34 | 8–12 bits |
| 47 | 1 | Allow third-party access | 37 | Boolean, write 0/1 |
| 52 | 1 | XInput Home | 38 | Boolean, write 0/1 |

The pinned decoder treats boolean value 1 as true. Other bytes remain opaque.
A0 applies a field directly without an XMUL blob or the profile editor's
A4/A7 sequence. Its acknowledgement identifies the field but omits the
value. The desktop checks the A3 length and CRC32 against the entire
expected RAM 1 block. An unexpected checksum requires a full settings read.

### Mapping profiles: RAM 5, XMUL versions

Command 7 reports the mapping protocol. The header identifies the layout
stored in a specific profile. `codecs.gpa6.blocks.MAPPING_LAYOUTS` permits these pairs.

| Command 7 mapping protocol | Accepted XMUL header | Layout on write |
|---|---|---|
| 18 | 8 | 1.8 |
| 19 | 9 | 1.9 |
| 110 | 9 or 10 | [1.10](#xmul-110-on-pro-firmware-9086) |

| Body offset | Size | Meaning |
|---|---|---|
| 0 | 4 | ASCII `XMUL` |
| 4 | 4 | Version `u32` (8, 9 or 10) |
| 8 | 1 | Slot count, exactly 1 |
| 9 | 3 | Reserved |
| 12 | 2 | Long-press threshold in milliseconds |
| 14 | 2 | Double-press threshold in milliseconds |
| 16 | 4 | Reserved |
| 20 | 1 | Internal slot ID, 0; not the currently selected hardware slot |
| 21 | 3 | Reserved |
| 24 | 1 | Layer count, 1–4 |
| 25 | 3 | Reserved |
| 28 | Variable | Layers in sequence, then optional TLVs |

The long/double-press thresholds are shared by every button and layer in this
profile. Each hardware profile can hold different values. They are not per-button
fields or controller-wide global settings. The captured defaults were 300/400 ms.
The vendor's mapping UI describes long press as activation after holding for the
configured duration, and double press as two presses within the time limit.
On the emulated **Apex 6 Pro SKU 150, 9.0.8.6** and **Vader 5 Pro
DeviceType 130, 7.2.2.8**, long press fired after 300 ms with 120, 725
and 900 ms stored. The desktop and CLI preserve those bytes and offer
only the double-press window for editing on these versions. See the
[output checks](../research/vader5.md#onboard-inputs-and-outputs).
The older physical Pro tests below did not measure the timing boundary.
No equivalent fields have been identified in the decoded Apex 5 profile
format. Macro delays and repeat intervals are separate settings.

Each layer has an eight-byte header:

| Layer-relative offset | Size | Meaning |
|---|---|---|
| 0 | 1 | Layer ID, unique within the profile, 0–3 |
| 1 | 1 | Reserved |
| 2 | 2 | Number of source-button mapping entries |
| 4 | 2 | Number of macro definitions |
| 6 | 2 | Reserved |

Following that header, sections appear in this exact order: mapping entries,
macro definitions, left trigger zones, right trigger zones, left stick zones,
right stick zones. Their variable lengths determine where the next layer starts.

Each **mapping entry** starts with `source:u8, activatorCount:u8, reserved:u16`,
followed by `activatorCount` five-byte records: `activatorType:u8, target[4]`.
The vendor limit is five activators per source. Activator types are simple (0),
timing-single (1), timing-long (2), timing-double (3), pulse-press (4),
pulse-release (5) and toggle (6). The CLI's `bind` command writes all seven types.

The supported source and gamepad-target IDs are:

| ID | Button | ID | Button |
|---|---|---|---|
| 0 | A | 11 | D-pad down |
| 1 | B | 12 | D-pad left |
| 2 | X | 13 | D-pad right |
| 3 | Y | 14 | C |
| 4 | LB | 15 | Z |
| 5 | RB | 16 | M1 |
| 6 | Back | 17 | M2 |
| 7 | Start | 18 | M3 |
| 8 | Left stick click | 19 | M4 |
| 9 | Right stick click | 20 | M5 |
| 10 | D-pad up | 21 | M6 |

A gamepad target is `[0, buttonId, 0, 0]`. Other four-byte targets use the shared
action codec described below; unselected entries remain verbatim. For example,
a complete M1-to-B entry is:

```text
10 01 00 00  00 00 01 00 00
source/count  simple + gamepad B
```

Removing an override removes the whole entry and decrements the layer's entry
count. Replacing an entry replaces all of its activators. Other source entries,
layer headers and the following sections retain their original bytes.

Each **macro definition** has `macroId:u8, triggerMode:u8, loopIntervalMs:u16,
actionCount:u8, reserved:u8`, followed by `actionCount` seven-byte actions:
`actionType:u8, target[4], timestampMs:u16`. Action types are press (0) and
release (1). Trigger modes are press-once (0), immediate-loop (1), wait-loop (2)
and press-hold (3). The macro editor supports these definitions.

Each **trigger-zone section** starts with a presence byte. Zero ends the section;
one is followed by `count:u8` and `count` six-byte records: `start:u8, stop:u8,
target[4]`. The recovered limit is four zones per trigger.

Each **stick-zone section** also starts with a presence byte. When present,
it contains `angleMode:u8, count:u8` followed by **eight fixed seven-byte records**,
including padding for unused zones. Each record is `start:u8, stop:u8, direction:u8,
target[4]`. Count is at most eight. Angle modes are 4-way (0), 8-way (1) and
overlapping 4-way (2). Directions are up/down/left/right (0–3), then
up-left/up-right/down-left/down-right (4–7). Do not skip only `count * 7` bytes:
the reserved records still occupy space.

### Richer button mappings

`codecs.gpa6.profile.MappingConfig` exposes `activators(source, layer=0)` and
`set_activators(source, actions, layer=0)`. Each action has `type` from the seven
native activators above and a `target`. A target may be a gamepad-name shorthand
or a dictionary using the fields below. The codec preserves up to five actions,
including repeated types. On the two firmware versions above, the editors
limit each timed type and Toggle to one per source and layer because a
second target can be lost or the first left held.
`None` removes an override. `[]` stores an explicit zero-action
entry. `none` is gamepad target ID 255, distinct from removing an entry.

`layer_ids()` lists existing IDs; `ensure_layer(id)` appends an empty layer if
absent. Existing layers and extension order remain intact. New layer references
must resolve in this profile; macro references must resolve uniquely in the
selected layer. Macro definitions have a separate editor described below.

The shared `codecs.gpa6.actions` codec represents the following four-byte targets.
Wire IDs exceed the set of valid onboard outputs. In [1.10 loader tests](../research/vader5.md#onboard-inputs-and-outputs)
both Apex 6 Pro 9.0.8.6 and Vader 5 Pro 7.2.2.8 rejected gamepad outputs
14–21 and explicit zero-action overrides. Only Apex accepted gamepad
target 255 in bindings, macros and zones. Both rejected 255 for turbo.
For 1.10 the shared write checks enforce these limits and turbo intervals
of 1–6553 units of 10 ms. Keyboard usage 255 requires a nonzero modifier
mask. These checks also run after migration of older slots.
A successful RAM read-back can mask a failed load.

| Type | Wire kind | Fields after `type` |
|---|---:|---|
| `btn_gamepad` | 0 | `id`: button name/0–21, or `none`/255 |
| `btn_keyboard` | 1 | `key_id`: 0–255; optional `modifier`: 0–255 bitmask |
| `btn_mouse` | 2 | `mouse_id`: 0–4 |
| `btn_consumer` | 3 | `consumer_id`: 0–255, native consumer enum |
| `turbo_gamepad` | 10 | `button_id`; `turbo_interval_10ms`: 1–65535, little endian |
| `layer_hold`, `layer_toggle` | 20, 21 | `layer_id`: 0–3, existing layer |
| `macro` | 30 | `macro_id`: 0–255, existing macro in this layer |
| `simulate_mouse_move` | 40 | `delta_x`, `delta_y`: signed −128–127 |
| `simulate_mouse_wheel` | 41 | `delta_wheel`: signed −128–127 |
| `simulate_joystick_left`, `simulate_joystick_right` | 42, 43 | `axis_x`, `axis_y`: signed −128–127 |
| `simulate_linear_left`, `simulate_linear_right` | 44, 45 | `linear_value`: 0–255 |
| `simulate_moto` | 46 | `motor_value_left`, `motor_value_right`: 0–255 |

New trigger targets in the desktop start at 255, matching the recorder's
Press. Zero is an explicit position. With a button or stick zone active,
zero suppressed a partial trigger pull in replay on both Vader 7.2.2.8
and Pro 9.0.8.6. A value of 255 produced full scale on both engines.

Unused target bytes are retained when editing the same target kind. Entry
reserved bytes, unknown unselected activators/targets, other layers, macros,
zones, curves and names are preserved byte for byte. Reads expose unknown target
bytes; typed writes refuse unknown types/fields and out-of-range values. Setters
validate the complete edit before mutating the profile object. This API extends
the existing Apex 6 profile object; it is not a legacy key-table/Qt adapter.
Writes go through `drivers.apex_profiles.edit_ram`, which verifies the selected
controller, active slot and resulting bytes. The legacy `map` command remains a simple replacement.

`tests/fixtures/apex6-activators.json` contains 56 independent complete before/after
XMUL bodies from the pinned current vendor encoder, covering both versions,
all seven activators, the target kinds, repeated activators, insertion, removal,
empty entries and layer creation. The fixture records the encoder SHA-256 and
minimal harness adaptation. Production tests use only those output facts; no
vendor implementation is checked in. Focused tests also cover
preservation, invalid references, atomic failure, CLI opt-in and fake-pad
write, save and restoration. See `tests/test_apex6_activators.py`.

On the user's SKU 150 / firmware 9.0.6.8, seven bounded cases passed exact
write/read-back and restoration: timed actions, pulses, toggle, simultaneous
simple actions, layer hold, layer toggle, and a keyboard/mouse/turbo/no-button
combination. Every case restored the active slot and all four RAM blocks to the
fresh baseline. This establishes storage acceptance, not all target effects.
The first attempt timed out on a read-only A1 query before writing; original
bytes were verified unchanged. A bounded retry of that harness query allowed
the complete run. Evidence: `work/apex6-activators-20261107/readback-2/`.

Six guided physical phases then passed on the same controller, with M1 (the
upper-right rear paddle) as the activator source and A as the Shift-layer probe:

| Phase | Observed evdev output |
|---|---|
| Timed actions | Single tap → A, long hold → B, double tap → X, with 700/350 ms configured thresholds |
| Press/release pulses | Three X/Y pairs on press/release; measured pulse lengths 20–21 ms |
| Toggle | B remained held between taps; the next tap released it, twice |
| Multiple simple actions | Three holds produced B and X press/release events at identical timestamps |
| Hold Shift | A, A before; X, X while holding M1; A, A after release |
| Toggle Shift | A, A before; X, X after the first M1 tap; A, A after the second |

The tested Shift binding exists only in layer 0; layer 1 contains the A-to-X
override. No duplicate M1 binding was needed to release/toggle back in these
tests. The round verifies these concrete configurations, not timing boundary
accuracy, interactions between all activator combinations or all three Shift
layers. Keyboard/mouse, consumer, turbo, macro, analog and motor target effects
were not physically tested in this round. Every phase restored all four RAM
blocks and the active slot byte for byte. Final cleanup passed and the process
exited 0, releasing the HID claim and evdev reader. Evidence and event sequences:
`work/apex6-activators-20261107/physical/results.json` and per-phase logs.

Trigger zones and stick zones use the same target records. Their editor is
described below. The desktop Sticks and Triggers pages edit these zones.
Dedicated WASD/mouse presets remain separate work.

### Trigger and stick action-zone editor

`MappingConfig.trigger_zones(side, layer=0)` returns active zones as
`{start, stop, target}` records, or `[]` when absent.
`set_trigger_zones(side, zones, layer=0)` replaces up to four zones; `[]` removes
the whole selected section. Each target uses the shared `codecs.gpa6.actions` codec.

`stick_zones(side, layer=0)` returns `{angle_mode, zones}`, or `None` when absent.
Stick zone records add `dir` to the trigger fields. `set_stick_zones(side,
zones=None, angle_mode=None, layer=0)` replaces up to eight zones and/or changes
the section's angle mode. `zones=None` preserves records; `zones=[]` removes
the section. Omitted angle mode preserves the existing value or defaults to
`4way` for a new section. Mode-only edits need an existing section and change
only the mode byte, preserving even unknown directions/targets.

Accepted angle modes are `4way`, `8way`, `4way_overlap`; directions are up,
down, left, right, up_left, up_right, down_left and down_right. Endpoints are
integers in 0–255. XMUL 1.8 and 1.9 accept start ≤ stop. [XMUL 1.10](#xmul-110-on-pro-firmware-9086)
requires start < stop and rejects Shift targets in zones. Overlaps, repeated directions and the
caller's ordering are retained rather than sorted or merged. This does not
establish firmware behavior at equal boundaries or every overlapping combination.
Zone targets have no separate button activator byte. Target layer/macro reference
checks are shared with button bindings; references must already exist.

On [Vader 7.2.2.8 and Pro SKU 150 on 9.0.8.6](../research/vader5.md#analog-zone-playback),
the loader accepts some zones that stick or never activate. New desktop
and CLI edits require starts of 6–250 on triggers with the default response
and 0–250 on sticks. Vader also allows starts of 0–5 when the trigger
can enter from above and the resting output clears the upper edge.
Diagonal directions require `8way`. The codec retains stored records,
and diagnostics report playback warnings separately from loader failures.

Setters update only the selected control/side/layer section and validate before
mutating the object. Stick sections always occupy eight records when present.
Shrinking the active count preserves the former active records as inactive
padding; new sections initialize padding to zero. Replacing targets of the same
kind retains their reserved bytes. Clearing a section intentionally removes its
padding. Untouched sources, layers, macros, curves, metadata and unknown TLVs
remain byte-exact. On XMUL 1.8 and 1.9, reads expose unknown directions and
targets without rewriting them. XMUL 1.10 rejects unknown directions and
target kinds in active zones during layout validation. Typed replacement
refuses unsupported values. `describe()` includes
both sides' zones for each layer, and the CLI `profile` output shows them.

CLI commands are `trigger-zones SIDE` and `stick-zones SIDE`. A trigger takes
repeated `--zone START STOP TARGET`; a stick adds the leading `DIR` argument
and optional `--mode`. `--clear` removes the selected section. Both support
`--layer` and `--save`, read without opt-in, and require `--experimental` for
writes. The driver verifies each RAM 5 write.
The editor does not synthesize response-curve changes or WASD/mouse presets.

`tests/fixtures/apex6-zones.json` records 88 complete before/after bodies from
independent execution of the pinned vendor encoder: both XMUL versions, both
sides, layers 0/1, trigger capacity, all stick modes, eight directions, insertion,
replacement, clearing and mode-only edits. Source SHA-256 and harness adaptations
are recorded in the fixture. No vendor code is checked in. Focused tests
also cover unused/reserved bytes, resizing, unknown target/direction
preservation, overlapping ranges, bad inputs, reference checks, CLI opt-in and
writing, saving, power cycling and restoring on a fake pad.

See `tests/test_apex6_zones.py` for the software checks.

[Hardware results for action zones](../research/apex6.md#action-zones)

### XMUL extension tail

After all layers, optional records use `type:u8, length:u8, value[length]`.
The terminator is `ff 00`. The reader accepts a missing tail on XMUL 1.8
and 1.9. The vendor’s 1.8 encoder omits it when no extensions are present.
XMUL 1.10 requires the terminator. Once a tail is present, this
editor requires a complete terminator and no trailing bytes. Unknown TLV types
are preserved if structurally valid.

| Type | Value length | Recovered meaning |
|---|---|---|
| 1, 2 | 12 | Left/right stick curve plus flags |
| 3, 4 | 11 | Left/right trigger curve |
| 5 | 24 | Gyroscope configuration |
| 6, 7 | 12 | Left/right trigger vibration curve, prefixed by a byte |
| 8, 9 | 12 | Left/right grip vibration flags and curve |
| 32 | Variable | v1.9 and v1.10 profile and macro names |
| 33 | 18 | v1.10 dual-axis tilt to stick |
| 34 | 11 | v1.10 stick to mouse |
| 35 | 3 | v1.10 native output overrides for a layer’s zones |
| 255 | 0 | End |

The common 11-byte curve is `startX, startY, endX, endY, midpointCount,
midpoint1X, midpoint1Y, midpoint2X, midpoint2Y, reserved[2]`, all bytes, with at
most two midpoints. Stick flags follow the curve: invert-X bit 0, invert-Y bit 1,
round bit 2. Grip vibration flags precede the curve, with enabled at bit 0.
These layouts are vendor-derived. The response editor decodes and edits types
1–4; it preserves the other types and all unrelated bytes.

Type 32 contains `nameLength:u8, UTF8Name[nameLength], namedMacroCount:u8`,
then records `layerId:u8, macroId:u8, nameLength:u8, UTF8Name[nameLength]`.
The whole value must fit the one-byte TLV length. v1.8 has no such name metadata.

### XMUL 1.10 on Pro firmware 9.0.8.6

On SKU 150 the reported format triplet changed from `22/19/10` to
`25/110/10`. All four slots retained their original XMUL 1.9 bytes. A
receiver test with SI 0.1.1.3 wrote and read an XMUL 1.10 timing change,
changed global sleep from 15 to 16, then restored both raw blocks. The
final global, mapping, motor and lighting bytes and slot checksums matched
the originals. A separate set of 24 receiver reads completed without a timeout.

[Desktop replay](../development/testing.md#desktop-jobs-on-firmware)
tested both stored layouts on the same 9.0.8.6 image using base and Pro
board flags. The advertised protocol controls new mapping features. The
stored layout describes the bytes of each individual slot. Both models
can keep an unchanged 1.9 mapping when saving other settings.

Types 33 and 34 each carry a nine-byte curve with start X/Y, end X/Y, midpoint
count and two X/Y slots. Tilt also carries two accelerometer axis selectors,
the output stick, two inversion bits and up to two button/mode pairs. A slot
count of 255 leaves activation unspecified. Zero explicitly stores an empty
list. On emulated Vader 7.2.2.8 and Pro 9.0.8.6, count 255 activated tilt
continuously and zero produced no movement. New tilt mappings start at 255.
Stick mouse carries a source stick and a native-output suppression bit.
Type 35 carries a layer ID, presence mask and suppression mask. Bits 0 to 3
select left trigger, right trigger, left stick and right stick. A present,
clear suppression bit explicitly keeps native output. An absent bit uses the
firmware default.

The 1.10 encoder requires consecutive layer IDs. Migration preserves Shift IDs
by inserting any missing empty layers. Macro names and step records keep
their existing layout. The 1.10 layout validator accepts up to **16 unique
macro IDs per layer**, with up to 32 timestamp-ordered actions per macro.
OpenFlydigi follows the [editor limit](#macro-editor) of **10 definitions
per layer** when adding macros. Zone intervals require
`start < stop`, macro targets must exist in the same layer and zone turbo
intervals are limited to 1–6553 units of 10 ms. OpenFlydigi rejects
`layer_hold` and `layer_toggle` (kinds 20 and 21) in active stick and trigger
zones, including during conversion. Both remain valid button targets.
Migration also rejects 1.9 extensions using the newly assigned types 33–35.
Flydigi refuses to migrate
trigger zone thresholds through a non-identity response curve on that trigger.

The synthetic profiles in `tests/fixtures/apex6-mapping-110.json` came from the
Flydigi web encoder. They cover empty and two-button tilt activation, inversion,
two-point response curves, both stick choices and native output flags. The GUI
and CLI tests exercise these settings against a simulated controller.
[Flydigi encoder](https://space_station.flydigi.com/assets/vendor-gpa6-codec-D1Sn7-uz.js)

Hardware checks on the same Pro captured receiver gamepad events and relative
mouse reports from its mouse HID interface. Each mapping was applied to slot 1,
read back as XMUL 1.10, and then rolled back to the original XMUL 1.9 bytes.

| Physical gesture | Result |
|---|---|
| Tilt the controller with both sticks untouched | With LB released, left-stick X stayed between −89 and +121. Holding LB while tilting drove X from −32768 to +32767. Releasing LB returned X to center. |
| Sweep the right stick with stick-to-mouse enabled | The receiver sent mouse movement in both directions on both axes. With native output enabled, both gamepad axes reached full travel. With suppression enabled, both held their initial near-center values while mouse movement continued. |
| Pull LT through a base-layer zone mapped to B | With native output enabled, LT reached 255 and B pressed and released. With suppression enabled, LT stayed at zero and the receiver reported two B presses and releases. |

Six-second captures with the right stick centered measured the following
relative mouse output. Counts come directly from the receiver's mouse HID
report, before desktop pointer acceleration.

| Mouse curve start | Original location, net X/Y | About 1 m farther from the laptop, net X/Y |
|---|---|---|
| (0, 0) | +7 / −2 | +6 / +1 |
| (24, 0) | No movement reports | No movement reports |
| (2, 0) | Untested | No movement reports |

With the zero-deadzone curve, mean right-stick X/Y was (+6.0, −7.4) in the
original location and (+6.7, −7.6) after moving the controller, on axes spanning
−32768 to +32767. The relocation produced little change in the resting offset.
With the smaller (2, 0) deadzone, a deliberate right-stick circle still generated
mouse movement on both axes. The last nonzero mouse report was 0.71 seconds
before the user’s completion button press.
Local captures and profile comparisons are under
`work/apex6-mapping-hardware-20261203-022706/`.

### Gyro configuration

The gyro backend/CLI reuses `MappingConfig.motion`, `set_motion`,
`motion_curve` and `set_motion_curve`. Target and activation IDs follow the
legacy facade, but serialization remains entirely GPA6. Native activation
hold/toggle bytes are 0/1; legacy hold/click constants are 1/0. `keys` exposes
the first two native activation buttons, with LT/RT using IDs 22/23. The full
four-slot view is available in `activation_slots`; mixed activation types return
`enable_type=None`. These settings apply across the profile, not per Shift layer.
The Apex 5 sensitivity/deadzone/use-mode fields have no direct native equivalents
and are not exposed. The desktop Gyro page uses the native motion and curve methods.

The web controls are off/left stick/right stick/mouse, hold/toggle, primary and
optional secondary button, two inversion flags, a response curve with at most
two midpoints, and mouse window radius. Curves use the same absolute 0..255
`start`, `end`, `points` representation as other native response editors. Radius
uses 0..255 (the web presents a rounded percentage). Space Station web
5.0.3.10 also offers Roll for horizontal right-stick motion. OpenFlydigi
preserves that setting. The editor does not expose arbitrary axis routing,
always-on activation or four-button editing.

XMUL TLV 5 has 24 payload bytes: an 11-byte curve, inversion flags, target,
four activation/button pairs, X/Y axis routing and mouse window radius. Both
current curve-first and older prefix-first layouts are recognized, in the same
order as the vendor decoder, and edits retain their original ordering. Duplicate,
wrong-length or unrecognized gyro records refuse gyro edits; unrelated editors
preserve them and the profile report marks a gyro decode error. Unknown TLVs,
reserved flags/curve bytes, inactive midpoint bytes and all other layers
and sections remain byte-exact. Activation edits can affect all four slots.
An absent extension has the web
editor's off/A-hold defaults and is created only when values change.

Selecting a different enabled target uses the web's first-use default curve:
stick `(0,0)..(145,255)` or mouse `(0,0)..(255,51)`. Selecting off or the same
target preserves the curve and axes. Switching to another enabled target sets
`imu_x`/`imu_y`, except that the right stick retains horizontal Roll
(`imu_z`/`imu_y`) when configured. The web's per-profile, per-target remembered
curves live in a separate host cache; this CLI does not implement that library.
Use explicit curve options to select a custom curve in the same transaction.
Keys-only changes preserve native slots 3/4; changing activation type applies
to every active slot, matching the web control.

`tools/flydigi-apex6 gyro` reads without opt-in. Target/activation/key, curve,
inversion, radius and save edits require `--experimental` and use the existing
controller, slot, fingerprint and readback checks. A composed
CLI edit validates its full candidate before a write. `--save` explicitly saves;
omitting it is not a temporary-preview guarantee on the tested firmware.

Independent evidence was refreshed from the official web assets on 2026-11-08.
`tools/gen-apex6-gyro-fixtures` pins the codec, contract, gyro page, router and
mode-switch hook by SHA-256. It executes the vendor encoder and mode-switch
function without importing the Python implementation. The 104 complete-profile
fixtures cover both XMUL versions, all target transitions, all 24 activation
buttons, hold/toggle and secondary activation, inversion, radius boundaries,
curves and absent-extension insertion. Focused tests also cover Roll, atomic
refusal, lossless preservation, prefix-first records, CLI composition and save. See `tests/test_apex6_gyro.py` and
`tests/test_apex6_gyro_gui.py`.

Six hardware storage cases passed on the same Pro 9.0.6.8: right-hold,
left-toggle with secondary button, LT/RT activation, mouse radius, custom curve
plus inversion, and disable/clear-secondary. Every completed case restored the
original active slot and all four RAM blocks exactly. An A1 timeout before
commit interrupted the third case; abort/cleanup verified the baseline, and
only the four unfinished cases resumed after an independent baseline check.
Evidence: `work/apex6-gyro-20261108/readback/` and `readback-2/`.
Guided physical acceptance completed eight held-state phases across two
sessions, both exiting 0. Every phase, both final snapshots and both cleanup
snapshots matched the same original slot and all four RAM blocks. No test
process or temporary setting remains active. Raw evdev evidence and summaries
are in `work/apex6-gyro-20261108/physical/`, `physical-2/` and
`physical-results.json`.

| Check | Observation |
|---|---|
| Right stick, M4 hold | Full-travel output while held; inactive peak 121/32768 outside 150-ms transition windows |
| Right stick, M4 toggle | Three on/off pairs; output continues after activation release, inactive peak 201/32768 |
| Left stick, M4 hold | Selected left axes respond, right axes remain near center; focused repeat inactive peak 137/32768 and active peak 20831/32768 |
| LT and RT activation | Each trigger separately activates right-stick output; both release to near-center final state |
| Direction inversion | First rightward yaw reverses horizontal output; both upward-tilt trials reverse vertical output |
| Zero-output curve | With M4 held and pad moving, right-stick peak remains 121/32768, compared with full travel under the normal curve |

The initial left-hold recording included a brief 9034/32768 excursion after
release. It did not recur during the focused repeat with fingers kept clear of
the stick caps; its cause is unconfirmed. The trigger recording included one
brief 2729/32768 inactive excursion about thirteen seconds before the first
trigger pull; its cause is likewise unconfirmed. The second horizontal inversion
trial contained mixed motion, so only the first is clear directional evidence;
both vertical trials were clear. These are human movement checks, not calibrated
response measurements. Mouse output/window-radius behavior and precise nonlinear
curve shapes have storage verification only. No firmware workaround was added
for ambiguous observations.

### Macro editor

OpenFlydigi's `codecs.gpa6.macros.LIMITS` follows the captured
[web editor](https://space_station.flydigi.com/assets/MacroPage-BQP-6oDL.js)
contract. The editor allows **10 definitions per layer** and **32 actions
per definition**, with repeat intervals of 0–10,000 ms. Absolute timestamps
are unsigned 16-bit milliseconds. The [XMUL 1.10](#xmul-110-on-pro-firmware-9086)
layout can represent up to 16 definitions per layer. Neither limit
establishes physical firmware capacity.

`codecs.gpa6.profile.MappingConfig` adds `macros(layer=0)`, `macro(macro_id, layer=0)`,
`set_macro(macro_id, steps=None, macro_type=None, interval=None, name=None,
layer=0)`, `set_macros(definitions, layer=0)` and `clear_macro(macro_id, layer=0)`.
The layer arguments are keyword-only. `macro_limits` reuses `domain.controls.MacroLimits`
with native values; its step limit is per macro, not the shared Apex 5 budget.
All setters are atomic. `None` preserves a field; empty steps clear the body,
and an empty name removes that name. New definitions default to an empty
press-once macro with interval zero. Read/copy/no-op operations preserve the
original envelope and bytes.

Definitions use `macro_id`, `type`, `interval`, `name`, `steps`. `type` is one
of the four native strings, **not** the legacy numeric macro enum:
`press_once`, `press_loop_immediate`, `press_loop_wait`, `press_hold`.
Bindings refer to definitions in the selected layer. The desktop uses
`Gpa6MacrosModel` in `gui/models/gpa6_macros.py` to edit drafts by layer
and macro ID. Legacy profiles identify macros by key.

Steps reuse the existing recorder's relative `delay` and `event` conventions:
`domain.controls.MACRO_PRESS == 1`, `MACRO_RELEASE == 0`. The wire values are the reverse
and are translated explicitly. A step carries either `key` or native `target`.
Gamepad keys, keyboard/modifiers, mouse buttons, consumer actions, trigger
values and stick vectors use the shared four-byte action codec. Recorder
`select`/`thl`/`thr` map to back/LS/RS, and LT/RT become linear targets.
Home has no supported target in the recovered codec and is refused. Macro,
layer, turbo and motor targets are not offered as macro steps merely because
the shared wire codec can encode them.

New and edited timelines reject negative or fractional delays, duration
overflow and releases without preceding presses. Normally each target needs
a release before another press. Sticks may change direction while held and
return to center with a centered step. Hold excludes sticks. Its outputs
stay active until their individual Release steps or the end of activation.
Space Station removes releases when converting to Hold, but its Add action
editor accepts matching releases in Hold. OpenFlydigi preserves the supplied
steps on mode changes. Empty definitions are valid.

Space Station web 5.0.3.10 can save a recording at the 32-event limit
mid-chord, before the final releases, or with repeated presses in Hold
mode. OpenFlydigi accepts both cases for full-length controller recordings.
On Vader 7.2.2.8 and Pro 9.0.8.6, playback warnings explain that presses at
the final timestamp can disappear and repeated Hold presses can merge.
These warnings allow copying, editing and saving. The Vader reader checks
the stored mode, events, times and outputs independently of pairing.
Backups and unrelated edits retain the original timeline.

Untouched definitions, layers, zones, extension TLVs, header bytes and reserved
target bytes are preserved. Names patch only the selected v1.9 or v1.10 metadata record,
retaining the profile title and other raw names. Ambiguous IDs/names and malformed
selected metadata are refused. Unknown stored modes/events/targets remain
readable; name/interval-only edits preserve their body. `set_macros` can retain
unchanged opaque definitions. Names on v1.8 are explicitly refused rather than
discarded. The total metadata payload must fit one byte; oversized UTF-8 names
are refused without truncation or a partial edit.

Deletion removes only the selected definition and matching same-layer button
activators and trigger/stick zones. Remaining actions keep their raw bytes;
empty mapping entries are removed. Other layers with the same macro ID remain
intact. A pre-existing nested reference from another macro causes refusal.
This avoids dangling stick-zone references too; the examined web removal helper
only cleaned button and trigger-zone references.

`tools/flydigi-apex6` exposes `macros` and `macro ID`, repeated `--step`, a
shared-format `--steps-file`, `--mode`, `--interval`, `--name`, `--empty`,
`--copy-from`, `--clear`, `--bind`, `--layer` and `--save`. Creation plus binding
is one `drivers.apex_profiles.edit_ram` transaction with controller and slot
checks and full readback. Writes require `--experimental`. A4 persistence
rules are unchanged. No legacy write path or GUI allowlist was widened.

`tools/gen-apex6-macro-fixtures` executes pinned vendor code offline, without
importing the Python implementation. `tests/fixtures/apex6-macros.json` contains
43 complete-profile comparisons across v1.8/v1.9, both layers, all four modes,
all supported target kinds, timestamps, names, insertion, edits and deletion.
It also captures the web's sequence validator results and editor limits.
Focused tests cover these plus reserved/unknown bytes, duplicate and
malformed data, atomic failures, binding cleanup, recorder compatibility,
guarded writes and CLI opt-in.

[Hardware results for macro playback](../research/apex6.md#macro-playback)

### Stick and trigger response editor

`codecs.gpa6.profile.MappingConfig` wraps an XMUL blob with the existing profile
conventions: `blob`, `cfg_id`, `copy()`, `stick(side)`, `set_stick(side, ...)`,
`trigger_curve(side)` and `set_trigger_curve(side, ...)`. It is an independent
codec, not a subclass of the legacy flat-profile codec. Use the existing
`drivers.apex_profiles.edit_ram(ctrl, 5, transform, ...)` transaction to apply it. The
legacy device allowlist and legacy write functions remain unchanged.

The shared stick facade uses 0–100 percent deadzones, existing curve preset IDs
and 0–127 relative control points, so the current stick-model controls can be
reused. Moving a deadzone rescales existing midpoint input positions into the
new window and preserves their outputs. A single deadzone change is clamped
against the other boundary; explicitly setting both beyond 100 percent is
refused. Inversion and circular output only change their respective flag bits.
Choosing a preset resets the endpoints and curve shape, retaining the flags.
XMUL has no stored preset ID: the returned `type` is inferred from the geometry,
and choosing Custom alone keeps the current bytes and inferred type.

For exact Apex 6 coordinates, `response_curve(control, side)` returns
`{"start": (x, y), "end": (x, y), "points": [(x, y), ...]}` on a 0–255 scale.
`set_response_curve` accepts these fields as keyword arguments; `None` preserves
a field and `points=[]` clears active midpoints. Zero to two midpoints are
supported. Input coordinates must be ordered within the endpoints; equal input
coordinates are permitted for step responses, and output need not be monotonic.
The native curve is also included in `stick()`/`trigger_curve()` under `curve`.
The stick's nine-value `bank` is an interpolated UI preview on the existing
50–150 display scale (`bank_is_preview=True`), not a stored firmware sample bank
or measured response. The desktop Sticks and Triggers pages plot the stored
native points as a preview.

`set_trigger_curve(zero=..., end=...)` uses the existing 0–255 travel-window
convention and produces a linear response when the window changes.
`mirror_points=False` keeps the native output endpoints and midpoints, refusing
points stranded outside the new input window. Use `set_response_curve` for
explicit nonlinear edits. Supplying unchanged window bounds preserves the
existing curve exactly.

Missing extensions read as a full-range linear curve (round output for an absent
stick extension), following the vendor editor's defaults, with `present=False`.
Reads, copies and empty setters never create extensions. Actual edits can add a
TLV and terminator, including in v1.8 profiles with no tail. Existing reserved
bytes, unknown flag bits, unused midpoint slots, unknown TLVs and every other
layer/section retain their exact bytes. Duplicate selected TLVs, unsupported
lengths and invalid midpoint counts are refused for that response control;
inspection reports its decode error without preventing unrelated button edits.

The implementation has 24 independent before/after cases from the pinned vendor
encoder in `tests/fixtures/apex6-config.json`: v1.8/v1.9, both controls, both sides
and zero/one/two midpoints. `tests/test_apex6_response.py` also checks complex
layer preservation, reserved bytes, UI facade units, malformed data, CLI gating,
verified transactions and exact restoration with the fake pad. The Qt model suite also exercises existing `StickModel` controls and the
travel properties of `TriggerModel` over this facade. The native desktop
adapter handles editing and writes through the GPA6 profile package.

[Hardware results for response curves](../research/apex6.md#response-curves)

### Lighting: RAM 4, LGHT v2

Command 7's LED protocol version (observed 10) is separate from the LGHT
body's version field (2), just as the mapping protocol and body versions differ.

| Body offset | Size | Meaning |
|---|---|---|
| 0 | 4 | ASCII `LGHT` |
| 4 | 2 | Version `u16`, exactly 2 |
| 6 | 4 | Payload length `L:u32` |
| 10 | 2 | Sum of bytes 0–9, modulo 65536 |
| 12 | L | Mode/configuration payload |
| 12 + L | 2 | Sum of the payload bytes, modulo 65536 |

Total bare-body size is `14 + L`. The payload begins with a mode byte:

| Mode | Meaning | Bytes after the mode, before optional vibration flag |
|---|---|---|
| 0 | Off | None |
| 1 | Solid | `R, G, B, brightness` |
| 2 | Breathing | `brightness, speed, colorCount`, then RGB triples |
| 3 | Gradient | `brightness, speed, colorCount`, then RGB triples |
| 4 | Streaming | `brightness, speed` |
| 5 | Default | `brightness, speed` |

An optional final byte is the vibration flag (0/1); absent means false.
The encoder emits it explicitly. RGB channels are 0–255; the editor accepts
brightness/speed 0–100 and one to eight colors for modes 2/3. Other trailing
bytes or unknown modes are refused for editing. Full encoded outputs for all
six modes, with both vibration states, are compared with independent vendor
fixtures in `tests/fixtures/apex6-config.json`.
