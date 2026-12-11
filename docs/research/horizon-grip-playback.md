# Horizon grip playback in Flydigi 5.0.2.12

This trace follows an accepted Horizon datagram from the grip selector into the
left and right grip samples. The [effect audit](horizon-effects.md) identifies
the executable, archives and Go revisions. Addresses are hexadecimal RVAs in
that executable. The state comparisons below used FH6 archive `3230` with its
unmodified Balanced and Enhanced presets. Each motor tick produces eight
samples per side at 1 kHz. The [post-fix replay](horizon-effects.md#mixer-verification-after-the-fixes)
checks the corrections to the quiet shift tail and held ABS speed.

## Receipt and playback slots

| Windows routine or state | Behavior | Go implementation |
| --- | --- | --- |
| `1fc560` → `208d20` | On a race packet, cache the vehicle and its clamped target RPM ratio. A first packet or an unducked engine amplitude ≤0.5 snaps the smoothed ratio to the target. A menu packet clears the race flag and preserves the vehicle values. The enable decision samples the strike and guard counters on receipt. | [EngineBed.update and advance](../../xhaptics/forza/bed.go), [Grips.Update](../../xhaptics/forza/grips.go) |
| `202d20` → `205e30` | Submit the selected event with its speed, suspension, side weights and duration. Separate slots hold body pulses, rough road, puddle, strip and impact. Copying a candidate and actually playing it occur on different clocks. | [Grips.Update](../../xhaptics/forza/grips.go), [road.update](../../xhaptics/forza/road.go), [surfaceEffects.update](../../xhaptics/forza/surface_effects.go) |
| `2054f0`, `205630`, `20e0c0`, `20e490` | The first two recognize impact and slip/brake body labels. The latter two map a label to its output switch and gain. Rough-surface output controls the synthesized strip as well. Both presets play strip, rough road, puddle, style-2 tire slip and the common strike. Balanced additionally plays grip ABS and wheel lock. | [NewGrips and outputEnabled](../../xhaptics/forza/grips.go) |
| `206a09` in `205e30` | Wall hit, smashable collision, landing and suspension hit all become the same bilateral strike. The slot overwrites the candidate's directional strengths with 1 on each grip and clears lower-priority slots. An existing shift retains its cursor. | [impactPlayback.start](../../xhaptics/forza/impact.go) |
| `1fc560` → `20e860` | A qualifying gear change installs a new shift after the grip event is submitted. The strike latch can veto a simultaneous shift. The shift cursor, phase and duration restart together. Engine ducking lasts for the primary length plus 180 samples. | [Grips.updateShift](../../xhaptics/forza/grips.go) |
| `20eff0`, `20e9f0`, `20d2d0` | On a motor tick, choose the live slot, render, apply impact recovery, apply the transition fade and save the last samples. A menu clears effect slots and holds through `20e9f0`. Wet handover and dry rearm issue the broader grip reset at `20d2d0`, including engine and contact phases. | [Grips.Tick and ResetOutput](../../xhaptics/forza/grips.go), [Mixer.Tick](../../xhaptics/forza/mixer.go) |

The slot order in both presets is strike, strike guard, shift, puddle, strip,
rough road, body pulse and engine. The shift itself has two rendering modes.
During its tail it renders the engine and adds the shift, still ahead of the
other slots. The unit of a counter matters when comparing state after a stall.

| Grip-object offset from adapter + `d58` | Meaning |
| --- | --- |
| `+148`, `+1b8`, `+1dc/+1e0` | Current event, working copy, working left/right weights |
| `+228/+6e4`, `+298/+6e8`, `+308/+6ec`, `+378/+6f0` | Body, rough, puddle and strip records paired with their remaining motor ticks |
| `+3e8/+798`, `+7a8`, `+7ac` | Strike record and remaining ticks, guard milliseconds, latch |
| `+6f4`, `+700`, `+720`, `+724..727` | Recovery milliseconds, previous rendered label, remaining fade samples, two saved start bytes and two last-output bytes |
| `+760/+764/+768/+76c` | Shift remaining samples, duration, primary duration, next sample index |
| `+458/+460`, `+478`, `+488`, `+4d0`, `+4e8` | Target/smoothed RPM ratio, amplitude accumulator, main carrier phase, electric mix, electric qualification milliseconds |

## Engine, shift and strike

* **Combustion.** `205700` slews the normalized RPM ratio by at most +0.064 or
  −0.0132 per motor tick. `208ab0` interpolates the RPM curve, and `208c00`
  supplies its cylinder-dependent shaping. `208ea0` advances the drive, idle
  and electric oscillators when rendering. The stock cylinder groups are 1–4,
  5–7, 12–15 and the default group. In particular, the first two have zero
  idle amplitude. The idle eligibility test uses positive cylinders, normalized
  RPM ≤0.24, speed ≤3 km/h and throttle byte ≤20. Frequency, amplitude and
  ducking each maintain state across ticks. [Engine bed](../../xhaptics/forza/bed.go)
* **Electric.** A positive car ordinal, zero cylinders and maximum RPM ≥1,000
  add 8 ms per eligible tick, capped at 250 ms. From zero, the 32nd eligible
  tick starts blending toward the 375 Hz motor. Disqualification immediately
  resets the qualifier. The blend decays using the last electric level. The
  electric or idle blend crossing 0.5 changes the rendered label and fade
  eligibility. [EngineBed.blendElectric](../../xhaptics/forza/bed.go)
* **Shift.** `20c7f0` compares the cursor with the primary duration at block
  entry. The primary advances the bed envelope while holding the bed's
  oscillator phases. Its bilateral shift replaces the grip waveform. The
  tail adds a reduced shift to a freshly rendered bed. Balanced lasts 185
  samples with a 100-sample primary. At eight samples per tick the cursor
  enters the first tail block at 104. Enhanced lasts 80 samples, all primary.
  Individual shift synthesis stops at the actual duration. [Shift playback](../../xhaptics/forza/grips.go)
* **Strike.** `209490` renders a 160-sample strike. Samples 0–10 slew toward
  the positive target and 11–27 toward the negative target. Samples 28–95 use
  the engine's impact table. Samples 96–159 synthesize the decaying tail.
  Then `20eff0` suppresses both grips for 480 ms, advances the engine envelope
  through the guard and arms a 420 ms recovery at `20f688`. With a shift
  interrupted at cursor 32, the first post-guard motor tick advances the
  cursor to 40 at `20cd05` and recovery to 412 at `20ff1b`. The bed's impact
  mute lifts on the next eligible telemetry receipt. On the fixed mixer this
  ordering holds with 8, 16, 24 and 32 ms between packets in the checked
  schedules. [Impact](../../xhaptics/forza/impact.go), [grip dispatcher](../../xhaptics/forza/grips.go)

### Reproduced difference at very low amplitude

Use `quiet-bed-shift` and `quiet-bed-control` from the [directed
schedules](../../tools/horizon-audit/scenarios.py). The starting point is the
[cruise datagram](../../tools/trace-xhaptics-forza) with cylinders fixed at 4.
Receive a packet immediately before each of 110 motor ticks, 8 ms apart,
starting at 1 s. The table uses zero-based motor tick numbers. Scalar speed
is the datagram field in m/s. All unlisted fields retain their cruise values.

| Ticks | Gear | RPM | Speed | Throttle byte |
| --- | ---: | ---: | ---: | ---: |
| 0–29 | 3 | 1,200 | 0 | 0 |
| 30 | 4 | 1,200 | 0 | 12 in the shift case, 0 in the control |
| 31–64 | 4 | 1,200 | 0 | 0 |
| 65–109 | 4 | 4,500 | 23 | 72 |

At tick 43, Balanced starts the first tail block. The Windows comparison at
`20c8af` sends execution to `20c8b3`, which sets the force argument for the
call to `208ea0` at `20c8ba`. Its low-amplitude test at `208f87–208f91`
therefore permits oscillator advancement. After that tick the Windows main
phase at grip `+488` is 1.71102 radians. Go's ordinary
`EngineBed.advance` path at effective amplitude ≤0.5 leaves it at zero.
The RPM ratio, amplitude, shift cursor and duration agree. Tick 65 is the
first different output when the bed becomes audible. The last left and right
internal samples are 128 on Windows and 129 in Go. All 45 remaining ticks
differ on the grip waveform with linear grips. The trigger samples and mask
agree. With rotary grips, the internal phase still differs and the differing
grip bytes can appear in the inactive grip columns of a trigger report.

Enhanced and the no-throttle control match. The same 110-tick difference was
reproduced on `6211e8f` and the mixer at `3651f8a`. In a temporary comparison
build, advancing the bed oscillators during the forced tail removed all 45
differences from this schedule.

### Reproduced difference in a cached ABS pulse

The Balanced grip ABS modulation rate uses the vehicle speed saved with the
body event. Windows `20f482–20f4a3` restores the live body slot from grip
`+228`. At `209bc1` the renderer loads its saved speed from `+178` in the
current event. `20b573` divides by 110 km/h for the modulation rate.
`20c131` stores the resulting modulation phase at grip `+650`.
[Grips.body](../../xhaptics/forza/grips.go) uses the latest packet's speed.
This can change the grip bytes as soon as the receipt-time hold expires,
while the motor slot still has blocks left to play.

Reproduce with one eight-cylinder car, gear 3 and the ordinary cruise
datagram. Each packet below arrives immediately before its motor tick.

1. At 1.000 s, use speed 4 m/s, forward velocity 4 m/s, brake 175, and slip
   ratio 2 on all four wheels. Retain throttle 72 and wheel rotations 46.
2. At 1.100 s, release the brake, clear all four slip ratios and set speed
   and forward velocity to 23 m/s. Repeat this packet every 8 ms thereafter.
3. At the second tick, the Windows pulse still uses 14.4 km/h. Go uses
   82.8 km/h. The post-tick phases are 0.85650354 and 0.88775955 radians
   respectively. A grip sample is 200 on Windows and 202 in Go. Fifteen
   of the 50 motor ticks have different grip samples. With the linear grip
   mask enabled, both active grips receive the different samples. Rotary
   preserves the same differences in the disabled grip columns.

Moving the second packet/tick to 1.099 s refreshes the held event with
the higher speed, and all samples then agree. At 1.101 s the same 15
differences return. Keeping the original speed throughout or selecting
Enhanced yields matching reports at all three times. The stock Enhanced
preset disables grip ABS.

The same difference occurs with regular 8 ms receipts and motor ticks. Apply
ABS only at tick 0 and keep speed at 4 m/s through tick 12. Increase both
speed and forward velocity by 0.016 m/s per tick from 13 through 25, then
hold steady. This is a 2 m/s² acceleration. Tick 16 sends 48 on Windows
and 46 in Go on the affected grip sample. It was the only differing report
in this 50-tick Balanced linear-grip replay.

In eight longer Balanced pedal-overlap schedules, 13 grip blocks per
schedule differed. For `triad/lock-launch/none-base/before` the first
divergent post-tick state was the ABS modulation phase at tick 44
(Windows 3.29653229, Go 3.32778830 radians). Grip bytes first differed at
47. The engine oscillator and shift cursor agreed. In a temporary build,
retaining speed on body-slot submission and held-event refresh removed all
104 differing grip blocks across the eight schedules. The independently
observed pedal differences in the two `no-first` schedules remained.
The latest-speed expression is present in both `6211e8f` and `3651f8a`.

### Repeated strike during recovery

The [curated replay](../../tools/trace-xhaptics-forza) named `repeated-impact`
sends the impulse (15, 2) at ticks 84 and 178, with rear combined slip 2.5
at ticks 145–169. The first strike and guard finish at tick 163. Just before
the second strike, both implementations have 308 ms of recovery left.

In Windows, the second strike initializes its index, length and latch at
`206a31–206a79` while retaining 308 at grip `+6f4`. The baseline Go mixer set
`impactPlayback.recovery` to zero in `start`. The output stage bypasses
recovery for `wall_impact` at `20fd9b` and `wall_impact_guard` at
`20fde5`. Those branches explain why all emitted samples agree while the
baseline counter differed on both presets. The corrected mixer retains the
old counter until the guard ends or playback is reset.

Three extensions ran through tick 339, with one datagram before each
motor tick in both grip capabilities. In the first, the 308/0 split lasted
through tick 256. At tick 257 the guard ended and `20f688` armed 420 in
both. Tick 258 reduced both to 412. A one-tick menu packet at 205 cleared
both counters immediately. Sending left-front puddle depth 0.03 at ticks
205–219 instead cleared both at 215 when native water began. Across all
4,080 motor decisions, the native/Go mode, emission, mask and samples matched.

## Surfaces, side weights and transitions

| Output | Observed selection and rendering | Implementation |
| --- | --- | --- |
| Light and heavy rough road | The higher absolute wheel reading on each side drives that side. The global peak must exceed the light threshold, and must exceed the heavy threshold to select heavy. Thresholds are 0.22/0.30 Balanced and 0.10/0.30 Enhanced. Successive eligible frames can increase each side's level from suspension motion. The renderer uses the saved speed and suspension snapshot, a common carrier and separate texture and pulse phases. | [Road](../../xhaptics/forza/road.go) |
| Strip | The curb has a shared pulse and carrier, with independent side levels. A left or right side can stay at the 128 midpoint for the entire block. Switching sides can leave the old side outside the fade. | [Strip classifier and renderer](../../xhaptics/forza/surface_effects.go) |
| Puddle | The grip waveform changes with speed over the 8, 25 and 55 km/h ranges, applies its gain and weights each grip independently. A sustained wet packet stream can hand off to native water mode before this slot's hold expires. | [Puddle renderer](../../xhaptics/forza/surface_effects.go), [adapter handover](../../xhaptics/forza/mixer.go) |
| Tire slip, ABS, wheel lock | `209490` dispatches style-2 slip and the two brake pulse shapes. The selected side level weights the rounded carrier sample. Enhanced can see brake and lock telemetry while the grip brake outputs remain disabled. | [Grips.body](../../xhaptics/forza/grips.go) |
| Recovery | In `20eff0`, an active label other than strike or guard consumes up to 8 ms from recovery. An empty or neutral `none` label leaves the clock alone. The same smoothstep gain applies to all eight samples of the block. | [impactPlayback.recover](../../xhaptics/forza/impact.go) |
| Crossfade | `2076c0` starts a 32-sample fade between distinct eligible labels. These are driving engine, strip, light/heavy road, slip, ABS and lock. The initial weights are 1/32 new and 31/32 previous. The engine can fade on both sides. A contact effect fades only on sides with positive event weight. The shared counter advances even when one side stays silent. Puddle, strike, guard and primary shift interrupt the fade. | [Grips.Tick](../../xhaptics/forza/grips.go) |
| Sample rounding and output | `207cd0` saturates and rounds intermediate motor samples to nearest, ties to even. `1f7150` doubles their distance from 128 for the outgoing grip columns and saturates to a byte. A linear-grip mask enables these columns. With rotary grips, a trigger can still cause the adapter to serialize all three columns. | [Grip mixer](../../xhaptics/forza/grips.go), [waveform builder](../../xhaptics/forza/output.go) |

## Independent state and packet comparisons

The FH6 playback probe read the 14 following post-tick values from Windows
and compared them with the corresponding Go state in both presets and both
grip capabilities. Counts, booleans and sample bytes were compared exactly.
Double values used absolute tolerance `1e-8` and oscillator phase was compared
modulo 2π. The shift cursor was compared while a shift remained live.

* Remaining crossfade, impact recovery, guard, strike and shift.
* Live shift cursor, smoothed RPM ratio, engine amplitude and main oscillator phase.
* Electric qualifier, electric blend, final left and right samples, strike latch.

The same post-tick probe ran on all 126 curated schedules across both stock
FH6 presets and both grip capabilities, including their multiple-receipt
and missing-packet variants. Of 504 runs × 234 ticks (117,936 decisions),
500 runs matched every probed field. All four settings exhibited the
`repeated-impact` recovery difference at tick 178, which persisted for the
remaining 56 ticks of the curated replay. The other 13 fields matched in
those four runs, and the original packet comparisons matched throughout.

There were also 30 directed schedules of 162 ticks, or 19,440 motor decisions over the four
stock settings. In 116 of the 120 runs all probed state and output reports
matched. The four remaining runs were two low-amplitude shift schedules on
Balanced with each grip capability. Both exhibited the forced-tail difference
above. The 14 fields sample the dispatcher and bed. They do not measure every
internal contact oscillator.

These examples specify additional state probes. Each starts from the same
cruise packet and receives a packet every 8 ms unless stated otherwise.
Ranges include both endpoints. A pair names left/right values, repeated on
the front and rear axles. Unlisted ticks and fields use cruise values.

| Schedule | Fields overridden | Comparison |
| --- | --- | --- |
| Side switch during fade | Ticks 36–37 road (0.65, 0), 38–39 road (0, 0.65), 40–41 combined slip (0, 3), 42–59 brake 205 and wheel rotation (0, 46). | All 14 fields and emitted reports matched for each setting. |
| Side remains off | 36–64 combined slip (3, 0), 65–96 road (0, 0.67), 97–116 combined slip (3, 0). | Same. |
| Strip to puddle | 27–67 strip (0, 1), 68–72 depth (0.02, 0), 73–97 combined slip (3, 0). | Same. |
| EV qualification windows | 23–52, 64–94 and 106–138 use zero cylinders, 18,000 maximum RPM, 0 idle RPM, 7,000 RPM and gear 1. From each reset, 30 and 31 eligible ticks fall short and 33 reach the threshold. | Same. |
| EV maximum-RPM gate | Use the same EV fields at 0–159. Override ticks 0–44 to 999 maximum/800 current RPM, 45–99 to 1,000/750, 100–135 to 999/750. | Same. |
| Shift interrupted by impact | At 30–159 set gear 4 and throttle 100. At 35 send the smash impulse (20, 3). At 133–153 add left strip. | Same. |

A separate linear-grip replay used 41 schedules of 146 ticks in each FH6
preset. All 11,972 report comparisons matched. These inputs included exact
and adjacent binary32 road values near 0.10, 0.22, 0.28 and 0.30, short and
long intervals between axle contacts, and low-speed landing/strike handovers
to slip, lock, road and water. Individual threshold equality applies to the
float32 value in the decoded datagram.

## Ordered grip transitions

All ordered changes between distinct stock fade-eligible labels ran through the
Windows fade. The probe counted a transition when the rendered label changed,
the working side weights had the specified sign and the native counter ended
the first block at 24. A change to a previously silent side can also happen
without changing the label.

| Stock preset | Distinct ordered label changes | Ordered changes including active sides | Side changes within the same label, with no fade restart |
| --- | ---: | ---: | ---: |
| Balanced | 42 of 42 | 242 of 242 | 30 of 30 |
| Enhanced | 20 of 20 | 132 of 132 | 24 of 24 |

For Balanced there are seven labels. Driving engine and ABS are bilateral.
Strip, light road, heavy road, slip and lock can each render left only, right
only or both. Enhanced has the same possibilities except ABS and lock. A
zero-weight contact on both sides cannot start an eligible stock contact
event. A positively weighted side can still produce sample 128.

The matrix used a fresh adapter for each ordered pair. Start with cruise,
apply the source at ticks 12–31 and destination at ticks 32–85, then cruise
through tick 119. The first motor tick is at 1 s. Receive a datagram immediately
before each 8 ms motor tick and an extra neutral cruise packet 1 ms before
the destination starts. The source and destination choose from these fields.
Wheel values apply to both axles on the named sides. Unlisted wheel values
and fields retain their cruise defaults.

| Label | Applied fields |
| --- | --- |
| Driving engine | Cruise |
| Strip | Strip flag 1 on active sides |
| Light / heavy rough road | Surface magnitude 0.29 / 0.70 on active sides |
| Slip | Combined slip 3 on active sides |
| ABS | Brake 205, slip ratio 2 on both sides, ordinary wheel rotation 46 |
| Lock | Brake 205, wheel rotation zero on active sides and 46 elsewhere |

Strip classification can retain the prior side after the explicit flags
clear. For strip→light road, delay both the destination and subsequent motor
ticks by 128 ms, keeping the neutral receipt 1 ms before the destination.
The previous grip samples and motor cursor survive that gap. The neutral
receipt clears the old contact history. Use the same timing for the
strip→heavy transitions left→right, right→left and both→either side.
With regular receipts, the heavy-road filter can still carry positive
weight on the departing side and therefore also fades that side.

* **Previously silent side.** On Balanced left strip→right heavy after the
  gap, the end of the strip was (120, 128). The first heavy block latched
  those bytes as its origin, had weights (0, 0.71554172), ended at
  (128, 140) and had 24 fade samples left. The inactive left side went
  directly to the midpoint. The right side blended from 128.
* **Interrupted fade.** Play right slip at 12–31, left light road at 32,
  right heavy at 33 and bilateral strip at 34. On Balanced the saved fade
  origins were (128, 137), (132, 128) and (124, 121). Every change started
  from the actual previous block's end and left 24 samples after its first
  block. Keeping the same label while changing sides did not restart a fade.
* **Queued fallback.** Play left heavy at 12–31, then right slip at 32–85.
  On Balanced, tick 32 ended with ten rough-road ticks and twelve body ticks
  remaining. The dispatcher drained the road first while fresh packets kept
  the slip alive. At tick 43 the output changed directly from heavy to slip.
  Striking a curb while the slip signal continues similarly lets an earlier
  body slot survive for the curb's eventual release.
* **Coincident inputs.** At tick 32 add rear/front slip on the opposite side
  of an explicit strip or a lock on the opposite side of heavy road.
  The surface wins. With brake 205, rotation zero on one side, ratio 2 and
  combined slip 3 on that side, Balanced selects the one-sided lock. Releasing
  the rotation condition, while keeping the brake and ratio, makes ABS
  bilateral. Enhanced's disabled grip brake paths allow the slip waveform.

The fade and speed matrix ran 330 schedules on Balanced and 210 on Enhanced,
each in both grip capabilities, for 129,600 motor ticks. The output label,
emission decision, mask and waveform bytes matched. The state probe compared
22 values. These were the two active contact weights, fade samples left,
saved and last left/right bytes, four slot hold counters, main engine phase,
six road phases, three strip phases and the body modulation phase. Engine
labels enable both grips independently of the contact weights. The saved
origin bytes are only live during a fade. We compared side weights within
`1e-6` after conversion to binary32, phases modulo 2π within `1e-8`, and
live counts and bytes exactly.

Two further 120-tick schedules compared ten more phase accumulators at each
block end, for 960 additional ticks across the four settings. Body carrier
(`+648`), water carrier/modulation (`+6d0/+6d8`), the combustion half and
upper harmonics, modulation, wobble, flutter, firing and the electric
oscillator (`+490..4b8`, `+4e0`) all matched within `1e-8` modulo 2π.

* For the engine, keep the scalar speed at zero, with
  zero velocity and wheel rotation, throughout. At 0–54 set RPM 900 and
  throttle 0. At 55–107 use zero cylinders, 18,000 maximum RPM, 0 idle RPM,
  7,000 RPM and gear 3. Other fields revert to cruise.
* For body playback, send left heavy road at 12–19, right slip at 20–42,
  left lock at 43–55, bilateral ABS at 56–62, right puddle of depth 0.1
  at 63–69 and right strip at 70–91. All other ticks use cruise.

### Speed and sample boundaries

Six consecutive wet packets at ticks 25–30, each with depth 0.05 on both left
wheels, exercise the puddle synthesizer before native water takes over. Set
both the scalar speed and forward velocity to the input speed throughout.
For each of 2, 8, 25, 55 and 110 km/h, test the nearest binary32 number to
`km/h ÷ 3.6` and its immediately lower and higher binary32 neighbors. The
puddle tests at `20a479`, `20a4dc` and `20a547` each took both outcomes
on both presets. Repeating the six-packet pulse with bilateral rough road
(0.7 left, 0.5 right) or right strip at 2, 19, 50, 85, 200, 600 and
1,500 km/h also matched. The last two speeds are synthetic inputs accepted
by the decoder.

A byte-to-byte linear fade over 32 samples can supply the rounding helper
with multiples of 1/32 in the interval [0, 255]. Calling `207cd0` directly
and comparing it with Go's `motor` matched all 8,161 values in that grid.
It also matched both immediately adjacent binary64 numbers around every
half-integer from 0.5 to 254.5 and six finite inputs beyond the byte range,
for 8,677 scalar comparisons. The stock `light-road` replay takes both the
even and odd ties at `207d5e`.

### Telemetry expiry and first resumed output

The motor tick at exactly 500 ms after the last accepted packet still runs
the active effect. At 500 ms + 1 ns the adapter calls `1f7360` from
`1fbc25`. The calls at `1f7bd4`, `1f7be0`, `1f7bec` and `1f7def`
reset contact/impact selection, pedal decisions, pedal playback and grip
playback, respectively. The caller clears the seen, wet, native-water and
output-setup flags along with the receipt and water timers. It restores the
last accepted game timestamp at `1fbc56`. The expiry tick sends no report.

We stopped the input with a primary or tail shift, strike, guard, recovery,
suspended shift, ABS, lock, slip, light/heavy road, strip, splash, native
water, dry rearm pending, engine, qualifying/active EV and a fade. Cold,
menu-only and previously armed menu states were included. After the final
receipt, step the motor at 500 ms, 500 ms + 1 ns and 508 ms. An older game
timestamp at 516 ms was rejected. An equal timestamp at 524 ms was accepted.
Resume either cruise or the effect input, then send another 51 packets at
8 ms intervals. The 44 schedules across both presets and both capabilities
matched all 14,784 motor decisions and 43 sampled grip/adapter state values,
with the shift cursor compared only while live. Cold adapters skipped the
reset. All 168 actual expiries called it once. Each of the 9,152 resumed
blocks, including cold controls, also matched a separately fresh Windows
adapter in the sampled state, labels and emitted reports.

Reversing the ordering changes the result. If no motor tick runs during
a 524 ms gap, an accepted packet immediately before the next motor tick
refreshes the receipt clock. Shift, guard, recovery, road or native-water
state can carry across that gap. Five receipt-first controls matched all
1,920 motor decisions across the four settings. [Mixer timing](../../xhaptics/forza/mixer.go)

The reset routine itself has 58 direct conditions. The fixed-size vehicle
record copy loop at `1f74a0` takes both outcomes. Three check local vector
pointers, and twelve check whether local strings fit inline. The empty
vectors and inline strings constructed during reset bypass the remaining
42 conditions, which iterate temporary elements, release storage or check
allocator metadata. These comparisons operate on the temporary replacement
records. The effect reset calls above execute on expiry in all playing states
tested, including those with long labels in the old slots.

## Limits

The [audit inventory](horizon-effects.md) distinguishes executed, one-sided
and unobserved assembly conditions. The ordered matrix covers playback
selection and side enablement for the specified stock labels. Cases for
a continuous contact magnitude, arbitrary phase at a handover, speeds outside
the tested values, and packet/motor coincidence across recovery are still
individual samples from a larger input space. In particular, the native
pre-quantization floating-point waveform was not compared on every sample
of every overlap. An arithmetic difference smaller than half a byte can
remain invisible until another input brings the sample nearer a rounding
boundary. The complete comparison of the rounding helper above isolates the
last conversion.

Non-stock tire-slip styles, custom gains and asphalt hum have separate
branches in this binary. The renderer also maintains auxiliary clocks for
other styles. The compared state fields and the observed branches apply to
the stock outputs identified above. Controller motor amplitude, latency and
firmware interpretation require physical measurements.
