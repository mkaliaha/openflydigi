# Apex 5 DualSense trigger translation

**Space Station 4.2.3.1 remains the default** from [PR #39](https://github.com/mkaliaha/openflydigi/commit/469eaad94b0178f9240d0a92b06fcc15329be20d).
The experimental [OpenFlydigi adjustable triggers](../guides/gaming.md#apex-5-virtual-dualsense)
renderer offers earlier resistance for uniform
Feedback, distinct Weapon ramps and better break placement in a reference
sensor model. OpenFlydigi also filters [held Weapon updates](#held-weapon-updates)
and can temporarily withdraw the preset during a partial release.

The firmware study uses offline K5 7.0.4.5 replay on Linux. All drive measurements
below are from emulated motor timer writes with synthetic sensor paths.
There are no force, current, mechanical latency or game shot measurements.
The reference for intent is the wire format. The vendor translator and
[AltF02's change](https://github.com/AltF02/openflydigi/commit/eecc9f2526a32dc1281eff19906d52ad455cf01d)
are comparison implementations.

## What reaches the relay

- The [SDL2 PS5 HIDAPI driver](https://github.com/libsdl-org/SDL/blob/e6b2d02cab7a6e0948a607deeb9bcca795cc43f1/src/joystick/hidapi/SDL_hidapi_ps5.c#L932-L935)
  returns unsupported for trigger rumble. The
  [SDL3 PS5 driver](https://github.com/libsdl-org/SDL/blob/1c9049e0e89b8492e4d90af4fe588eef1250c393/src/joystick/hidapi/SDL_hidapi_ps5.c#L1697-L1716)
  leaves that callback empty and the [HIDAPI dispatcher](https://github.com/libsdl-org/SDL/blob/1c9049e0e89b8492e4d90af4fe588eef1250c393/src/joystick/hidapi/SDL_hidapijoystick.c#L1596-L1601)
  returns unsupported. Their normal rumble, LED and audio updates do not
  synthesize adaptive trigger programs.
- [SDL2's demo](https://github.com/libsdl-org/SDL/blob/e6b2d02cab7a6e0948a607deeb9bcca795cc43f1/test/testgamecontroller.c#L330-L349)
  and [SDL3's demo](https://github.com/libsdl-org/SDL/blob/1c9049e0e89b8492e4d90af4fe588eef1250c393/test/testcontroller.c#L522-L537)
  use application-supplied blocks on both sides. They cycle Off, simple
  resistance and simple vibration. These examples do not bound game output.
- [SDL_GameControllerSendEffect](https://github.com/libsdl-org/SDL/blob/e6b2d02cab7a6e0948a607deeb9bcca795cc43f1/src/joystick/SDL_gamecontroller.c#L3022-L3029)
  and [SDL_SendGamepadEffect](https://github.com/libsdl-org/SDL/blob/1c9049e0e89b8492e4d90af4fe588eef1250c393/src/joystick/SDL_gamepad.c#L4497-L4504)
  pass opaque bytes through the joystick driver. The PS5 USB routes in
  [SDL2](https://github.com/libsdl-org/SDL/blob/e6b2d02cab7a6e0948a607deeb9bcca795cc43f1/src/joystick/hidapi/SDL_hidapi_ps5.c#L970-L1032)
  and [SDL3](https://github.com/libsdl-org/SDL/blob/1c9049e0e89b8492e4d90af4fe588eef1250c393/src/joystick/hidapi/SDL_hidapi_ps5.c#L1061-L1144)
  zero the buffer, prepend report ID `02` and send 48 bytes. The first 47
  application bytes fit. The application supplies the enable flags. A newer
  request with the same report size and first two enable bytes can replace a
  pending write before the relay ever sees it.
- [Virtual USB](../../flydigi/ds5_usbip.py) forwards interrupt OUT endpoint
  3 and the data stage of class SET_REPORT to the same callback. The class
  handler also passes any nonempty SET_IDLE data. HID writers can bypass SDL.
  A report alone does not identify its producer. Audio packets have a
  different callback. No live attachment is required for the endpoint tests.

[Inbox](../../flydigi/runtime/legacy_feedback.py) accepts USB `02` with
33–64 bytes, enough for both 11-byte blocks. Byte 1 bits `04` and `08`
select R2 at offset 11 and L2 at 22. Offsets include the report ID.
Bluetooth framing and other sizes are ignored. Station checks both nonzero
types even with a clear bit. OpenFlydigi respects each bit and recognizes
a flagged `00` as Stop without clearing the other side's padding.
Grip behavior stays fixed. Station forwards grip values for exact byte 1
values 1, 2 and 3, and caches the left level for 1 and 64. Combined flags
and compatible vibration in byte 39 are a separate question, as illustrated
by [Linux's output flags](https://github.com/torvalds/linux/blob/master/drivers/hid/hid-playstation.c)
and [parse_output](../../flydigi/ds5.py). Neither renderer implements the
optional overall repeating-effect power reduction (byte 2 bit 6, byte 37
upper nibble) described in the early measurements.

## Intent and approximation

The [wire generator](https://gist.github.com/Nielk1/6d54cc2c00d2201ccb8c2720ad7538db)
defines packing and standard ranges. [Early pad observations](https://gist.github.com/lewy20041/27e0356a821f64ff9d9917fb06bcd345)
inform simple effects, Stop and Machine timing. Where older experimental
interpretations disagree, use the generator for field layout. The
[Apex 6 renderer](../../flydigi/ds5_trigger_waveform.py) provides an
independent in-tree comparison. K5 has preset motors without its voice-coil
sample stream. All positions below use the same proportional **model** as
that renderer, with zone i starting at i/10 and simple bytes scaled by
1/255. Early measurements show narrower physical ranges for simple effects.
Neither linear scale establishes the real pad's physical travel or rearm point.

Here p0 starts immediately after the type. The zone mask is little-endian
p0–1. For Feedback and Vibration, each enabled zone i takes three bits at
offset 3i in little-endian p2–5, plus one. Disabled zones have level zero,
even if their stored bits are nonzero. OpenFlydigi ignores unused strength
bits and rejects mask bits above 9. Paired effects require exactly two bits.

| Type | Wire intent | [Station](../../flydigi/relay.py) | [OpenFlydigi](../../flydigi/ds5_trigger_apex5.py) |
|---|---|---|---|
| 01 | Simple Feedback, p0 start, p1 force | Copies to mode 1 | Mode 1, minimum 1/8 even at zero |
| 02 | Simple Weapon, p0 start, p1 absolute end, p2 force | Copies end into width | Mode 3 with fitted interval. Equal ends approximate a minimum band. OpenFlydigi releases reversed ends (velocity impulse) and zero force including the all-zero Pulse convention |
| 06 | Simple Vibration, p0 rate, p1 amplitude, p2 start | Uses amplitude for both pressure and strength | Mode 2 with pressure 1, amplitude capped at 63 then rescaled, rate retained |
| 11 | Limited Feedback, p0 start, p1 level 0–10 | Ignored | Mode 1 |
| 12 | Limited Weapon, start ≥16, end from start through start+100, strength 0–10 | Ignored | Same fit as 02 |
| 21 | Feedback, ten levels 0–8 | Side-specific byte patterns | Mode 1, first enabled zone and mean level through zone 9 including holes |
| 22 | Bow, pair 0–8, p2 low three bits draw and next three snap, each plus one | Ignored | Mode 3 matches draw approximately. Snap cannot be controlled independently |
| 23 | Gallop, pair 0–9, first foot p2 bits 3–5 before second in bits 0–2, p3 cycles/s | Ignored | Mode 2, half amplitude and twice the rate capped at 255. Even spacing with host cutoff |
| 25 | Weapon, pair 2–8, strength (p2 & 7) + 1 | Fixed left rule and right exceptions, including gaps | Mode 3 with fitted interval. Six distinct gains on adjacent zones and eight elsewhere |
| 26 | Vibration, ten levels, p8 rate | Side-specific rules, sometimes uses grip cache | Mode 2 with same reduction as 21 and supplied rate |
| 27 | Machine, pair 0–9, two raw 0–7 amplitudes, p3 rate, p4 period in 100 ms units | Ignored | Mode 2 with mean amplitude, or high three-bit starting amplitude for zero period. Host cutoff, no intensity cycling |
| 00, 05 | Stop in place, withdraw | Ignores 00, sends Normal for 05 | Both map to mode 0. No distinct hold-in-place command |
| FC–FE | Factory functions | Ignored | Release, never execute a factory operation |

The table gives the translation before user adjustments. The SDL Gallop
and Machine examples felt much stronger on the Apex 5 than on a wired
DualSense at 100% strength. Both were closer at 10%, now the default for
those two effects. This scales the example amplitude byte from 128 to 13.
It is a subjective comparison. The ratio of physical forces is unknown.

OpenFlydigi releases recognized malformed pairs and ranges, empty
masks, silent amplitudes and zero rates. Unknown IDs and incomplete blocks
leave the previous command unchanged. This distinction matters because a
K5 release can drive the motor. The closest static matches are a constant
resistance tail and a constant vibration tail. Neither matches calibrated
force. A single preset cannot reproduce multiple separated bands. Rewriting
on every crossing would reset the opposite side and depend on host latency.

## Firmware measurements

Use [the checked image loader](../../tools/firmware_acceptance/images.py)
and [bounded Cortex-M calls](../../tools/firmware_acceptance/machine.py).
Feed [command 81](../../flydigi/effects.py) through its handler with
preview enabled. Run the normal trigger processing path with both sensor
pairs. Verify direction and level against both timer compare writes per
side and retain the prior pair between writes. Left and right channels
are mirrored. For example, R2 direction 1 at 160 gave (256, 95), direction
2 at 80 gave (175, 256). A level-zero direction and disabled outputs
can have different register pairs.

Unless stated otherwise, the synthetic rest was 11,000 and span 10,000
on both sensors. The pull and return used 50 counts per call, with both
sensors in phase. The measured first nonzero drive, recoil branch onset,
pre-break drive and output-axis substitution are distinct observations.

### Uniform resistance

For the uniform level 2/8 example `21 ff 03 49 92 24 09`, Station's L2
mode 1 parameters are 140 and 10. Its first drive appeared at 56.5%.
The first prototype used 0 and 64, first drive at 1.5%. At 60% travel
the settled levels were 7 and 40. After 500 calls at full travel both
were 50. **OpenFlydigi uses 0 and 96** and reached 60 at both positions,
with first drive at 1.5%. This gain is experimental. There is no force
reference. The mode 1 coefficient is 1 + floor(159 × strength / 255).
Ramping and endpoint behavior can override it.

Packed Feedback maps the mean level along straight lines connecting
(0, 0), (2, 96) and (8, 255). At full travel, the eight uniform
levels across all zones settled at 50, 60, 77, 93, 110, 126, 143 and 160.
This keeps level 2 above the full-travel floor. Simple and Limited
Feedback use their own scales.

### Weapon geometry and strength

In the normal mode 3 path let S be secondary sensor span, s the stroke
byte and w the width byte. These thresholds derive from the firmware and
were checked against the execution sweep.

~~~text
base   = max(0, ceil(S × s / 255) − 300)
ramp   = base + 120
reset  = base + 500
break  = reset + floor(4 × floor(S × w / 255) / 10)
~~~

The ramp and break require strictly greater travel. Returning to or below
reset clears the recoil phase. The first nonzero level can lag the ramp
threshold through integer rounding. The UI slider ceiling of 192 does
not describe this denominator. Fitted commands can exceed that UI limit
in the emulator. They have no hardware validation. OpenFlydigi fits the end
first. An interval from first resistance to break spans roughly 380
through 380 + 0.4S counts. Very wide bands start late. Very narrow bands
start early or hit the minimum reachable break. Triggers with the match
flag enabled can suppress the reported input until the break. All OpenFlydigi
presets leave that flag clear.

The ramp coefficient starts from 45 + floor(115 × strength / 255).
K5 halves it below 77, uses three quarters from 77 through 169 and
applies a floor of 45. All codes 0–76 collapse. OpenFlydigi uses
1, 77, 92, 108, 123, 138, 154 and 169 for nonadjacent Weapon zones.
Adjacent zones use 1, 1, 1, 77, 80, 83, 85 and 91 to limit the drive
increase from widening the ramp. Long bands can saturate at drive 160.
Fast pulls can skip the ramp entirely.

| R2, mask 0x000c | Stroke, width, strength for fields 02 / 06 | First drive | Break | Rearm at or below | Level just before break |
|---|---|---:|---:|---:|---:|
| Station | 70, 0, 12 / 12 | 26% | 29.5% | 29.46% | 17 / 17 |
| AltF02 | 38, 20, 24 / 56 | 13.5% | 20.5% | 16.91% | 36 / 36 |
| First prototype | 56, 38, 92 / 154 | 20.5% | 30% | 23.97% | 69 / 92 |
| Midpoint prototype | 59, 31, 92 / 154 | 21.5% | 30.5% | 25.14% | 64 / 85 |
| OpenFlydigi | 41, 76, 1 / 85 | 14.5% | 30.5% | 18.08% | 82 / 113 |

The two wire strengths are 3/8 and 7/8. The initial recoil sequence is
fixed in these tests. Direction 1 uses 27 calls at 160 then three at 80.
Direction 2 uses three at 80 then twelve at 160, followed by further
state-dependent drive. Changing strength affects resistance before the
break. Holding still at 28% for 3,000 calls also distinguished these
presets. Station's low drive 12 dropped to zero after 1,997 calls while
the first prototype stayed at 58 and the midpoint prototype at 49 for field 02.

The midpoint prototype rearmed at roughly 25% for zones 2–3. OpenFlydigi
now targets two percentage points below the nominal start for adjacent
zones and refits the width to keep the break. This moves the reset
toward rest but starts resistance earlier and increases drive before
the break even with reduced gain. At the reference span a return to
25% now stays above the reset point. This does not guarantee a light
second squeeze. The motor can drive again without a normal recoil onset
or another command from the host.

### Coverage and error

Each row uses both sides, 21 legal pairs and eight strengths. The target
is the proportional zone model. Errors in percentage points are means
over cases reaching the recoil branch. The input column counts cases with
a changed primary sensor value returned by the trigger routine. It is
upstream of profile shaping and host input. The distinct count sums
different timer histories within each side and zone pair.

| Trial | Recoil cases / 336 | Start error | Break error | Changed input | Distinct recoil histories |
|---|---:|---:|---:|---:|---:|
| Station or targeted | 331 | 15.77 | 25.05 | 302 | 47 |
| AltF02 | 332 | 10.66 | 25.29 | 2 | 49 |
| First prototype | 336 | 1.83 | 0.24 | 0 | 336 |
| Midpoint prototype | 336 | 2.20 | 0.31 | 0 | 336 |
| OpenFlydigi | 336 | 3.26 | 0.24 | 0 | 312 |

Station selected vibration in four cases and left one unmapped. AltF02
retained four vibration exceptions. OpenFlydigi's maximum start
error was 16.5 points and maximum break error 0.5. With its fixed 10,000
reference and test spans 3,000, 6,000 and 8,000, mean break errors rose to
5.0, 1.5 and 0.69 points. For the first prototype, supplying each simulated
span reduced these to 0.29, 0.26 and 0.24. Delaying the secondary sensor by four
calls on a one-percent-per-call pull shifted the apparent break by four
points.

K5 loads stored sensor endpoints at startup and has a fallback. I found
no verified read-only request for those endpoints in the 4.2.3.1 SDK
or the existing K5 commands. The [transport read](../../flydigi/motion.py)
returns enable flags and ownership. The [ADC operation](devices.md#features-that-belong-to-other-models)
starts or ends stick calibration on a different model. The K6 factory
calibration reads also target a different model. The relay sends no
calibration commands. Its 10,000-count reference preserves the original
comparison conditions and cannot establish the span of a real pad. With
the fallback fields the same OpenFlydigi command for zones 2–3 reached the
recoil branch at 35% and reset at 683 of 3,000 counts.

For Simple Weapon `02 0a 14 96`, the absolute byte end is 20. Station
copies 20 into width, AltF02 uses 10 and the fitted trial uses stroke 15
and width 0. Observed breaks were 9.5%, 7.5% and 8% for a nominal 7.84%.
For `02 34 4d ff` the same comparison gave 34.5%, 26.5% and 30.5% for
a nominal 30.20%. Across all 78 ordered pairs from 0, 10, 20, 32, 52,
77, 96, 128, 160, 192, 224, 240 and 255 at strength 150, the fitted
trial reached every break with mean error 0.24 points, at the cost of
12.04 points mean start error. Subtracting start alone reached all 78
with 22.97 points mean break error. Station reached 70 with 20.19.
This argues for separate testing of simple effects.

### Release, timing and side effects

- A settled mode 3 hold can drive again when the **primary** sensor moves
  200 counts from its remembered position. With the reference span,
  199 did nothing and 200 gave twelve direction-2 calls at level 80
  outside the normal recoil branch. A synthetic 255 → 250 → 246 hold
  gave the same response without a new command. For R2 at the reference
  span, this occurred after pulls at 25, 50, 100, 250 and 500 counts
  per call for Station and all except 25 for the midpoint prototype. Re-squeezing can produce
  eight calls in the other direction. This is separate from rearming.
- The firmware's fallback calibration has secondary span 3,000 and primary
  span 800. The same small normalized release produced no drive there.
  The downstream fallback R2 axis reached 255 at 87.5% in this sweep.
  Neither an axis endpoint nor a small change identifies a unique sensor
  trajectory. Stored calibration, interpolation and profile curves can
  change the relation.
- Switching to Normal during a full hold gave 100 direction-1 calls at
  level 80 before settling. Reapplying Weapon or writing only L2 during
  a settled R2 hold produced 20 direction-2 calls at 160 on R2. Timing
  an Off and reapply 0, 1, 4, 8, 20, 50, 100 or 150 calls apart changed
  the first burst length to min(gap, 100). The second remained 20.
- An offline experiment switched to mode 1 with an unreachable stroke
  of 255 after a full pull. It suppressed the slight-release drive but
  left a different timer pair from disabled output. Reapplying mode 3
  around 50% produced another level-160 burst, and late writes could miss
  the next break. This is outside the UI range and unsuitable as a default.
- In mode 2, the steady pulse period was floor(1000 / rate) control
  calls, with zero coerced to one by firmware. Rates 15, 23, 80, 125 and
  255 yielded 66, 43, 12, 8 and 3 calls. At a 20 rate and 70% travel,
  the first prototype gave direction-1 levels 46 through 130.
  Fully held, all gave 50 in direction 1 and 130 in direction 2.
  OpenFlydigi maps the eight packed levels to 1, 12, 24, 70, 116, 163, 209
  and 255. This yielded eight direction-1 levels at 70% travel and
  four direction-2 levels at full travel (105, 117, 129 and 130).
  Full-travel direction 1 still saturated at 50. Peer
  writes every eight calls turned 15 pulses per 1,000 calls into 124 by
  restarting phase. A general host-side waveform loop risks large artifacts.
  The divisor alone does not establish a 1 kHz hardware control loop.
  The firmware calls trigger processing from its main loop, which also
  handles input, communication and a SysTick delay.

## Vibration cutoff

The K5 mode 2 preset provides a start position only. For Gallop and Machine,
the adjustable client uses the same inclusive zones as the Apex 6 renderer.
It switches to Normal when `travel * 10 // 256` first exceeds the final
zone and restores the latest preset five axis counts below that boundary.
This gap reduces repeated switches near the boundary. An effect ending in
zone 9 stays active through 255. The client checks the position when the
effect becomes due and handles later crossings without another USB delay.

In the SDL comparison, both zone 8 examples were still perceptible at full
press on the original Apex 5 translation and imperceptible on the wired
DualSense. The exact DualSense cutoff and return positions remain unmeasured.
In [offline K5 replay](../../tools/replay-apex5-triggers) at the default 10% strength,
both examples switched to Normal at 231. The motor timer showed +80 for
100 control calls, then zero through the full hold. Vibration returned at
226 on both sides with both calibration models. These results assume a
linear reported axis. A control call has no guaranteed wall-clock duration.

## Held Weapon updates

The OpenFlydigi runtime watches each existing evdev frame, including a release
and repull in one read. Packed Weapon specifies two zones and strength.
It has no separate re-engagement field. For zones 2–3 the nominal break
is 76.5 counts. A physical DualSense reported ready at 53 on two partial
releases. In the resistance band a fresh Weapon command could restore the
load. At full pull it returned past the break. These observations do not
identify the game's shot or release threshold.

OpenFlydigi now withdraws an installed Weapon preset on a forward crossing of
the rounded break plus 25 counts. It restores it on return to the break
minus 5. For zones 2–3 these crossings are **102 and 72**. The first
switch to Normal can shorten the kick or cause its own pulse. While Normal
is installed, small releases no longer excite the native mode 3 motor.
The 72 setting was tried on R2 with zones 2–3 in Cyberpunk. Applying the
same margins to other zones or L2 is an extrapolation. These are host
decisions and leave the K5 sensor calibration and game input unchanged.

If the trigger is already past the withdrawal point when the writer
processes a Weapon program, OpenFlydigi keeps Normal until the same
return crossing. If Normal is already installed, the writer skips even
the Normal preview, which can itself drive the motor. In a wired
Cyberpunk 2077 recording the DualSense reported 12 distinct transitions
from Off to Weapon at or above 102. The first active sample was past
the break in all 12.
Eleven followed a single inactive sample and one followed 111 inactive
samples. This supports the state choice but does not establish motor
timing.

[Tuning](../guides/gaming.md#fine-tune-apex-5-triggers) adjusts geometry
before the mode 3 fit. The host uses the adjusted nominal end for both
thresholds, clipped to 0–255 and separated by at least one count. The
actual mechanical break can differ. Resistance and vibration strength scale
the translated byte. Mode 3 uses the closest available ramp coefficient
to the scaled gain, retaining the exact original code at 100%. The
minimum coefficient is 45. Zero strength explicitly selects Normal.

At any travel, OpenFlydigi waits up to 1 ms after Off (05) for an exact
repeat of a packed Weapon block or its companion Feedback block. An
identical pair can briefly reverse K5 drive during a partial hold.
Skipping the pair is a compromise. A physical DualSense sometimes
resumed resistance when refreshed inside the band.

The adjustable renderer schedules each side from USB receipt plus its
[feedback delay](../guides/gaming.md#fine-tune-apex-5-triggers), zero by
default. The proxy's timestamps determine the refresh window independently
of these delays. A second packet that reaches
the queue after the writer has committed Off cannot cancel that write.

On return, the client remembers that the trigger crossed the reset point.
The writer waits for any tentative Off on that side to resolve. A Stop
or a replacement effect received before the writer runs cancels the
local strength change, even if resistance already returned during a
partial release. Otherwise the writer updates the last queued strength
for that preset, keeping its deadline, or applies the new strength
immediately if no preset is queued. The installed preset can still
rearm while a delayed change is pending.
If a complete release and repull pass the withdrawal point again before
the writer wakes, it keeps the motor in Normal. Replaying the missed
resistance after the pull could cause a late kick.

To avoid a second kick during
a partial hold, OpenFlydigi continues filtering strength refreshes down to
the first zone plus two counts (53 here), or the restore point if lower.
With withdrawal disabled it uses the far edge of the end zone and the
first zone plus two counts for this filter alone.
An actual Off, a changed zone pair or a new effect cancels the replacement.
Physical reconnect restores just the final request. Restarting the
controller client clears all requests and leaves the proxy and mask
running. Genuine changes on the other side can still restart both K5 motors.

## Checking all eleven effect types

[The shared cases](../../tests/apex5_trigger_cases.py) contain 24 synthetic
programs. The ordinary endpoint test swaps every ordered pair between
the two triggers, including different encodings of the same preset.
It checks all 576 combinations for immediate scheduling on both sides at
the default settings, duplicate suppression, ignored blocks and final Off.
Separate tests cover unequal delays, two 100 ms delays and a partial
release while a strength change is pending.

For motor checks use the [local firmware environment](../development/testing.md#local-firmware-acceptance).
Only the pinned K5 image is needed. From the checkout run

~~~bash
python3 -B tests/test_apex5_triggers.py
work/firmware/venv/bin/python -IB tools/replay-apex5-triggers --image work/firmware/k5-7045.bin
~~~

[The replay](../../tools/replay-apex5-triggers) sends synthetic reports
through the virtual USB endpoint, OpenFlydigi queue and writer. It runs the
resulting previews through the K5 handler, then drives both sensors on
the selected trigger through a scripted motion. Scheduling and motor
tests have separate clocks. The main sweeps hold a fixed program until
the next explicit write to isolate the firmware response.

The additional tuning checks use both sides at the reference span.
Increasing uniform Feedback 2/8 to 150% changed settled drive from 60
to 90. Doubling a rate of 15 shortened the period from 66 to 33 calls.
Moving the zones 2–3 break by +10 moved recoil from 30.5% to 34% in
half-percent steps. A separate test feeds a synthetic linear reported
axis back to the client during a pull, hold, partial release and repull.
For strength 3/8 the default return at 72 produced first signed drive
−73. Setting the gap to zero restored at 77 and produced +160.
This tests host transitions under an assumed axis mapping.

The 192 runs cover both sides, reference and fallback calibration, and
pulls at 0.5% and 5% travel per control call. Each run checks the primary
input, full hold, a 2% release and return, full release, second pull,
opposite trigger write and final Off. The output shows first drive,
the mode-specific measurement below, any drive during the partial return,
and the first signed drive after the opposite trigger changes.

| K5 response | Effect types in hex | Firmware check | Remaining physical comparison |
|---|---|---|---|
| Resistance | 01, 11, 21 | Settled level and stability during a peer write | Compare light and heavy loads and a late start. Check holes separately. |
| Breakthrough | 02, 12, 22, 25 | Break position, burst length, full-release rearm and peer-induced drive | Compare a short and a wide band, partial release and a held trigger during aim changes. Listen and feel for a second kick. |
| Vibration | 06, 23, 26, 27 | Period in control calls and phase restart after a peer write | Compare slow and fast rates at half and full travel. Check Gallop rhythm and Machine modulation separately. |

Across 96 left/right pairs, 16 showed a vibration polarity transition
earlier on R2 by one control call during motion. The steady periods
matched. A peer update drove a settled mode 3 motor at level 160 for
the first 20 calls and restarted vibration phase. These are regression
checks for known firmware behavior. Matching the timers cannot certify
DualSense feel, especially for the lost features in the mapping table.

The sensitivity check varies the secondary sensor span by ±10% with the
primary span fixed. For packed Weapon zones 2–3, both tested strengths
broke at 29.85–30.25% of synthetic travel around the reference span and
34.10–35.45% around the fallback span, sampled in 0.05% steps. These
are hypothetical calibration changes. No distribution across physical
controllers or conversion to millimeters has been measured.

## Reproducing the software comparison

Run `python3 -B tests/test_apex5_triggers.py` and
`python3 -B tests/test_relay_runtime.py` from the checkout. The former
uses in-memory USB endpoints, valid and malformed masks, calibration
bounds, both sides, timing and duplicates. The latter replaces the Space Station client with the adjustable
renderer on one masked proxy using fake hardware. Firmware and local traces are excluded from CI.

Use the same [writer and queue](../../flydigi/runtime/legacy_feedback.py)
with a fake clock and recording controller. Construct `Inbox()` for
Space Station or [`AdjustableInbox()`](../../flydigi/runtime/adjustable_triggers.py)
for OpenFlydigi. Supply positions with `inbox.positions(left, right)`.
For translation alone, call [`translate`](../../flydigi/ds5_trigger_apex5.py)
on the decoded blocks without the queue or position updates.
The offline targeted control changed only uniform Feedback
tails and ordered nonzero Simple Weapon, leaving packed Weapon unchanged.
The first prototype used linear packed strengths for Feedback and
Vibration and no midpoint constraint for Weapon. The original comparisons
used preview command 81, translated-state deduplication, immediate L2 and a
100 ms delay for each changed R2 state, including Off. To reproduce that
timing in the adjustable renderer, set L2 to 0 ms and R2 to 100 ms.
With OpenFlydigi, a change
between two formerly identical strengths can create an additional write.
Check this before treating greater expressiveness as greater consistency.
