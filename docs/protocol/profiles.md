# The 840-byte profile blob

This reference covers Apex 5 and [legacy Vader 5 Pro](#vader-5-pro-firmware-boundary)
mapping profiles. For Apex 6,
see [XMUL](gpa6.md#configuration-format-reference). Offsets come
from Space Station 4.2.0.9's `MappingConfigParser` and struct names from
`data.model.config/`. The decompiled sources are excluded from the repository.
Byte ranges are half-open unless specified. For example, `109..123` covers
bytes 109 through 122. The [legacy codec](../../flydigi/codecs/legacy/profile.py) preserves uninterpreted bytes.

## Reading, editing and backups

**Reading a slot activates it.** On Apex 5, even an interrupted profile read
can switch slots. `tools/flydigi-mapping list` uses the shared
[browsing operation](../../flydigi/application/legacy_profiles.py) to read
each slot and attempt to restore the previous bank, slot and effects.
On legacy Vader 5 Pro switching slots can discard unsaved changes.
`show`, `backup` and `macros` leave the requested slot active and replay its
stored trigger effects on capable pads.

| Interface | v3.1 backup | v3.2 backup |
|---|---|---|
| CLI `backup` | 840-byte profile | 840-byte profile only, with a warning that the separate recordings are omitted. |
| CLI `backup --packed` | 840-byte inline profile on Apex 5 | Same packed bytes as the desktop backup. |
| CLI `restore` | 840-byte profile | Bare input keeps the current macro store. Packed input replaces it after confirmation. |
| Desktop `legacy.pack_config` | 840-byte profile | 2,500 bytes on Vader 5 Pro 7.1.5.4, including the 1,660-byte macro transfer. Older 2,460-byte files are accepted. A bare v3.2 import requires a choice between keeping the current macros and clearing them. |

Both interfaces [check the backup](../../flydigi/application/legacy_import.py)
against the target slot’s protocol version. The 840-byte length alone cannot
distinguish v3.1 from v3.2. The destination supplies the slot tag, separate
store version and any extra transfer padding. Both interfaces can extend an
81-packet store for an 83-packet target if its recordings fit the firmware’s
playback limits. Neither truncates an 83-packet store for a smaller target.

The CLI shows the controller UID, exact slot and a summary of both sets
of recordings before a packed restore. Type `replace` to approve the entire
incoming store, including an empty one. The CLI checks the file again after
the prompt. For automation, `--replace-macros` grants the same approval
up front. The flag requires a separate store in the file. `--save` requests
a flash commit independently. Both paths recheck identity, bank and
working bytes, including lighting on Save.

A Vader v3.1 slot can have [unattached recordings](#checking-an-empty-macros-page).
The CLI warns for raw operations and refuses `backup --packed` on these
slots. Neither format combines an inline page with a separate store.

For a bare v3.2 import, the [desktop choice](../guides/controllers.md#vader-5-pro)
uses the selected slot’s last verified store. The app checks the file again
when you choose and stages the result in the editor. Apply verifies the
controller’s current profile and macro contents before sending changes.

Use `tools/flydigi-mapping --help` for command syntax. The global
`--profiles N` defaults to four. Commands cover inspection (`list`, `show`),
mapping (`set`, `clear`, `gyro`), profiles (`rename`, `apply`, `reset`,
`reset-all`, `to-switch`, `backup`, `restore`) and macros (`macros`,
`macro-record`, `macro-set`, `macro-clear`). Edit stick and trigger curves
on the desktop Sticks and Triggers pages (`gui/models/profile.py`).

Run `python3 tests/test_mapping.py` and `python3 tests/test_macros.py` without
hardware. The bench probes `tools/joystick-curve-probe`,
`tools/trigger-stroke-probe` and `tools/stick-feel` write to the active
profile. They attempt to restore the original on exit and omit `save_config`.

## Blob layout

Mapping profile, 840 bytes (42 packets of 20), protocol v3.1:

```
0..2 version   2 package count   3..13 legacy LED   13..109 key table (32 x 3)
109..123 joystick curves      123..137 trigger travel curves
137..145 motion               145..154 grip vibration (master + 2 x 4)
154..183 trigger motors       183..185 wheel
185..225 force trigger (2 x 20)   225..227 data version   230..768 macros (J6)
770..790 title UTF-16LE       790..840 joystick extra, macro cycle, motion curve
```

**Do not size the blob from byte 2.** The Apex 5 factory blob and hardware read carry **77** at
offset 2 even though the profile is 840 bytes. Separately, `MappingConfigParser.ParseConfigToArray`
selects an allocation count of 84 for v3.1/v3.2 and 79 for v3.0 from `ProtoVersion & 0xF`. That
parser value is not the serialized byte and is not the NewXInput transfer count: NewXInput moves 20
bytes per packet and returns 42 packets for an 840-byte profile. The profile's known length or the
completed transfer determines its size.

Four ranges are unaccounted for and nothing here reads or writes them: **227..230**, between the data
version and the macro page; **768..770**, between the macro page and the title; and **814..820** and
**825..830**, either side of the macro cycle bytes in the tail block.

Lighting is a separate 380-byte config with its own command family (167/168/169); its layout and
measurements are in [docs/protocol/settings.md](settings.md). Its bytes **10..20** are a
deliberate 0xFF fill written by `RgbConfigParserV30.ParseConfigBeanToArray`, rather than merely
reserved.

## Factory defaults, read off the pad

The four untouched Apex 5 slots are identical except for byte 774, the digit in each factory title.
The data blocks listed below are byte-identical across all four.
`tests/fake_pad.py` takes the curve blocks and the macro page from these bytes rather than leaving
them at its `0xFF` fill, and cites this document for them.

```
109 joystick core   0   0  63  63 127 127 127   |   0   0  63  63 127 127 127
                    type zero p1x p1y p2x p2y end        (same, right stick)
123 trigger travel  0   0   0   0 255 255 255   |   0   0   0   0 255 255 255
137 motion          0  12   0   4  25  20   0   0
145 grip vibration  0 | 0  60 255  50 | 0  80 255  50
154 trigger motors  0 | 1 30 80 5 1 50 0 · 255 40 120 5 0 50 0 | (same, right)
183 wheel           0   0
185 force trigger   0   0  10  10 100   1 255  70   0   ? | 0 0 0 0 0 0 0 0 0 0
                    left side only; the mixed-border byte and the right side at 205..225 unknown
790 joy extra L     0 | 50 62 75 87 100 112 125 137 150 | 0 | 0
802 joy extra R     0 | 50 62 75 87 100 112 125 137 150 | 0 | 0
814 unclaimed       255 255 255 255 255 255
820 macro cycle       3   3   3   3   3          5 intervals, stored as ms/10
825 unclaimed       255 255 255 255 255
830 motion curve    0  63  63 127 127 127
836 padding         255 255 255 255
```

From those bytes:

  * **Sticks and triggers do not share a scale.** A stick's curve runs to **127**, a trigger's to
    **255**, so one "0-100%" slider mapped straight to bytes is half range on one of them. Both ship
    on the identity line — the stick's `p1`/`p2` at `63,63` and `127,127` with `end = 127`, the
    trigger's at `0,0` and `255,255` — so both are genuinely curve control points, and the factory
    setting of each is "no curve".
  * **The motion smoothing block at 830 is the joystick block minus its type byte**: `zero, p1.x,
    p1.y, p2.x, p2.y, end`, carrying the identical `0 63 63 127 127 127`.
  * **The trigger-motor gears are two 7-byte structs per side**, and their lead bytes differ: the
    first gear's `type` is **1**, the micro gear's **255**. Neither is an enable byte — the block's
    own switch at 154 is written 0 for on and **1** for off by `MappingConfigParser`, unlike the
    grip block at 145, which uses 0 and 0xFF, and
    `set_trigger_motor` writes 0xFF for off.
  * **The force-trigger bind is populated at rest**: `bind.Filter = 10, bind.Scale = 10,
    bind.Param = [100, 1, 255, 70, 0]` with `Type = 0` and `bind.Type = 0`.
  * **`joy extra`'s bank[9] is a preset curve, not a blank.** `50 62 75 87 100 112 125 137 150` is
    evenly spaced, i.e. the straight line — an output level biased by 50, with 50 silent, 100 half
    output and 150 full. `isRound = 0` is Rectangle.

## Key table, at offset 13

32 entries of 3 bytes, indexed by `ControllerKey` id: **target, turbo mode, turbo frequency**. The
target byte carries three sentinels — `TARGET_IDENTITY = 255` (the key does what the shell says),
`TARGET_MACRO = 32` (the key runs a macro), `TARGET_KEYBOARD = 254` (keyboard/mouse, or
multi-function) — and turbo modes are `TURBO_OFF/WHILE_HELD/TOGGLE = 0/1/2`.

**Onboard Turbo can keep the identity target and remember a rate while off.**
On Apex 5 firmware 7.0.4.5 over the receiver, B (id 5, offsets 28–30)
started at `ff 00 00`. With [Turbo button shortcuts](settings.md#turbo-button-shortcuts)
enabled, the first Turbo + B produced `ff 01 0f`. Holding B gave 48 presses
and 48 releases at 14.92 Hz on evdev. The second Turbo + B produced
`ff 00 0f` and a hold gave one press and one release. No other profile
bytes changed. [Issue #10](https://github.com/mkaliaha/openflydigi/issues/10)
shows the same 15 Hz editor symptom on Vader 5 Pro. Its raw bytes still
need confirmation.

`mapping()` reports the physical key for `ff` and an effective rate of zero
when the mode is off. Reading leaves the stored bytes intact. Host edits
with `set_mapping` use explicit target ids for Turbo and cap the rate at
255. A zero rate writes `[target, 0, 0]`, so `--turbo-toggle` alone has no effect.

On Apex 5 firmware 7.0.4.5, applying 10 Hz to B and editing it to 20 Hz
before the desktop handled the reply left `05 01 0a` on the pad and a
pending 20 Hz edit. A second Apply produced `05 01 14`. Both RAM reads
matched the submitted 840 bytes. Restoring the original profile also
matched byte for byte. This test checked stored rates without saving to flash.

The table takes effect as the packet lands, unlike the macro page beside it. M1–M6 are
remap *sources* only: they have no XInput id, so `APEX5_KEYS` is what may be remapped and
`XINPUT_TARGETS` is what a remap may point at.

## Sticks: dead zones, curves and circularity, at offset 109 (J1)

Two blocks hold a stick:

  * **offset 109**, 7 bytes per stick (left 109, right 116):
    `type, center, p1.x, p1.y, p2.x, p2.y, end`, on a **0..127** scale.
    `type` is `JoystickSensitivityType {Default=0, Quick=1, Slow=2, Custom=3}` — labelled
    Default / **Instant** / **Delay** / Custom in the UI. p1/p2 are the interior breakpoints of a
    four-node **polyline**, not Bezier controls; the editor draws three straight segments.
  * **offset 790**, 12 bytes per stick (left 790, right 802), `m_fdg_macro_joy_extra_v2_struct_t`:
    `type, bank[9], isRound, end` — the same curve resampled to nine evenly spaced points, plus
    `JoystickCircularityType {Rectangle=0, Circular=1}`. Bank values are **biased by 50**: 50 is no
    output, 150 is full, and a straight line is evenly spaced between them. The byte range is
    **0..150**, not 50..150 — the sampled output is clamped to −50..100 *before* the bias, so a 60%
    dead zone compiles to `[0, 0, 0, 0, 26, 56, 87, 118, 150]`, five bytes below 50.
    `set_joystick_shape` clamps each bank byte to 0..150.

**The pad plays the nine-point bank; nothing in the core block reaches it.** Measured with
`tools/joystick-curve-probe`, which writes a value that ought to silence the stick and watches evdev
to see whether it does. Five runs against a baseline (`--baseline`, `--flat-bank`, `--flat-core`,
`--custom-type`, `--raw-edge`; also `--raw-center`, `--circular`, `--side`, `--seconds`):

| what was written | stick output |
|---|---|
| nothing (baseline) | normal, 6778 deflections, reaches 100% |
| **bank at 790+1..9 flattened to all 50** | **completely silent** |
| core polyline at 109 flattened, **and type set to Custom** | normal, reaches 100% |
| `edge` byte at 801 = 236 | normal, reaches 100% |
| `edge` byte at 801 = 90 | normal, reaches 100% |
| `edge` byte at 801 = 100, a degenerate step | normal, reaches 100%, smooth from 2.3% |

**The pad does not apply the curve and then quietly renormalise it.** Command 3 reports stick
auto-calibration and the rebound algorithm both *enabled*, but renormalisation cannot be why the
core block looks inert: `--flat-core` sets the polyline to zero output across the whole range and
`edge = 100` collapses the end node onto the start node, and rescaling a constant zero gives zero
while rescaling a step gives a step — not the smooth sweep from 2.3% that both runs produced.
Nothing rescued the flat bank either.

So the core polyline, the type byte, `center` and `edge` are **the source form the bank is compiled
from**, not leftovers: the renderer builds a four-node polyline out of them and samples it. As with
the lighting config, the host computes and the pad plays. Space Station writes both blocks
unconditionally, so nothing in the app reveals which one the pad reads.

**Curve construction in `index-DM6mSbRo.js`.** Start at (0, 0) and end at
(100, 100). A positive center moves the start right by that amount. A negative
center raises it by the absolute value. A positive edge moves the end left,
and a negative edge lowers it. For each axis, map each interior coordinate
with `round(start + (end - start) × coordinate / 127)`. Join the four nodes
with straight segments. Sample at nine evenly spaced positions from 0 to 100,
round each result, clamp to −50…100 and add 50 to obtain the stored byte.

To locate the calculation in that build, look for `Ke` (node order),
`Xe` (interior coordinates) and `qe` (linear interpolation). The constants
are `Pe` = 127, `Ie` = 100, `ze` = 50, `V` = 9 and `ce` = −50.

The axes run from 0 to 100 percent. The signed `center` and `edge` values
use percentage points. The stored `p1` and `p2` coordinates run from 0 to 127.
The vertical mapping reduces to a plain `×100/127` whenever the start node sits at y=0 and the end node at
y=100, which is every curve this project writes because the negative half of `center`/`edge` is
refused. Its x never does: an interior point is always placed at `start.x + span × p.x/127`, the
same remap as Flydigi's `CalculatePoint`. Drop it and the nodes stop being ordered as soon as the
dead zone passes the first breakpoint — a `center` of 60 puts the start node at x=60 while `p1` sits
at x=49.6, the segment between them runs backwards, and the curve comes out at *full* output exactly
where it should be silent.

The sampler `ct(x, nodes, p1)` also handles boundary cases. It takes the remapped `p1`
as its third argument: it returns the end node's y for any x past the last node, treats an equal-x
pair as a step rather than lerping across a zero span, and skips the first segment when `p1.y` is 0.
`curves._along` reimplements the step and the extrapolation, and `stick_nodes` drops both interior
points when the two ends leave no span. A naive lerp reports full output across the whole travel for
a dead zone of 100.

`type` is only a preset picker for `p1`/`p2` — Default (64,64), Instant (64,96), Delay (64,32), all
with `p2 = (127,127)` — and any manual edit to a node forces it to Custom. Flydigi's Default point
is device-dependent: `defaultSensitivityPoint1` is `(15, 23)` on a k2 and `(64, 64)` on everything
else. Picking a preset also zeroes `center` and `edge` — their handler and `set_stick` both do it —
so "reset to Default" restores the whole factory shape. **`STICK_PRESETS` writes Default as (63,63),
not (64,64)**: 63 is what the pad ships with, so resetting reproduces a factory blob byte for byte.
The compiled bank is identical either way; only the stored polyline differs.

**`center` and `edge` are cross-clamped so `center + edge <= 100`.** They consume the same travel,
and a zero span turns the curve into a step. The field being set is the one that gives way, so
moving one slider never moves the other.

**A GUI must compute the bank.** Writing `center` moves a number, dirties the profile and changes
nothing the hand can feel. Whatever curve the UI offers has to be sampled into nine points at
x = 0, 12.5, … 100 as `clamp(trunc(output_percent), -50, 100) + 50`. **Truncate, do not round**:
that reproduces the factory bank `50 62 75 87 100 112 125 137 150` exactly, where Space Station's
`Math.round` (the `round` in the listing above is theirs) gives `50 63 75 88 …`.
`stick_bank()` truncates on purpose.

**`isRound` is the exception in the extra block, and it is firmware-side.** Circularity is a
two-dimensional property and the bank is a one-dimensional magnitude curve, so the bank *cannot*
express it and something in the pad has to. Rolling the stick around its rim and into all four
diagonal corners:

| `isRound` | furthest corner | per-axis |
|---|---|---|
| 0, Rectangle (factory) | magnitude **1.19** | 1.00, 1.00 |
| 1, Circular | magnitude **1.00** | 1.00, 1.00 |

Rectangle lets the diagonal run past the unit circle; Circular pins it to exactly 1.00, i.e. about
0.71 per axis. A game that tests each axis against a threshold — "run if |x| > 0.8" — sees 0.71 on
the diagonal and stops the character running diagonally while the stick is hard over, so Circular is
a trade-off rather than a neutral preference. A true square output region would put the diagonal at
**1.41**, but the stick's own gate is octagonal and never reaches it, so a probe must threshold
between 1.00 and 1.19 to separate the modes; 1.25 reports both as circular.

**Only the bank and `isRound` reach the firmware; the core polyline, type byte, `center`, and `edge`
do not.** The type byte is written into **both** blocks anyway, because the SDK regenerates the
extra block's copy from the core one on every write and a blob where they disagree is a state no
vendor tool produces.

Because evdev is event-driven, a silenced stick and an untouched one produce the same trace — no
events — so `joystick-curve-probe` starts on a button press and counts button events throughout the
window. Buttons are an input no stick curve can suppress, so zero axis events alongside live button
events is the proof.

Four traps in these two blocks:

  * **`center` is a sentinel as well as a number.** The firmware forces it to exactly **127** when
    the stick is mapped to keyboard, mouse or d-pad — so 127 means "this is not a stick", not "a
    dead zone of 127". `joystick_curve()` reports `is_stick` rather than handing a UI a number to
    draw. Space Station's renderer guards identically, zeroing anything over 100.
  * **`center` and `edge` are not dead zones — each is two controls in one byte, chosen by sign.**
    They position the curve's start and end nodes, and the sign says which *axis* the node slides
    along (`index-DM6mSbRo.js`: `r>0?c.x=r:c.y=-r, n>0?y.x=100-n:y.y=100+n`). Positive `center`
    moves the start node along x, so input below it produces nothing — a dead zone. Negative moves
    it up y, so the smallest input already produces `-center`: Space Station labels that end of the
    slider **"Offset"**, and it exists to cancel a *game's* dead zone rather than add one. Likewise
    positive `edge` is an outer dead zone; negative lowers the end node so full travel only reaches
    `100+edge`, an output ceiling. The two locale keys behind the one slider are literally
    `"deadzone": "Dead zone"` and `"compensastion": "Offset"` (their typo).

    So there is no negative dead zone. **Only the positive half is written**, because the SDK's
    `MappingConfigParser` reader folds a byte over 127 to `127 - byte` while every one of its
    writers emits a plain two's-complement cast: −20 is written as
    236 and reads back as −109. Positive values encode identically under both readings, so
    `set_joystick_curve` accepts 0..100 and raises on the rest rather than picking one of two
    incompatible encodings. Neither byte reaches the firmware, so the encoding decides only what
    Space Station displays for a profile written here.
  * **Core `end` is not the UI's "Edge" and is left read-only.** Edge writes the *extra* block's
    trailing byte, a different protobuf field. Nothing in Flydigi's application ever assigns core
    `end`, and their reader corrupts it above 127. The pad ships with 127 there.
  * **The bank must be exactly nine.** Flydigi's writer loops over however many points it is given
    with no bound, so a tenth lands on `isRound`, an eleventh on `edge`, and a thirteenth starts
    overwriting the other stick. `set_joystick_shape` refuses instead.

`tools/stick-feel` (`--dead-zone`, `--side`, `--seconds`) applies a curve and drives the grip motors
from the stick's own evdev output, so the buzz is the reading. At the default 60% dead zone the
bottom of the travel went audibly, tangibly silent before the rumble came in. A felt dead zone reads
smaller than the figure written, for two reasons: in Rectangle mode a traced circle pokes over a
magnitude threshold at the 45° points where a straight push at the same radius does not, an artefact
of deriving magnitude as `sqrt(x²+y²)`; and the threshold is in the output domain, where sticks
saturate electrically before the mechanical stop, so 60% of range arrives before 60% of the throw.

Measuring the threshold numerically needs the raw stick position to compare the curved output
against, and xpad only ever shows the curved one. The vendor input stream carries the sticks
alongside the IMU — `motion.STICK_OFFSETS = (4, 6, 8, 10)`, four signed 16-bit little-endian axes,
left X/Y then right X/Y, `00 80` = −32768 and `ff 7f` = +32767 — though `motion.parse` still returns
only gyro and accel. Whether those axes are the pad's raw position or the curved output is untested,
and that is what a numeric dead-zone measurement needs.

The GUI offers the presets and the resulting bank, on `SticksPage.qml` over `StickModel` in
`gui/models/profile.py`: a 25% dead zone compiles, writes in two packets and reads back off the pad
byte-identical. Dragging `p1`/`p2` (`JoystickSensitivityType.Custom`) is not built, though
`set_stick()` already takes `point1`/`point2` and `stick()` returns both blocks as one dict. In
Space Station the curve stays read-only until Custom is selected.

## Trigger travel, at offset 123 (J3)

7 bytes per trigger, the same 7-byte struct as the joystick core block but on a **0..255** scale,
and with no sign convention at all — the parser reads `zero` and `end` raw where the joystick folds
them.

Writing `zero` and `end` alone leaves the two control points where they were, stranding the
breakpoints outside the window they are meant to bound. `ControllerRepository` writes six bytes
from two numbers — `Point1 = (Start, Start)`, `Point2 = (End, End)` — and the
factory blob agrees exactly: `0 0 0 0 255 255 255`. `set_trigger_curve()` mirrors by default, sorts
the pair, and allows them to be equal, since Space Station's range slider passes neither `pushable`
nor `allowCross` and dragging one handle onto the other is reachable. `mirror_points=False` is there
for a caller deliberately shaping the curve. `type` stays read-only: a bare `int32` the SDK
round-trips and never decodes, reaching no UI, and the pad ships with 0.

**This block is Space Station's "Stroke Setting", and the pad plays it.** Measured with
`tools/trigger-stroke-probe` (`--curve`, `--param`, `--baseline`, `--start`, `--end`, `--side`,
`--seconds`, plus `--under-race`, `--lock`, `--lock-at`), which writes a degenerate 0..16 window to
one trigger and leaves the other as an in-run control: the written side produced **17 distinct evdev
values** against the control's **240**, in the same sweep, with 84% of the pull pinned at full scale.
17 is exactly a 0..16 window. Both triggers still spanned the full 0..255 output, so the window
moves the *physical* travel and not the range the game reads — which is what Flydigi's own tooltip
claims (`effect_travel_range`: "Sets the physical actuation range of the triggers without affecting
the upper and lower limits of the trigger data in-game."). Bringing `end` in is a software hair
trigger.

**The force-trigger parameter candidate is inert.** The same probe wrote the same window into `Param[0]`/
`Param[1]` of the force-trigger block — 195/196 and 215/216, the `AdapterTriggerTypeNormal
{ Start, End }` record — and got **238 against 239**: no difference at all.

**One stroke slider, two destinations.** Space Station has a single stroke control, and
`supportAdaptTrigger` chooses where it lands:

  * **off** — `TriggerConfig.Start`/`End` → `configBean.Zero`/`.End` → this block, at 123.
  * **on** — `AdapterTriggerTypeNormal.Start`/`End` → `TriggerAdapterConfigBean.Param[0..1]` →
    195/196 and 215/216.

Both halves are in `ControllerRepository.SaveTriggerConfig` and in the renderer's read effect. But
the renderer also sets `triggerStrokeUsable` to **`!supportAdaptTrigger`** (`index-DM6mSbRo.js`,
alongside `Me(!S.supportAdaptTrigger)`), so on a pad *with* adaptive triggers the slider is hidden
outright, and the panel holding it is itself gated on `triggerType === Normal`, so on a k5 the
General effect draws an empty box. Space Station therefore never edits the stroke window on this pad
**by either route**. `Param[0..1]` under mode Normal are only ever round-tripped through the blob,
and the live command for that mode, `ForceTriggerConfigNormal`, carries no parameters at all — just
`[side, 0]`. The Triggers page writes 123, offering the pair as **Travel start / Travel end**.

`Controller` carries nine capability flags — `LinearButton`, `Motion`, `Wheel`, `Led`, `Vibration`,
`TriggerVibration`, `ForceTrigger`, `Ns` and `Screen` — and none describes a mechanical trigger
stop. This pad honours the block regardless.

## Gyro mapped to a stick, at offset 137 (J2)

8 bytes, `m_fdg_macro_motion_mapping_struct_t`, with a 6-byte response curve away at **830**:

```
137  type  keyid  method  zero  sensity_x  sensity_y  mode  keyid_ext
     0     12     0       4     25         20         0     0          ← factory
830  zero  p1.x   p1.y    p2.x  p2.y       end
     0     63     63      127   127        127                         ← factory
```

The struct's field names are the firmware's; what they carry is
`MappingConfigParser.ParseToMotionConfig` and `ParseMotionConfigToArray`:

| byte | field | is |
|---|---|---|
| 0 | `type` | `MotionMapType {Off=0, LeftJoystick=1, RightJoystick=2, Mouse=3}` |
| 1 | `keyid` | `MappingTypeJoystick.EnableKey[0]`, a `ControllerKey`; 255 is None |
| 2 | `method` | `MotionEnableType {Click=0, Press=1}` — toggle, or on while held |
| 3 | `zero` | `DeadZone`, 0..100 |
| 4, 5 | `sensity_x/y` | `Sensitivity`, 0..100, written to both from one number |
| 6 | `mode` | `MotionUseMode {FPS=0, Racer=1}` |
| 7 | `keyid_ext` | `EnableKey[1]`, the second enable key |

The mapping runs on the pad, so it works in any game with nothing running on the host — which on
Linux is otherwise Steam Input only. The pad's own UI warns that enabling it lowers the polling
rate. `MotionMapType.Mouse` is not a pad feature; Space Station implements keyboard/mouse mappings
through [host-side Windows injection](../research/steam.md#space-station-behavior). The value is still
preserved in the blob so a profile imported from Windows remains editable, but the app does not
offer it.

### Hardware measurements

`tools/gyro-map-probe` writes the block, then reads both sticks and the enable key off evdev while
the pad's own motion stream counts how far it was actually tilted. The mapped stick is the reading
and the other one is the control; a hand on the shell shows up as the control moving and the window
is scored spoilt. Five windows, on a wired Apex 5, firmware 7.0.3.0:

| Window | What was written | Reading |
|---|---|---|
| 1 | nothing | 962 tilt samples, both sticks flat. Tilting alone drives nothing. |
| 2 | right stick, Hold, key LB | **peak 0.97 of full travel, driven** while LB held; nothing while released |
| 3 | right stick, Hold, first key None, **second key** RB | **peak 0.91, driven** while RB held. Byte 7 works on its own. |
| 4 | right stick, **Click**, key LB | 2.9 s driven · 2.7 s quiet · 4.6 s driven · 3.8 s quiet · 1.9 s driven |
| 5 | window 2 again, **curve at 830 flattened to zero output** | peak 1.10, driven — unchanged from window 2 |

**The pad plays the block, the enable key gates it, byte 7 is honoured by itself, Click toggles, and
the response curve at 830 is inert.** Window 4 is confirmatory rather than discriminating evidence,
because the enum already defines Click as the opposite of Hold.

Additional measurement constraints:

  * **Releasing the enable key does not re-centre the stick.** It parks wherever the gyro last put
    it — 0.27 of full travel in window 2, 0.26 in window 3 — and stays exactly there: both post-
    release samples were identical and the axis sent nothing more. A game goes on reading a stick
    held a quarter over until the gyro is switched back on and tilted back.
  * **The reference feature represented by block 830 is incomplete** — see its own section below.
    The block is inert, not merely unmeasured or waiting for a user interface.
  * **An off-stretch is invisible to event-count analysis.** evdev reports only a changing axis, so
    a disabled gyro produces no samples and a 3.8 s silence arrives as one event. A parked stick can
    remain far from centre without being actively driven, and Click off-stretches can contain no
    events. Measure stretch duration in seconds and liveness by mean time between samples, never by
    event count.

**The two sensitivity bytes ship different.** 25 and 20 at the factory, which their own software
cannot produce: `ParseMotionConfigToArray` assigns `Sensitivity` to both, and their reader collapses
the pair with `Math.Max`. So the block leaves the factory in a state no round trip through Space
Station preserves, and one number is the honest thing to show.

**The mode is derived, not chosen.** Nothing in Space Station's gyro panel sets `UseMode`; its save
path picks it from the target — `RightJoystick` or `Mouse` → FPS, `LeftJoystick` → Racer — and
leaves it alone when the target is Off. What the firmware does differently between the two is
unmeasured. `set_motion` derives it the same way and takes an override.

**The factory's enable keys are live buttons, not blanks.** Byte 1 is 12 (`Lt`) and byte 7 is 0
(`Up`) on an untouched pad — not the 255 that means None. Their writer only ever assigns byte 7 when
the enable type is Press, re-emitting whatever it read otherwise, so turning gyro mapping on in
Space Station on a fresh pad hands D-pad Up a share of it. Which of the two the firmware honours,
and whether it reads the second at all under Click, is unmeasured. `set_motion` reproduces their
rule rather than overriding it: byte 1 is written unconditionally, byte 7 only under Press. What
the app does differently is show what is really stored — a key stranded in byte 7 is named on the
page instead of reading as "none".

## Motion response curve at 830: inert

The block is the joystick core block with its type byte removed — `zero, p1.x, p1.y, p2.x, p2.y,
end` on the same 0..127 scale — and it ships as the same identity line, `0 63 63 127 127 127`. Two
independent lines of evidence say nothing plays it.

**The firmware does not read it.** `tools/gyro-map-probe --window 5` measured the curve
written flat to zero output, with the mapping otherwise byte-identical to a window that drove the
stick to 0.97 of full travel, and the stick still reached **1.10**. Three things rule out the
main false-null explanations:

  * **The bytes arrive.** Written, applied and read straight back off the pad: `830..836` returns
    `0 0 0 127 0 0`, exactly what was sent.
  * **The tail block is live on apply**, so this is not a "needs command 166 first" result — the
    nine-point bank at 790 is in the same tail, and flattening *it* silences the stick outright
    (`tools/joystick-curve-probe`, table above).
  * **The pad evaluates no polyline at all.** The same probe found the stick's core polyline at 109
    equally inert: flattened to zero output it changes nothing, because the host compiles the curve
    to the bank and the pad plays the bank. 830 is that same source form — and there is no compiled
    companion for it anywhere in the blob. The unclaimed ranges are 227..230, 768..770, 814..820 and
    825..830, none of them nine points.

**Space Station never authors it.** `Smoothness` occurs **five times in the whole application**:
the child component reads `i.smoothness` and emits
`callback("smoothness", …)`; the parent's read handler stores `O.mappingTypeJoystick.smoothness`;
its callback updates that state; and its render passes the value back down as `Smoothness`. The
round trip is fully wired — and then:

  * the panel is drawn inside the **literal** `className: "trigger-mode-right none"`. Not a
    conditional: the same file hides things two other ways when it means to, `U("x", {none: cond})`
    and `+(i.vibrationUsable ? "" : " none")`. This one is unconditional by construction.
  * the parent passes `Smoothness` and the child reads `smoothness`, so the slider's value is
    `undefined`. `connect(i => i.global)` cannot rescue it: those five occurrences are exhaustive,
    so no reducer or store key supplies the lowercase name either.
  * the save path never assigns the field, writing `sensitivity`, `deadZone`, `enableType` and the
    enable keys and nothing else.

The reference slider is also a 0..255 scalar over a field that is a four-node curve —
`MotionSmoothnessConfig {Zero, Point1, Point2, End}`, not an int. So this is not three bugs in a
working feature. The evidence indicates an incompletely wired reference feature that remains in the
struct and is byte-preserved by `MappingConfigParserV31`, which re-emits all six values read.

`set_motion_curve` remains available for low-level byte editing because the block and layout are
confirmed against the reference writer. User interfaces must not expose it as a working control.

## Grip vibration, at offset 145

9 bytes: a master switch, then per side `switch, min, max, scale`. The switches are **inverted** —
0 is on, 0xFF is off. `min`/`max` bound how hard the motor is allowed to run, and the pad clamps the
game's rumble into that window, so they are the intensity control; `set_vibration` keeps
`min <= max` rather than letting a slider produce an inverted range.

## Trigger vibration, at offset 154 (J5)

29 bytes: one shared enable, then per side two 7-byte gears
`{type, min, max, filter, min_start, scale, min_time}`. **The Apex 5 does not have these motors** —
`GenerateControllerApex5` sets seven capability flags and `IsSupportTriggerVibration` is not among
them, while Vader 3, 4 and 5 all set it, and `ConvertTriggerConfigBean` only reads the block when
that flag is on. The blob carries it regardless because it is one struct shared across the range,
and the factory bytes are populated (`1 30 80 5 1 50 0`), so gate a feature on the capability flag
rather than on the presence or the contents of the bytes.

`SaveTriggerVibrationConfig` writes four fields of the first gear and never touches the second:
`min`/`max` as an amplitude window (grip rumble above the ceiling acts as the ceiling, below the
floor as the floor), `scale` as strength, `filter` as a threshold below which the trigger stays
still. Two traps in it:

  * **`scale` is stored as the percentage their slider shows** (1..100) while `min`/`max` beside it
    are that same slider's percent scaled to a byte (`floor(pct * 255 / 100)`).
  * **Space Station syncs `scale` and `filter` across both triggers** while leaving the amplitude
    per side, though the bytes are per side either way. Whether the firmware reads the right
    trigger's copy is open, and answering it needs a pad that has the motors — a Vader 4 Pro. The
    sync is deliberate: `trigger_vibration_level_sync_tips` is "Adjusting one trigger syncs the
    other's vibration intensity.", `trigger_vibration_block_value_sync_tips` the same for the
    shielding value, and `trigger_vibration_enable_status_sync_tips` "Trigger Vibration Switch
    affects both left and right triggers." — so the single enable byte is shared by design.

`MappingConfig.trigger_motor()` reads and writes those four fields, and `tests/test_mapping.py`
asserts the layout against Flydigi's writer; nothing in the app calls it. `min_start`, `min_time`,
the gear `type` byte and the whole micro gear are unexplained, and a bench sweep for them needs a
pad that has the hardware.

## Stored trigger effects, at offset 185 (J4)

**The stored bind is the same structure as live command 82.** `ParseTriggerConfigToArray` writes, at
offset 185 + 20 per side:
`Type, bind.Type, bind.Filter, bind.Scale, bind.Param[5], MixedBorder, Param[10]`.
Live 82 takes 3 + 4 parameters; the stored form is 3 + **5** —
the same structure with one spare byte. The writer sets `bind.Type = (Type == 5) ? 2 : 0`, so bind
type 2 appears exactly when the stored effect is `Vibration`.

The block diagram, the per-effect parameter-slot table, the shared-slot rule and the constants an
effect writes into slots it does not use are in PROTOCOL.md §3c. `set_trigger_effect()` writes the
bind half and the bind type byte.

All six of Flydigi's `AdapterTriggerType` effects are in `SetForceTriggerCommandFactory` with their
own parameters, and `SaveTriggerAdapterConfig` says which byte each one lands in. They are in
`flydigi/effects.py` as one vocabulary — labels, Space Station's own slider bounds, and the slot
map — read by the profile editor, the live commands and `tools/flydigi_cmd.py` alike, so the wire
form and the stored form cannot drift.

**Lock, Recoil and Sniper are felt on hardware** at their default settings, and a stored
`Vibration` leaves as command 82, which is physically confirmed; the runs are in PROTOCOL.md §7.
Live mode **5** is the one nothing in Flydigi's stack ever sends: `ForceTriggerConfigVibration` in
`SetForceTriggerCommandFactory` is defined and never constructed, the config path turns
stored type 5 into command 82, `relay.translate_ds5` emits only modes 0-3, and pads with real
trigger motors use command **18**. What the firmware does with a mode-5 command is not settled;
PROTOCOL.md §3a has the runs and the rules for testing an effect here without a stale bind
invalidating it.

## Macros, at offset 230 (J6)

A macro is a sequence of button events the *firmware* plays: the key table entry for its trigger key
holds `TARGET_MACRO` (32), the steps live here, and nothing on the host is involved once it is
written. `m_fdg_macro_unit_struct_t` (`btn, count_l, count_h, type, step[64]`) and
`m_fdg_macro_state_struct_t` (`active`, a unit pointer, `cur_step`, `cur_time`, `keystate`) are the
firmware's own structs carried into the SDK.

The page is `m_fdg_macro_page_struct_t`, 538 bytes:

```
[0]        how many macros, 1..5; anything else means none
[1..6]     each macro's offset into the bodies, in 4-byte words
[6..538]   the bodies, each  [0] trigger key id   [1..3] step count, LE
                             [3] type             then 4 bytes per step:
                             cumulative time (16-bit, 10 ms ticks), key id, event
820..825   one repeat interval per slot, milliseconds / 10
```

Five macros and 128 steps between them, which is not two limits but one: 538 − 6 header = 532 bytes
= 133 words of body space, each macro spending one on its own header.

The repeat interval byte is `0xFF` where a slot has never been written — `MACRO_INTERVAL_UNSET`,
carried through as "unset" rather than reported as 2550 ms — and the settable range is
`MACRO_INTERVAL_MAX = 2540` ms.

**Repeat intervals are slot-indexed and vacated slots must be cleared after list compaction.**
`set_macros` writes each macro's interval by list position and treats `None` as "leave this slot's
byte alone", preserving an existing factory 30 ms value. `clear_macro` shortens the list and shifts
later macros down a slot. Without clearing the vacated tail,
`set_macro("m1", interval=100)`, `set_macro("m2", interval=2000)`, and `clear_macro("m1")` leave
`[200, 200, 3, 3, 3]`; a subsequent `set_macro("m3", steps)` with no interval then reports an
unrequested **2000 ms**. `set_macros` clears slots past the list end to `MACRO_INTERVAL_UNSET` to
prevent this stale association. This deliberate divergence from Flydigi's writer applies to the
cycle block at 820; the macro page at 230 retains the reference's byte-for-byte 0xFF fill.

`MacroEnableType` is `None=0, Once=1, Press=2, Click=3` — 2 repeats while the key is held and 3
toggles, which `macros.MACRO_WHILE_HELD` and `MACRO_TOGGLE` name by behaviour. `MacroActionEvent`
is `Release=0, Press=1, LeftJoystick=2, RightJoystick=3, Hold=5` — the enum **skips 4**, and
guessing it from position would write an event the firmware does not know.

**Macro storage depends on the protocol version.** From v3.2 macros move out of the blob into
their own store behind commands 172/173/174, ten of them at 1 ms resolution. An Apex 5 reports
v3.1 and keeps them here. Evidence: `MappingConfigParser` branches on
`(ProtoVersion & 0xF) < 2`, and the hardware holds five cycle bytes at 820.
`MappingConfig.macros_in_blob` is the guard that refuses to write this region from 3.2 on.

**`controller_data` must be on for any of this to be measurable.** Third-party control switches it
off and leaves the evdev node present and silent, so a capture in that state cannot tell a firmware
that will not play a macro from a pad that is not reporting. `motion.read_transport` reports it.

Hardware measurements used four paddles, each assigned a three-tap signature that cannot be produced
accidentally by hand:

  * **They play.** `M1` produced `a a a` at exactly the 40/60 ms gaps written, `M3` held down
    produced `x x x` seven times over. The stored timings come back to the millisecond.
  * **A macro is stored by the write and played by the apply** — command **162** — while saving with
    166 only decides whether it survives a sleep; measurements in PROTOCOL.md §9. A caller compares
    `MappingConfig.macro_page` to know whether it owes an apply, rather than applying on every write
    and making the pad re-seat its trigger motors over a remap that never needed it.
  * **The repeat interval at 820 is the gap between repeats**, not a delay before starting or a
    step scale: 300 ms written, 300 ms measured between passes of a held macro.
  * **An orphaned body still runs, *alongside* the key table rather than instead of it.** The two
    are read independently and both fire. M1 with a table entry of `a` and an orphaned body of three
    X taps produced `press a`, `x x x`, then `release a` when the paddle came up — three times
    across two runs, identical every time. With the same key on both they coalesce into what looks
    like the macro alone. Neither application produces the state: Space Station drops the macro when
    the key is remapped away from Macro (`ControllerRepository`) and `set_mapping` does
    the same, while their follow-up `WriteMacroConfigPartial` is gated on `ProtoVersion >= 770`,
    below which — this pad — the removal rides along inside the mapping blob write. Nothing in the
    firmware cleans it up.
  * **`Once` plays to the end whether or not the key is still down.** Visible in the same trace: the
    paddle came up between the second and third tap and the third tap arrived anyway, so a long
    macro keeps going after the key is released.

Steps are limited to keys XInput can carry, for the same reason `XINPUT_TARGETS` is: a step that
presses M1 is a step the host never sees. The trigger key has no such limit, so a paddle runs one.

### Onboard recording

On Apex 5 firmware 7.0.4.5 over the receiver, [Turbo button shortcuts](settings.md#turbo-button-shortcuts)
were enabled. Holding Turbo + M1 for 1.5 seconds started a recording.
Pressing Turbo again finished it. Starting with an unused M1 gave these results.

| Inputs | M1 at offset 67 | Macro page | Playback on evdev |
|---|---|---|---|
| A | `04 00 00` | Unchanged | One A press and release |
| A, B | `20 00 00` | One `Once` macro, four steps | A and B released at 150 and 790 ms |
| A, B, A | `20 00 00` | One `Once` macro, six steps | Releases at 111, 801 and 2210 ms |
| Empty | `ff 00 00` | Count zero, previous body still at 236–263 | Binding cleared on readback |

In both sequences the last two events for the final button were stored as
`Press`, `Press`. The second event coincided with a **release** on evdev.
This followed the last button from B to A even with a one-second pause
before finishing. The editor preserves the stored events and flags the
missing release. The bytes alone cannot identify how a macro was recorded.
Vader 5 Pro uses the separate v3.2 store. [Offline playback](#vader-5-pro-firmware-replay)
still needs confirmation on a physical controller.

### Host recording

`flydigi/macros.py` turns xpad evdev events into steps. `BUTTONS` and `HATS`
cover only the keys XInput carries; LT and RT are recorded as buttons crossing
`TRIGGER_THRESHOLD = 0.5`, because a step has no room for travel. Recording needs third-party
control off, for the same reason the measurements above did.

On the CLI, `macro-set` takes steps as `press:<key>`, `release:<key>` or `wait:<ms>`; both it and
`macro-record` take `--type {held,once,toggle}`, `--interval MS` and `--save`, and `macro-record`
also takes `--seconds` (default 10). In the app, `MacrosPage.qml` records a sequence off the pad,
sets its type and repeat gap, edits every step, builds a macro from nothing, and deletes it.

**Editor behavior compared with Space Station:**

  * **Space Station is key-centric; OpenFlydigi is macro-centric.** `mapping_config_key_map_type_macro` sits
    beside Click, Turbo and Special as one of a key's *mapping types*, and their editor is scoped to
    a key — 正在为 {{keyName}} 键设置宏, "Macro is being set for {{keyName}}". So they have no notion
    of rebinding a macro: moving one is setting a macro on the other button. This app lists macros
    instead, which is what makes the shared step budget visible, and the Buttons page names a key
    that runs one.
  * **Space Station exposes press/release pairs; OpenFlydigi exposes raw steps.** `macro_edit_output_key` /
    `macro_edit_duration` / `macro_edit_interval_time` — output key, how long it is held, and the gap
    after — which their encoder expands into the two events the wire actually stores. Editing the
    events directly is what lets a macro hold one key across another, which a list of pairs cannot
    express. "Add a tap" inserts a balanced pair, so the common case costs the same one action.
  * **Space Station refuses an unbalanced macro; OpenFlydigi warns instead.** 该宏中缺少某按键的抬起或按下,
    "this macro is missing a press or release for some key, cannot be applied". Refusing on save
    would make building one a step at a time impossible — every half-finished macro is unbalanced —
    and would cost the user the macro rather than the mistake. The pad only sees it on Apply.
  * **Neither editor offers reordering**, and Space Station has no Hold action either:
    `MacroActionEvent`'s hold and the two
    stick pseudo-events never reach the wire from their editor.

`set_macro()` already accepts arbitrary steps; the editor behavior above is implemented in the GUI.

## Protocol-version differences

`ProtoVersion` at blob offset 0 is Flydigi's own *profile format* version, not protobuf's. An
Apex 5 reports **769 = v3.1**; a Vader 5's factory profile is **770 = v3.2**. This matters because
restoring a single slot means writing a factory profile, and that means writing the right shape.

The low nibble of `ProtoVersion` selects which mapping layers the parser
applies. It always writes the v3.0 layer, adds v3.1 for values of at least
one, and calls the v3.2 layer for values of at least two.

  * **The reference parser allocates 84 ten-byte units for v3.1/v3.2** and 79 for the 790-byte
    Vader 4 record in [devices.md](../research/devices.md). A new-protocol host
    transfers the resulting 840-byte v3.1/v3.2 profile as 42 packets of 20 bytes.
  * **`MappingConfigParserV32` is empty** -- both `ParseDataToConfig` and `ParseConfigToArray` are
    no-op bodies. So v3.2 *adds* nothing to the blob.
  * **V31 is what writes 790, 820 and 830**, and its 820 write is gated on `ProtoVersion < 770`. So
    the only layout difference at v3.2 is that the macro-cycle block at 820 is absent.

**Implemented status: v3.2 changes macro capability and storage, not profile-blob length.**

| | v3.1 | v3.2 |
|---|---|---|
| `GetMaxMacroCount` | 5 | **10** |
| `GetMaxMacroActionCount` | 128 | **256** |
| `GetMinMacroInterval` | 10 ms | **1 ms** |

The bodies move out of the profile blob into commands 172/173/174. `legacy.MacroStore` implements
that store, laid out in [PROTOCOL.md](../../PROTOCOL.md) §9a, and `MappingConfig.macro_store` attaches it
to the profile abstraction. Reading a v3.2 profile fetches both transfers; writing sends the profile
first and the macro store second, matching the reference order. `MappingConfig.macros_in_blob`
refuses to write the v3.1 page at 230..768 for v3.2.

`macros.macro_limits(proto_version)` and `MappingConfig.macro_limits` provide the versioned limits;
the Macros page does not hard-code the v3.1 values. The desktop app carries a profile and its store
through `legacy.pack_config`, including in app-created backup files.
The CLI uses that format with `backup --packed` and retains the bare
profile as its default for older scripts.

### Legacy transfer destinations

The [paired legacy replay](../../tools/firmware_acceptance/legacy_pad.py)
runs the configuration and UID handlers from Apex 5 7.0.4.5 and Vader 5
Pro 7.1.5.4. Both images write each data packet to the working slot
active when it arrives. Switching with 162 after a header redirects
subsequent data. This applies to mapping (164/165), lighting (168/169)
and the Vader macro store (173/174).

The start index defaults to zero. A header sets a common index shared
across the transfer types, which survives completion and slot selection.
A fresh controller can accept a data packet without seeing its header.
A previous header's packet count did not limit the tested offsets. A
staged mapping tag appears in 163, while 161 reports the saved slot tag.

Hold one claim across the entire transfer. On all six Apex 5 editions
running 7.0.4.5 and on Vader 5 Pro DeviceType 130 running 7.1.5.4, the
[driver](../../flydigi/drivers/legacy_profiles.py) checks UID (4)
and raw bank (161) before every data packet and receiver retry. These
reads preserved the working data and transfer index in replay. Command 4
uses the actual controller code with a simulated chip serial. Fault injection
changes that serial while keeping the same bank. The physical receiver
[pairs one-to-one](../development/controller-families.md#receiver-pairing-and-connection-lifetime).
A missing status reply cannot authorize a retry or a subsequent Save.

Other builds keep checks at run boundaries. The host cannot make the last
check and the next command atomic. A profile shortcut during that
interval can still redirect a packet. Stop on any
uncertainty and reload the intended pad before continuing.

### Apex 5 firmware replay

On December 16, 2026 the [Flydigi firmware catalog](https://space_station.flydigi.com/api/Update/firmware)
returned identical responses for DeviceTypes 128, 129, 133, 134, 135 and
136 with `device_code=k5`, `app_version=4.2.3.1` and `main_chip=7.0.4.0`.
All six point to the same [Apex 5 main image
7.0.4.5](https://tencent-android.cdn.flydigi.com/firmware/K5/K5_MH2113_V7045_0409_DFU.bin).
It is 127,284 bytes, SHA-256
`30043f6ccf2cc2c5796dde2a958bbcb9b5ffb3774b8d8e45720b5654b29f2446`.
Keep it locally as `k5-7045.bin` for [firmware acceptance](../development/testing.md#local-firmware-acceptance).

The [profile exercise](../../tools/firmware_acceptance/apex5.py) loads
the image at `0x08005000` and calls the handlers for commands 4 and 161–169.
It supplies command 1, chip serial, profile, button samples and storage.
The transfer checks simulate each of the six DeviceTypes on this image.
Physical testing covers the standard Apex 5 (128).
Command 163 returns 42 packets for one 840-byte v3.1 profile. Applying
B → X and an inline M1 macro changes five packets. The application rejects
a Save based on the old bytes even though the version has not changed.
Saving the current edit sends 166 without retransmitting it.

The emulator supplies separate `fdg_rgb_config_N` records for two slots.
Reading lighting with 167 or sending the 168 write header selects the
addressed profile, as confirmed by 161. Command 169 transfers the changed
lighting data. Reading the same slot preserves staged mapping and lighting.
Reading a different slot's lighting and returning discards both edits.
After 166, returning restores the saved lighting and the other slot is
unchanged. A stale desktop lighting request stops at the status check.

The firmware mapper at `0x08008f8a` and timer at `0x08008870` produce
X for B and, for one M1 tap, 40 ms of A, a 60 ms gap and 40 ms of B.
The test checks these outputs after Save and again after clearing SRAM
and loading the saved profile with 162. Selecting an already active slot
with 162 can skip rebuilding the macro table. The test verifies the
applied bytes before Save and leaves immediate playback of a newly added
macro unconfirmed. Restoring the original backup returns B to its original
output and removes the M1 macro.

The [trigger exercise](../../tools/firmware_acceptance/apex5_effects.py)
checks two six-byte live records at `0x200008cc`. Command 81
(`0x0800bfa2`) sets Race and Lock independently without editing the
profile. Command 82 (`0x0800bfc8`) updates the addressed side's
[binding in profile RAM](#stored-trigger-effects-at-offset-185-j4) and
reloads **both** live records. Binding the right trigger therefore
replaces a live-only left Race effect with the left profile setting.
Normal on both sides clears both live records. The bind remains in RAM
and selecting the profile replays it. The simulated storage stays
unchanged. This does not establish motor feel, rumble routing after
Normal or persistence across a physical reconnect.

### Vader 5 Pro firmware boundary

The legacy driver accepts only 7.1.x.x **main** firmware on Vader 5 Pro
(`f5`, DeviceTypes 130, 144 and 145). This is a conservative limit.
The [receiver capture](https://github.com/mkaliaha/openflydigi/pull/3)
reports 7.1.4.4, and the [7.1.5.4 replay](#vader-5-pro-firmware-replay)
below uses legacy commands. The first release that switched to GPA6 is unknown.
Discovery and each new connection check the command-1 reply. The legacy
path rejects missing versions, other series and native GPA6 replies.

Space Station 5.0.0.0 listed [7.2.2.8 for DeviceType 130](https://api-web.cdn.flydigi.com/devicefirmwares/2026/12/02/OTA_F5_MH2113_Refactor_V7228_1130.bin)
(218,504 bytes, SHA-256 `16f5c6e953fa14758bc337e9f61c5ecad75dd7a01918b7a72a66763d82a542db`).
In Unicorn, the image loaded at `0x08005000`. With hardware and persistent
settings reads stubbed, the identity initializer at `0x08021b48` selected
DeviceType 130 and main version `0x7228`. The dispatcher at `0x0801de70`
ignored legacy command 1 and answered a 32-byte GPA6 request with the checksum
in the last byte. Command 7 returned format versions `(22, 110, 10)`.
The registry had no handlers for legacy save (166) or macro transfers (172–174).
[Vader GPA6 diagnostics and configuration](../research/vader5.md) require DeviceType 130,
main 7.2.2.8, features `0x27`, a nonzero 13-byte ID padded with three zeros
and those exact format versions. Commands 1, 4, 7, A1 and A3 suffice for
an active-slot backup. The [guarded writer](../research/vader5.md#guarded-configuration)
uses A0, A4, area-0 command 53 and explicit A7. Only a separate, explicit
slot switch sends A2. The desktop and CLI use the
[queued A1 status](gpa6.md#profile-selection-and-storage) to confirm the
destination. A3 reads supply editor data. The CLI backs up the outgoing
slot only with `--recovery NEW_FILE`.
Other combinations stay gated. Physical delivery over the receiver and
wired USB remains unverified.

### Vader 5 Pro firmware replay

The [original report](https://github.com/mkaliaha/openflydigi/issues/10)
lists controller 7.1.5.4 over the included dongle. The
[macro follow-up](https://github.com/mkaliaha/openflydigi/issues/10#issuecomment-7660230726)
doesn't reconfirm the version. For [#12](https://github.com/mkaliaha/openflydigi/issues/12)
the Space Station 4.2.3.1 catalogue returned the following **controller**
image for `device_code=f5`, `device_id=130`, `main_chip=7.1.4.1`.

| Field | Value |
|---|---|
| Main chip | [7.1.5.4, F5_Gamepad_MH2113_V7154_DFU_20260612.bin](https://api-web.cdn.flydigi.com/devicefirmwares/2026/08/13/F5_Gamepad_MH2113_V7154_DFU_20260612.bin) |
| Size | 114,188 bytes |
| SHA-256 | `3b81a4ad188da14afd97384dae24f5bbd1e1434468a850ec5555eaf1fa3c637d` |

These are **offline results**. The Thumb image ran in Unicorn at
`0x08005000` with synthetic button samples and profile data. The harness
called the recorder and playback routines directly. The first run called
the command handlers directly. The follow-up ran the firmware packet
queue and dispatcher up to the radio transmit routine, with an in-memory
store for flash and stubs for radio delivery and notifications. Addresses
below are relative to `0x08000000`. The binary is excluded from Git.
Receiver delivery, physical playback and flash retention on hardware
remain unverified.

#### Why the two pages disagreed

Command 163 returned 840 profile bytes. Command 172 returned **1,660**
bytes. The old desktop unpacker took the last 1,620 bytes as the store,
following the 81-packet count in the 4.x SDK's `MacroConfigParserV10`.
That made the profile 880 bytes long and cut the header and first 16 body
bytes off the store. A binding at profile offset 67 was still visible,
but two recorded macros decoded as zero after the desktop round trip.
Editing that empty list could overwrite both recordings. Split at byte
840 and retain the transfer length, including the four padding bytes.
An 81-packet backup also splits at 840.

| Path | Observed behavior in 7.1.5.4 |
|---|---|
| 163 (`0xbe38`), 172 (`0xc164`) | The slot selector at `0xa004` maps logical slots 0–3 to the current bank, including Switch 4–7. A different slot is loaded before transfer. The streamer at `0xa7c4` sends the 1,656 bytes at `0x20007d28` as indices 0–82 with 16 useful bytes in the last packet. |
| 167 (`0xbf9c`), 168 (`0xc002`) | Both the lighting read and the lighting write header load the addressed profile through `0xa004` if it differs from the active one. This replaces the working macro store as well as the lighting. |
| 173 (`0xc1c8`), 174 (`0xc212`) | The header can also select a different profile. Send the mapping first, then each changed macro run. The data destination is `(startIdx + pktNum) × 20`, clipped at the store boundary by `0xa8d2`. Each 174 acknowledgement echoes the zero-based index within that run. |
| 162 (`0xbe06`) | Selecting the active slot acknowledges the command and skips loading. Readback can show new bytes while the playback table still points to the old bodies. |
| 166 (`0xbf58`) | `0x5d44` saves the active configuration including the store. `0x1141c` calls `0x10a00` to rebuild playback pointers. The parser sets version `0x0100`, accepts at most ten entries and checks that a 288-byte record fits at each word offset. |

#### Reloading a profile

Space Station 4.2.3.1 reads mapping, lighting and macros for the same
profile (`ControllerRepository.ReadNextConfig`). Its command 172 reader
uses the packet count from the reply. The desktop reads mapping and macros
before lighting and checks the active slot before each lighting read or write.

| Legacy Vader 7.1.5.4 replay | Result |
|---|---|
| Read slot 0 lighting before opening another slot | Slots 1–3 lose the C macro applied only in memory. All four slots retain the saved Z macro. |
| Read lighting for the open profile | All four v3.2 profiles retain the saved Z macro and show both the desktop and onboard recordings after reload. |

#### Verifying an edit

In the 7.1.5.4 replay, recording M1 onboard left the mapping version tag
unchanged. Selecting another profile and returning also discarded a staged
edit before command 166. Compare the 840 mapping bytes and the 1,656 stored
macro bytes before writing. The four trailing transfer bytes can change
after a reset. Command 166 also restores the store version to `0x0100`.
When importing an older backup, keep the target store version and check
the 64-event playback limit for every macro.

In Switch mode, command 161 reported active IDs 4–7. Write headers
compared the raw ID before translating it. Sending logical slot 2 while
slot 6 was active reloaded the slot between runs, losing earlier changes.
Using the reported raw ID for every run preserved the edit in all four
slots. The version array in command 161 still referred to the first bank.

After saving C, Z, M1, M2, M3 and M4 with 12 events each except 24 for M2,
re-recording M2 onboard produced word offsets `0, 20, 40, 60, 20, 92`.
M3 at word 60 still played. Read each distinct offset independently and
bound each record by the next higher address. The editor shows the
readable records but refuses to repack a table with duplicate pointers.
This preserves the original bytes for backup. These observations are from
offline firmware replay with simulated storage.

#### Which store does the onboard recorder use?

On 7.1.5.4, the Turbo shortcut handler (`0xc8da`) uses the recorder
callbacks at `0x10796` and `0x107a2`. Feeding it synthetic Turbo + Z
and Turbo + M1 presses, followed by A then B, produced a recording in
`fdg_macro_ex_config_N` (command 172) in each of the four v3.2 slots.
All 840 bytes of `fdg_buttons_config_N` (command 163) stayed identical,
including the Apex 5 macro area at offset 230 and intervals at 820.

Playback has two paths. The selector at `0x20000398` starts at zero.
Loading v3.2 sets it to one (`0x113e2`), and loading v3.1 through
`0xa004` did not clear it. The button handler (`0x925a`) and playback
dispatcher (`0x113fc`) use this selector. With an inline M1 → X tap
and an onboard M1 → A then B sequence in separate storage, the following outputs were observed.

| Profile history in the emulator | M1 output |
|---|---|
| v3.2 | A then B |
| v3.2 with an empty separate store | No macro |
| v3.1 loaded first | X |
| v3.2 followed by v3.1 | A then B |

The last case reproduced [the empty page with working playback](https://github.com/mkaliaha/openflydigi/issues/12#issuecomment-7662875538)
for an **onboard** Z recording on a synthetic v3.1 slot. The desktop read
only 163, showed no macros and produced an 840-byte backup. A separate
172 read returned Z and the button handler still output A then B. An
editor macro written to the inline page in that state stayed visible but
did not play. Mixed slots on the reporter's controller are unconfirmed,
and this test does not explain the complete editor report.

#### Checking an empty Macros page

On 7.1.5.4, dropping one packet from every command 172 reply in the replay
produced **No profile open** and a missing-packet error. Changing the count
to zero or the only offset to `0xffff` in a complete transfer left no
decodable macros while the saved macro still played. A bad offset now
also triggers a read-only warning. These were injected faults. The cause on the reported controller is unknown.

If a macro still plays but the profile shows no macros, avoid editing the
slot. Back it up in the desktop app immediately after reload. In the checkout
root, replace `profile.bin` with that file's path and run this offline check.
It prints the profile version, store layout and decoded count without names
or inputs. An 840-byte desktop backup omits the separate store and cannot
rule out recordings there.
Share only the output, the message on the page, the profile number and the
controller and receiver firmware versions. Keep the backup private.

~~~bash
python3 - profile.bin <<'PY'
from pathlib import Path
import struct
import sys
from flydigi.codecs import legacy

data = Path(sys.argv[1]).read_bytes()
print("Backup bytes", len(data))
if len(data) not in (840, 2460, 2500):
    sys.exit("Unexpected backup size.")
profile = legacy.unpack_config(data)
print("Profile version", hex(profile.proto_version))
if profile.macro_store is None:
    print("Separate store absent from backup")
else:
    version, count, *offsets = struct.unpack_from("<12H", profile.macro_store.blob)
    print("Store version", hex(version), "count", count, "offsets", offsets[:count])
if profile.proto_version in (0x0301, 0x0302):
    print("Decoded macros", len(profile.macros()))
PY
~~~

#### Onboard recording and playback

Recorder state 6 at `0x108dc` converts 12-byte samples into events via
`0x1016c`. A short single-key input can become a remap (`0x10370`).
For a sequence, `0x105fc` appends a record and `0xa0ec` saves and reparses
the slot. The header has a 16-bit version, count and ten little-endian
word offsets relative to byte 24. The first two recorder offsets were
0 and 72, placing their bodies at bytes 24 and 312.

In logical slot 2, M1 playing A then B produced `Macro18` with type 1,
a 100 ms gap and the following cumulative milliseconds, key IDs and events.

```text
00 00 04 01   4f 00 04 00   79 00 05 01   ad 00 05 01
```

The last event copies the previous press with a new time (`0x10316`).
The one-shot output still released A at 79 ms, pressed B at 121 ms and
cleared B at 173 ms. Preserve those bytes. The key entry at offset 67
was `ff 00 00`. Playback looks up the physical trigger ID in body byte 0
before the ordinary mapping (`0x938e` → `0x10f0c`). The editor also writes
target `0x20` to suppress the button's ordinary output. Remapping a trigger
must remove its body as well.

Playback (`0x10d7c`) supports once (1), while held (2) and toggle (3).
It processes up to 64 events per macro (`0x10a78`, `0x10bfc`). The elapsed
clock advances in milliseconds (`0x113a0`). A repeating sequence and
its gap must fit in 65,535 ms (`0x10cd0`). Adding M2 with X down at 0 ms,
up at 7 ms and a 13 ms gap left both recordings intact. The new trigger
was absent from playback after Apply. After 166 it held X on ticks 0–6
and 21–27, with the repeat resetting at tick 20. All three macros
survived reloading the slot from simulated storage.

**Back up before replacing a recording on the controller.** In a separate
replay, recording M1, M2 and M3, then re-recording M1, changed the offset
table from `0, 72, 144` to `0, 0, 72`. The onboard delete routine
(`0x10418`) moved the bodies and subtracted 72 words from later offsets
without shifting the entries down. Two pointers then referenced M2 and
M3 was unreachable. Replacing M1 through OpenFlydigi kept all three
offsets and both other bodies intact. After save and reload, M1 played
the new 17 ms X tap and M2 and M3 each played the original A/B sequence.

The editor uses the recorder's 288-byte stride for up to five records.
For six through ten it packs by actual length like the SDK, with a
256-step total budget. A ten-trigger replay rebuilt all ten pointers
and played 32 taps from the first record and four from the last.
The onboard delete routine assumes fixed strides even on packed data.
Avoid replacing packed sequences with the controller's recorder.

Run `python3 tests/test_vader5.py` and `ci/run-suite models` for the
synthetic protocol and desktop regressions. The [hardware checklist](../guides/controllers.md#vader-5-pro)
covers the remaining tests, including the previously stalled slot restore.

## Factory-profile protobuf translation

Space Station's per-slot restore writes a bundled `Configs/Controller/<code>/default/
default_mapping_<DeviceType>.dat`, which is a protobuf `ControllerMappingConfigBeans` -- four
`ControllerMappingConfigBean`s under repeated field 1. Translating one into the wire blob provides a
factory profile for a model without available hardware; the files ship for every model, including
`f5`.

Top-level `ControllerMappingConfigBean` field numbers against the measured blob regions:

| # | field | where it lands |
|---|---|---|
| 1 | `CfgId` | not in the blob |
| 2, 3, 4, 5 | `ProtoVersion`, `PackageCount`, `DataVersion`, `Title` | 0, 2, 225, 770 |
| 6 | `JoystickConfigBean` | 109..123, and 790..820 via V31 |
| 7 | `KeyConfigBeans` | 13..109 |
| 8 | `VibrationConfigBean` | 145..154 |
| 9 | `TriggerConfigBean` | 123..137, 154..183, 185..225 |
| 10 | `MotionConfigBean` | 137..145, and 830 via V31 |
| 11 | `LedConfigBean` | **not in the blob** -- it goes out over 168/169 |
| 12 | `MacroConfigBean` | 230..768, and 820 via V31, v3.1 only |
| 13 | `OldLedConfig` | 3..13, the ten bytes this project skips |
| 14 | `Lunpan` | 183..185, the wheel block |

**Translator validation.** `flydigi/factory_config.py` holds the Apex 5 factory blob read from the
pad. The translator is checked by running it over
`default_mapping_128.dat` and comparing: every field mapped wrongly shows up as a byte mismatch,
so it cannot be quietly wrong. `tools/mapping_bean.py` is the translator -- a schema-free protobuf
wire reader plus `MappingConfigParserV30` and `V31`'s emit paths -- and `tools/gen-factory-config
--check` is the gate.

**Translator result: 828 of 840 bytes match.** The remaining twelve bytes are source-representation
differences, established by comparing all six k5 SKU files:

| Bytes | What | Why it differs |
|---|---|---|
| 142 | the gyro's second sensitivity axis | **Their format cannot express it.** The pad ships (25, 20); `MotionMapTypeJoystick` holds a *single* `Sensitivity`, read as `Math.Max(data[4], data[5])` and written back to both axes. A round trip through Space Station flattens the two to 25, in any version of the file. Structural, not stale data |
| 154 | the trigger-motor enable, for motors an Apex 5 has none of | **Authored, not read.** Within one Space Station release the files for DeviceType 128, 129, 133 and 134 say "disabled" and those for 135 and 136 say "enabled" — same model. The pad holds 0 |
| 776..786 | ten bytes of title padding | The pad zero-fills the title field to 786 and leaves 786..790 at 0xFF; their emitter copies the title into an 0xFF-filled buffer and pads with nothing. A convention, and both readers strip both fillers |

A further mismatch is intentionally treated as a validation failure:

**All six Apex 5 SKUs are one profile.** 128, 129, 133 and 134 emit a byte-identical blob and
135/136 differ only at 154 -- so one k5 factory blob covers every edition, and the one committed
here, read off a DeviceType 128, is it. The files themselves differ by up to 2 KB and almost all of
it is `LedConfigBean`, which is **not in the blob**: factory brightness is 20 on the base model and
100 on the Eva edition. That is why the Apex 5 single-slot reset preserves the separate RGB settings. On this model,
matching Space Station, whose restore also writes the LED config over 168/169, would mean shipping
one LED blob per model, and a single k5 one would put the base model's lighting on every themed pad
that restored a slot. The ten legacy LED bytes that *are* in the blob, at offset 3, are identical
across all six.

**k5/f5 bean differences.** Comparing the k5 and f5 beans field by field yields 494
leaf fields, of which 336 are inside `LedConfigBean` and irrelevant, and **21 differ** among the
rest -- a different factory stick bank (`2d 3a 47 54 ...` against the Apex's `4b 57 64 70 ...`),
different trigger values (51/114 against 30/80), an extra key-table entry at index 20, the
`ProtoVersion` and `DataVersion`, and the macro-cycle block replaced by a single field, which is
the 3.2 move showing up in the bean.

**Factory-blob provenance.** The k5 blob was read from hardware and has the same measured-device-state
standing as `flydigi/ds5_usb.py`; the f5 blob is `default_mapping_130.dat` processed by the translator
above. They therefore have different evidence status: the Vader blob is exactly the state Space
Station writes during a slot restore, not a measurement of factory Vader flash. Matching that
reference restore is the implementation standard. `factory_config.py` records this distinction.
[NOTICE](../../NOTICE) documents the source and the fact that neither blob is claimed as original
project work; the committed translator makes the f5 derivation reproducible.

The f5 blob differs from the k5's in 37 bytes: `ProtoVersion` 770, a different stick bank
(`45 58 71 84 ...` against `50 62 75 87 ...`), different trigger travel and trigger-motor values,
the trigger motors enabled, and the macro regions at 230 and 820 left at 0xFF because a v3.2 profile
does not have them.
