# Horizon pedal effects in Flydigi 5.0.2.12

This trace follows one accepted Data Out packet through the pedal selector, the
motor tick, and the eight 1 kHz samples written for each trigger. Addresses are
x64 RVAs in the [pinned engine](xhaptics.md#release-evidence). The comparison
uses stock Balanced and Enhanced from FH6 `3230.zip` revision `2026082001`
and Go at `3651f8a` / `29caafe`. Current results for wheel-lock release and
independent LT/RT cursors are in the [post-fix replay](horizon-effects.md#mixer-verification-after-the-fixes). The corresponding FH4 and FH5 settings match.
For the combined trigger column and grip arbitration, see the
[effect audit](horizon-effects.md).

## Packet decisions

`210ac0` produces an ordered candidate list and two views per pedal. `2105b0`
adds the candidate, fills an empty default (`off`), and can fill the secondary
view while skipping `gear_shift`. The caller also builds some candidates inline.
The adapter subsequently changes or drops decisions before it installs a motor
slot. The Go [pedal mixer](../../xhaptics/forza/pedals.go) keeps the state needed
for waveform output. It does not expose equivalent candidate lists.

| Native RVAs | Decisions and stock reachability | Go correspondence |
| --- | --- | --- |
| `210b4e–210d16`, `210d1c–210dc3` | A menu frame returns `off` decisions and clears packet state. In race, four-wheel reductions take the greatest absolute slip ratio and combined slip. | `Pedals.updateShift`, `wheelspin` and `WheelLock.strength` handle the packet. The motor guard survives menu transitions. |
| `210dc3–2110a5` | On a change from a known gear, set the packet deadline. A pedal must exceed 5 and the debounce is 150 ms for an audible request. The LT/RT switches and current pedal independently select gain on each side. The raw candidate can still carry zero gain. Balanced enables both switches and uses 185 ms. Enhanced disables both. | `Pedals.updateShift`, `TickAt`. Shift acceptance in the motor adapter is separate from packet debounce. Changing gear on consecutive packets at timestamp zero exercises the adapter's initial timestamp test. |
| `2110ab–2111ca`, `2111cd–2112cc`, `2112cd–2113c6` | ABS in Balanced needs brake ≥70, speed ≥12 km/h, and either slip measure ≥1. Wheel lock has a separate continuous strength and can start below the ABS brake threshold. The tire-limit audit uses the larger of the two normalized slip measures and a threshold of 0.55 after the brake/speed gate. Enhanced uses brake 90 and 18 km/h for the audit, with ABS off. Wheel lock and the audit are enabled in both. | The [wheel-lock generator](../../xhaptics/forza/lock.go) supplies LT. With either stock preset an ABS bank loop never owns the output. In Balanced, satisfying ABS's slip and pedal gates implies positive wheel-lock strength. The native motor adapter picks that procedural effect. `brake_tire_limit` is an audit candidate. |
| `2113c6–211588`, `212127–2122dd` | LT and RT use separate hysteresis latches for `end_wall`. A fresh press engages at 250, a latched press stays engaged at 200 and releases at 199. The LT `cmove` at `2113d7` selects the threshold. RT uses a jump and a `setae`. Both profiles take these paths. | Candidates only. `end_wall` has no waveform descriptor in `214ab0` or generator in `216450`. |
| `211588–211b16`, `2122dd–2123f4` | Both profiles calculate brake and throttle resistance. `210950` returns the low force below the deadzone, otherwise scales a clamped position between the configured forces using the profile exponent. Balanced adds the handbrake bonus when the handbrake byte is positive. Both profiles disable the static brake wall. The standalone handbrake candidate requires brake resistance to be disabled. | Resistance, static wall and handbrake bonus do not start a trigger waveform in this mode. This also explains why the stock file can truthfully enable brake resistance while LT samples are neutral. |
| `211b16–211c43` | Balanced considers `idle_buzz` at speed <5 km/h and throttle 1 through 64 inclusive. The integer clock remainder alternates raw gain 1 and 1/30 on a 500 ms period. At exactly 250 ms the low half starts. Enhanced disables it. | No sampled `idle_buzz` slot. The separate grip idle path is outside this selector. |
| `211c4e–211dba`, `1fac77–1facc0` | Balanced starts the raw `rev_limiter` hold at throttle ≥50 and ratio ≥0.98, **or** throttle ≥204, handbrake >16 and speed <1 km/h. The raw 120 ms deadline expires at equality. Motor eligibility checks the separate redline latch. Enhanced disables the limiter. | `Pedals.Update` uses accelerator >5 and its redline/hold for motor playback. It omits the low-speed handbrake candidate. At 1,200/8,000 RPM, gear 1, 0.36 km/h, zero wheel rotation, throttle 204, handbrake 17, native selects `rev_limiter` then drops it. With throttle 203 or handbrake 16 the raw winner is `throttle_resistance`. The motor output agrees on those inputs. |
| `211dbf–212127`, `2106d0–210901` | Drive 0 uses front wheels, 1 rear, and other values all four. An eligible driven wheel with nonzero puddle rejects wheelspin. Absolute surface rumble >0.10 also rejects it unless the strip flag is set or rumble is in [0.22, 0.28]. Balanced considers spin from throttle 50. At ≤30 km/h and throttle ≥200, launch needs combined slip ≥0.65 or speed <10 km/h and rotation ≥30. Otherwise speed <5 uses rotation ≥30, and speed ≥5 uses combined slip ≥1.6 for `wheelspin_tarmac`. The reductions use absolute driven-wheel values. Enhanced disables both spin paths. | `Pedals.wheelspin` uses the common bank with a distinct gain target for each stock label. |

`212496` and `21255a` call `210080` on the two pairs of preliminary choices.
At `2100cc–210137`, a `gear_shift` with nonpositive gain falls back to the
non-shift choice on that side. A `wheel_lock` candidate replaces the LT choice
with a freshly computed strength and gain clamped to 1.25. An `abs` or
`wheel_lock` choice with brake ≤5 is cleared. On RT, `210337–2105a4` searches
for `launch_spin` first, then `wheelspin_tarmac` when launch is absent. Enabled
launch requires both spin switches and uses its own gain clamped to 2. A
matching disabled spin choice is cleared. The motor redline flag is calculated
separately at `1fc987–1fcac2` from race state, accelerator >5 and bounded RPM
ratio. It extends an existing deadline with the greater of the old and new
values. This is the flag that removes the handbrake-only limiter described
above. Waveform eligibility (`216450`) then accepts wheel lock or a name found
in the fixed descriptor bank. When the motor redline flag is set and no other
waveform owns RT, `1fad20–1fadd3` installs `rev_limiter`. If a spin slot is
already active, `216010` distinguishes a delayed zero-level start from a live
loop. The live slot keeps priority over the limiter at `1fae32–1fae69`.

## Wheel-lock strength and oscillator

`212640` checks brake and minimum speed. It divides each four-wheel absolute
slip maximum by the corresponding threshold (minimum divisor 0.001), then takes
the larger result. Wheel slowdown uses `1 − slowest / fastest`, with an absolute
rotation and a 0.001 floor on the fastest wheel. The configured rotation
threshold is clamped to [0.1, 12] and scaled to `k` in [0, 1]. For `S(x, a, b)`,
clamp `(x-a)/(b-a)` to [0, 1] and apply `t²(3−2t)`.

| Input | Response |
| --- | --- |
| Larger normalized slip | `S(slip, 0.75−0.30k, 1)` |
| Wheel slowdown | `S(slowdown, 0.85−0.25k, 0.98)` |
| Brake | `S(brake/255, 0.12, 0.75)` |
| Strength | Clamp `brake response × (0.7 × slip response + 0.3 × slowdown response)` to [0, 1]. |

`2127b6`, `2127c5` and the later conditional moves implement the bounds. The
smoothstep fallback at `2127f6` would require `0.75−0.30k ≥ 1`, impossible with
the preceding clamp. The empty-range arms at `2126f5` and `212874` compare
pointers 16 bytes apart in fixed four-wheel input. `WheelLock.strength` uses the
same reductions and smoothsteps. A moving car with equal wheel speeds and no
slip has no lock. Slowing one wheel to zero can produce lock solely from the
30% slowdown term.

`213670` updates an existing lock from the packet. `213820` changes the motor
slot. While active, a positive target above the level requests a 25-sample
attack. A zero target starts a 60-sample release. A target ≤0.45 rearms the
transient, and a subsequent target ≥0.6 triggers its 25 samples. `216f50` picks
attack, release or the target directly. It maps level through five response
points, applies twice the gain (clamped to 1.25) and caps amplitude at 127.
The 80 Hz oscillator includes a third harmonic during the transient, advances
at 1 kHz and resets its phase when release finishes. `215d50` clamps to a byte
and rounds half to even. Go's `WheelLock.setTarget` and `Tick` follow these steps.

## Sampled effects, pre-emption and clocks

| Native RVAs | Stock behavior | Go correspondence and evidence |
| --- | --- | --- |
| `2132f0`, `213490`, `214970–214aa0` | Packet-side maintenance can update an existing current/saved spin slot or current lock. Full motor application visits each side separately. Multiple datagrams can therefore change an envelope before the next eight samples are rendered. | `Pedals.Update` queues intermediate targets and `TickAt` applies them before the final target is selected. `shift-between-ticks`, `spin-rearm-during-brake-shift` and `lock-before-brake-shift` exercise separate packet and output clocks. |
| `1fa7ca`, `213820–21414e`, `216a9a–216b34` | Balanced's shift guard is 218 ms, the packet request is 185 ms, and the finite clip is 210 samples. Installing a shift can save the wheel-lock phase, envelope and transient. For wheelspin, active and saved slots share waveform identity across launch and tarmac, with distinct handling for interruption, release and natural shift completion. The side-specific restore at `216b26` requires a saved slot. | `TickAt` uses the guard, latched sides, latest request and sample cursor. Output advances by eight even after a long wall-clock gap. The next eligible output tick reselects a cached pedal effect if the shift finishes between packets. A direct wheelspin return from an interrupted shift retains its cursor with a minimum eight-sample delay. Enhanced never enters the pedal shift path. |
| `21414e–214277`, `214324–2143ed` | Native can save a limiter/ABS bank cursor, indexed by effect family and side, when that family remains eligible and a spin or shift displaces it. A returning family consumes the saved cursor. Stock RT can exercise the limiter family. ABS playback is excluded by the preceding stock decisions. | `Pedals.rev` retains the limiter loop while a higher RT request owns output and clears it when its own motor request drops. The `limiter-before-brake-shift` and limiter/spin overlap schedules exercise takeover. |
| `214ab0`, `214f40`, `216450`, `2164b0–216789` | The dispatcher recognizes procedural `wheel_lock` or a bank descriptor. The generic builder also has a unity-gain raw copy route, excluded by the stock normalization flag and Balanced gain 1.2. A finite gear shift is built by applying gain to 176 source bytes, round-to-even pair averaging, peak normalization if required, and a 25-sample delay. Its minimum body is 88 samples. The pinned limiter and wheelspin banks have 96 and 200 bytes. | [`Samples.GearShift`, `Samples.Loop` and `Loop.Tick`](../../xhaptics/forza/samples.go). The [helper checker](../../tools/check-xhaptics-forza) separately compares 36 duration/gain combinations and 30 bank/gain combinations, including direct helper inputs outside these presets. |
| `216789–216a43`, `216b34–216cc9`, `216d10` | Wheelspin starts after 25 samples, ramps up over 40, and releases over 60. Resuming a saved loop has its own attack/delay. Gain uses the moving envelope, a bounded peak and normalized scaling when doubled gain would exceed 127. The finite clip finishes or the loop wraps. A fully released wheelspin slot is cleared. `216d10` advances the two slots and returns activity even for active neutral samples. | `updateSpin`, `Loop.Tick`, `TickAt`, `Pedals.active`. The `wheelspin` alias in Go names the common bank. Stock packet classification emits `wheelspin_tarmac` or `launch_spin`. |

**Motor-output difference.** Establish LT wheel lock in gear 3 for twenty 8 ms
packets and ticks at 23 m/s, brake 205, slip ratio 2, throttle 0. Change to gear
4 at 0 ms while still braking, send brake 0 at +100 ms, and defer output until
+220 ms. Then continue packets and ticks every 8 ms. Native never installed
`gear_shift` in the LT slot before the guard expired. At `2146b1` it starts the
release on the still-current lock. Go sets `lockPaused` in `Pedals.updateShift`
as soon as the shift datagram arrives. Five Balanced trigger reports differ.
Adding a motor tick at 0 ms installs the shift and the control agrees. Enhanced agrees
in both schedules. The two cases are `lock-stalled-before-first-shift-tick` and
`lock-with-first-shift-tick` in the [audit runner](../../tools/audit-horizon-effects).

### Saved-slot transitions

The Windows motor manager begins at adapter offset `+a18`. Its current LT and
RT slots are at manager offsets `+80` and `+118`. Each slot stores the bank
pointer at `+0`, cursor at `+8`, effect string at `+28` and completed byte at
`+48`. An LT lock has a procedural oscillator in this same structure. Its level,
release count and phase are at `+74`, `+7c` and `+80`. To reproduce the observations
below, sample these fields before and after each call to `Racing.reports(t)` in
the [native replay harness](../../tools/trace-xhaptics-forza). Inspect three
separate kinds of saved state at the following manager offsets.

| State being saved | Native transfer | Observed stock transition |
| --- | --- | --- |
| Wheel lock | `2140b2–214101` copies LT phase, level, armed state and transient counters. Flag `+33c` owns the copy. A new LT lock consumes the flag at `213a63–213adc`. RT has the symmetric copy at `+33d`. | From steady brake 175 and all-wheel slip 2, the pre-shift LT level was 0.680 and phase 5.027 radians. Installing a both-pedal shift set the LT save flag. Restoring the lock resumed this phase. An off request left the flag set for a later lock. Stock did not create an RT wheel lock. |
| Launch or tarmac spin | `213e0e–213e33` stores the RT slot at `+248`, preserves the cursor, resets level and delay, and arms a 60-sample attack. Flag `+2e1` owns it. `213f04–213f26` restores it directly from an interrupted shift with a delay of at least eight samples. `216b26–216b30` can also restore it on the final shift block. | Tarmac at cursor 135 before a shift returned as `launch_spin` at cursor 135 when interrupted at +218 ms. The eight-sample block paid the restore delay. The next block advanced to 143. On natural completion with the same destination, `216b2b` restored cursor 135 during the +208 ms block. The +216 ms block advanced to 143. A saved copy no longer owns playback when its flag clears. |
| Limiter | `214249–21426f` saves a bank cursor by side and effect family, guarded by motor eligibility. `2143b3–2143e5` restores and clears its flag. For stock RT limiter the cursor is `+2f0` and the flag `+309`. | A limiter at cursor 64, displaced by an RT shift, stayed at 64 while the shift played. With the limiter still eligible the first restored block ended at 72. Losing eligibility during the shift cleared the flag. Direct limiter-to-tarmac also saved 64 when the redline hold was still active. The LT limiter and ABS cursor families had no stock playback witness. |

The Balanced matrix crossed **eight starting states with the same eight end
states**. LT was clear or locked. RT was RPM fallback (no sample slot), limiter,
launch or tarmac. Each run established its starting state with twenty packets
and motor ticks 8 ms apart. Brake was 0 or 175, throttle 72 for fallback and
limiter, RPM 7990 for limiter, and throttle 250 with rear combined slip 2.4
for spin. Launch used 4 m/s, tarmac 23 m/s. Locked inputs also had all-wheel
slip ratio 2. Starting gear was 3.

* A direct packet transition changed both inputs at 0 ms while remaining in
  gear 3. Four additional schedules changed to gear 4 at 0 ms, supplied the
  destination inputs at +100 ms, and rendered at either +217 or +218 ms, with
  and without a motor tick at 0 ms. After this delayed tick, output ran every
  8 ms. New destination packets resumed on the second following tick. These
  320 schedules covered both sides of the 218 ms guard and the case where the
  shift had never owned a slot.
* Sixty-four additional runs kept both clocks at 8 ms, changed gear at 0 ms
  and applied the destination at +96 ms. Native `216b2b` restored the saved
  RT spin in all 32 cases that started in launch or tarmac. `213adc` restored
  an LT lock in all 16 cases that started and ended locked. Four limiter-to-
  limiter cases restored the cursor. Every controller report matched Go in
  these 64 runs.
* Of the 320 direct/delayed runs, the only trigger differences were 16 cases
  that started locked, ended with no lock, and omitted the first shift tick
  until +218 ms. They reproduced the premature `lockPaused` described above.
  Eight runs also differed on grip bytes after leaving lock plus launch for
  fallback or limiter. Those bytes are outside the pedal slot. Ten Enhanced
  controls exercised each schedule in both directions between lock plus limiter
  inputs and unlocked tarmac inputs. They generated only LT lock and its
  release, with every saved-slot flag clear.

### Independent shift cursors after menu re-entry

**Balanced can finish the shift on one side while the other is still playing.**
The baseline Go mixer shared `shiftIndex` between LT and RT. The native player has a
cursor and finished byte on each side. The difference is visible when a menu
frame resets packet debounce between motor ticks and the two pedals are then
released and re-pressed at different times.

Use the cruise baseline, brake 140 and throttle 72, with no wheel slip. Times
below are relative to the first shift. A single initial gear-3 packet and motor
tick at −8 ms suffices.

| Time | Input or output | Native LT / RT cursor after the motor tick |
| --- | --- | --- |
| 0 ms | Change to gear 4 with both pedals held and render once. | `8 / 8` |
| 40, 48, 80 ms | Send menu in gear 4, resume race in gear 4, then change to gear 5. Keep both pedals held. Defer motor output. | The menu clears the packet classifier's 150 ms debounce. The new packet shift remains eligible through +264 ms. The first motor guard still expires at +218 ms. |
| 216, 224 ms | Release only the throttle at +216 ms and render at +224 ms. | `16 / empty` |
| 232 ms | Re-press throttle and render. | `24 / 8` |
| 240 to 424 ms | Render every 8 ms without another datagram. | At +424 ms LT is complete at 210, while RT is at 200. |
| 432, 440 ms | Continue output. | LT stays complete at 210 and returns eight neutral bytes with activity clear. RT advances to 208 and then finishes at 210. At +448 ms both slots are clear. |

`215f40` tests the selected side's name, finished flag and cursor against the
buffer length. `1fa79f–1fa7b4` tests both sides. With neither side live,
`1faa39–1faaef` substitutes the non-shift decisions before rendering. With
RT still live, `1faa31–1faa33` retains the shift choices, so LT reaches the
completed-slot early return at `21656c`. This exercised both successors of
that instruction through the normal packet and output entry points. At +232
ms Go had `rightShiftActive=true` and a shared cursor of 24. It could not play
RT's independent restart from sample zero.

On `3651f8a` / `29caafe` this schedule differs on 14 of 37 controller reports,
with nine differences in trigger samples and twelve in the selected-side mask.
The counts overlap. Supplying packets every 16 ms after +232 ms shortens the
stale request and still gives five differing reports. At `6211e8f3cd` both
variants differ on 32 of 37 reports. A motor tick during the menu, omitting
the menu, or using Enhanced makes the minimized current comparison agree.

An additional 48 Balanced runs varied menu and second-gear times, which pedal
was released, and the re-press delay. All 24 with menu **between** motor ticks
produced separated cursors, and the native completed-slot guard was taken 96
times in total. The 24 with a motor tick during menu matched Go. Seventy-two
other successive-shift runs crossing 149, 150, 185 and 218 ms without menu
kept both live shift cursors synchronized. Sixty-three single-side completion
runs exercised delayed and accelerated output, with all native reports matching.
These are finite transitions over the stock families. Longer sequences can
combine state retained from more than one earlier interruption.

## RPM fallback

`1fbca0` returns neutral samples for disabled RPM. When enabled in race, its
target frequency is `40 + 40 × RPM ratio`. Piecewise-linear curves compute base
amplitude and the scale relative to the reference engine. `1f7230` clamps the
curve endpoints and floors the interpolation span at 1e-6. A reference level
≤1e-6 uses the engine curve divided by 8. The ratio scale is bounded to [0, 2].
At `1fc0ef–1fc150`, PI ≥900 gives the high boost and 700–899 the middle boost.
With PI zero, class ≥5 or ≥3 selects those same groups. Lower positive PI uses
the base gain regardless of class. Amplitude and modulation boost ramp with
RPM, and `1 − 0.32 × ratio^1.4` tapers the amplitude. Go's
[`RPM.target` and `RPM.Tick`](../../xhaptics/forza/rpm.go) implement these choices.

Menu and competing right effects target zero amplitude. The last frequency
and modulation targets survive menu frames. Motor ticks smooth frequency with
a 60 ms time constant and amplitude with 80 ms. Two oscillator phases advance
through the eight samples. Balanced can also mix RPM into a shift after 113
elapsed samples. A brake-only shift has a distinct suppression rule while its
guard lasts. Enhanced keeps RPM disabled. The native 18-tick quiet counter at
`1fb2f3` can be armed only when a shift crosses the end of a clip of length
≤113. Balanced's clip has 210 samples and Enhanced never starts a pedal shift.
This accounts for the single-sided counter checks at `1fbcf5`, `1fc168` and
`1fc28f` under these presets.

At `1fc3ee–1fc489` the engine subtracts 9.9e-7, converts to single precision,
clamps to the byte range, and resolves exact halves by parity. From a fresh
Balanced engine at maximum RPM 8,000, send one standard cruise packet with
RPM 1,879.49402 or 2,143.33789 and render one block. Sample index 6 is exactly
128.5 or 129.5 before rounding. Native and Go return 128 and 130. Both parity
outcomes were observed at `1fc489`. Unordered floating-point arms at `1fc472`
and `1fc487` cannot fire for those bounded finite quantities.

## Boundary replays and remaining branch outcomes

The following schedules use the FH6 `cruise` datagram and a fresh engine per
case. Unless specified, start at 1 s, send a packet then render at the same time,
and repeat every 8 ms. `speed` in the packet is m/s. The thresholds stated
above use km/h. Unspecified fields retain their cruise defaults. The fourteen
boundary schedules produced 4,638 matching motor ticks across both presets.
A separate 40-run limiter takeover sweep produced 3,560 matching motor ticks.

| Decision | Variations used to exercise it |
| --- | --- |
| PI and class | Set `(class, PI)` to `(0,0)`, `(2,0)`, `(3,0)`, `(4,0)`, `(5,0)`, `(5,699)`, `(5,700)`, `(1,899)`, `(1,900)`. For each pair send RPM 0, 2800, 4400, 5600, 7200, 7950 twice. The single-block half-even cases above use a fresh engine each. |
| Brake and lock | Cross speeds 0, 11.9, 12.1, 17.9, 18.1, 90 km/h with brakes 1, 30, 31, 69, 70, 89, 90, 200. Try all wheel rates 40 and one rate 8, and slip 0, 0.1, 0.5 or 1.1. Isolate combined slip from slip ratio with `(0,1.5)` and `(1.5,0)`. With both slips zero, brake 150 and speed 30 m/s, change the first wheel's rotation through 40, 30, 12, 8, 2, 0 while the other wheels stay at 40. This reaches the rotation-only term at `2128fd`. |
| Driven-wheel surface | Use drive types 0, 1, 2, throttle 255, speed 4 m/s, combined slip 2.6 and rotation 40 on all wheels. Change one wheel at a time through surface 0.099, 0.10, 0.101, 0.219, 0.22, 0.28, 0.281, 0.8, −0.25, each with strip flag clear/set. The ordinary `puddle` and `slip` cases cover water. |
| Launch or tarmac | Cross speeds immediately below, at and above 5, 10 and 30 km/h with throttle 49/50/199/200, rotation 29.99/30/30.01 and slip 0/0.649/0.65/1.599/1.6. To change gain on a playing slot, hold gear 3, rear drive, rear combined slip 2.4 and all-wheel rotation 45. Send 45 ticks at 4 m/s and throttle 250, then 52 at 20 m/s and throttle 100, then 16 back at the first state. This takes the falling-target branch without a release counter at `21685a`. |
| Pedal latches | Per gear, sweep both pedals through 0, 198, 200, 249, 250, 255, 249, 201, 200, 199, 0. At rest with RPM 900 and throttle 32, send packets/ticks at 1, 1.249999999, 1.25, 1.250000001, 1.499999999 and 1.5 seconds to hit both sides and exact equality of the idle half-period. Sweep throttle 203–205, handbrake 15–18 at speeds 0, 0.36, 1 and 1.1 km/h for the raw limiter override. |
| Limiter pre-emption | Start with 23 ticks at RPM 7990, throttle 72, gear 3. For nine ticks apply an RT gear shift, LT gear shift (brake 140, throttle 0), both-pedal shift (brake 140, throttle 72), launch (4 m/s, throttle 250, rear slip 2.4), or tarmac (23 m/s with the same throttle/slip). Hold 23 more ticks, either as-is or with RPM 2500 and throttle 0. Restore the original limiter stimulus in the current gear for 47 ticks. Repeat with all packets delivered and motor ticks 24–30 and 32–50 omitted (zero-based). This crosses release, reacquisition and expiry during a stalled motor. |

The 126 standard schedules per preset, the additional boundary schedules and
the minimized menu re-entry cases produced the following **conditional-jump** counts. Each row partitions the
static jumps of that function. The [full audit runner](../../tools/audit-horizon-effects)
also catalogs `cmov` and `set` and records witnesses by preset. The counts here
exclude those instructions and any forced processor-capability experiment.

| Native function | Both successors | One successor | Instruction unvisited |
| --- | ---: | ---: | ---: |
| `210ac0` pedal selector | 71 | 22 | 12 |
| `212640` wheel-lock strength | 8 | 3 | 1 |
| `1fbca0` RPM | 22 | 9 | 0 |
| `2164b0` pedal sample rendering | 46 | 21 | 8 |

* The selector's unvisited instructions at `2116b7–2117a6` belong to static
  brake wall, and `211a24`/`211a2f` to the fallback with brake resistance off.
  The remaining three, `2114fd`, `211992` and `21225a`, follow a comparison of
  the fixed candidate name's length with the ten bytes of `gear_shift`. Those
  call sites add `end_wall` or `brake_resistance`. The one-sided instructions
  include fixed profile switches, fixed four-wheel input, candidate-vector
  capacity checks, and name guards. At `212226`/`2122c1`, `off` is the only
  available three-character RT default in these stock traces.
* The wheel-lock strength row's four outstanding instructions are accounted
  for by the fixed arrays and bounded threshold above. In RPM, `1fbf25` and
  `1fbfdf` free populated curve storage, `1fc356` tests a fixed eight-byte
  destination, and `1fbceb` checks suppression while RPM is disabled. Neither
  stock profile combines disabled RPM with an active sampled right effect.
  The other single-sided RPM checks are the short-shift counter and unordered
  rounding guards described above.
* In the sample renderer, `2165df`, `2167d1` and `216b5f` test the bare
  `wheelspin` alias after a length-nine check. Stock emits the longer names.
  `216c6d`, `216c7e`, `216caa` and `216cbb` are allocation size/alignment
  checks after moving and clearing a slot. The remaining unvisited jump,
  `2166b5`, is the vectorized peak-search loop. In a separate controlled run
  setting the native CPU capability at `395810` to 2, both successors of
  `2166b5` and the scalar-remainder check `2166e0` executed. The full output at all
  330 motor ticks in those six schedules per preset matched the scalar run.
* Remaining single-sided sample-player conditions include spin name and attack-counter guards, normalization
  mode (`2168b2`), and source/finished flags (`216aab–216af5`). The pinned
  redline and spin banks have respective peaks 32 and 23. With stock gains
  neither reaches the `2 × gain × peak > 127` peak-limiter arm at `216920`.
  A direct helper call with gain 4 does exercise peak limiting. Only the
  generated `gear_shift` uses the non-looping clip path in stock playback. Its
  length of 210 leaves two samples in the last eight-sample block. `216ab3`
  therefore marks it complete inside the block. The path at `216ac4` would
  mark a clip that ends exactly at the block boundary.
  Allocator failures, corrupt slot structures and all possible
  interleavings of saved slots have no independent native-versus-Go proof.

The comparison covers native packet decisions, slot behavior, sample math and
complete controller reports for the stated inputs. A neutral motor report
alone cannot distinguish an absent candidate from one that the adapter drops.
