# Horizon grip candidate selection

The Windows and corrected Go adapters classify grip effects on every accepted
packet. A menu packet can leave a surface, curb, shallow puddle, slip or
wheel-lock cue for a later race packet. The measurements below describe the
baseline that skipped those wheel cues. The [post-fix replay](horizon-effects.md#mixer-verification-after-the-fixes)
covers both stock presets.

This trace follows the FH6 Balanced and Enhanced profiles, the Windows x64 RVAs
and the Go mixer identified in the [audit overview](horizon-effects.md).
FH4 and FH5 have the same stock settings. The observations below concern
accepted finite telemetry, the receipt clock, and linear grip reports.
Motor scheduling and release tails are traced in [grip playback](horizon-grip-playback.md).

## Receipt order and hold ownership

| Windows routine or branch | Stock decision and state | Go owner |
| --- | --- | --- |
| `1fcade → 202d20` | Each accepted receipt gets a new result. The adapter retains the previous decoded frame and its receipt time for the next invocation. A motor tick alone cannot establish a second telemetry sample. | [Grips.Update](../../xhaptics/forza/grips.go) |
| `202d20 → 1ff620 → 1fed90` | Try a new smashable or wall impact first. A successful submission ends selection. Otherwise retrieve the previous wall/smashable if its level is positive and its receipt-time hold is still valid. This hold precedes water and suspension. | [impactPlayback.candidate](../../xhaptics/forza/impact.go), then the `wallHeld` check in `Grips.Update` |
| `20311c–203151` | With puddles enabled and speed ≥2 km/h, any positive result from the four depth evaluations selects the wheel classifier immediately. It returns a puddle. This can prevent a simultaneous landing or strip from becoming a candidate. | `wet` excludes suspension, then [surfaceEffects.update](../../xhaptics/forza/surface_effects.go) selects puddle first |
| `203160–20359a` | Try new suspension/landing, then the explicit/inferred strip helper, then the ordinary wheel classifier. Each positive submission snapshots the current frame and ends selection. A held landing or suspension can be replaced by a new wheel candidate. | `impactPlayback.candidate`, `surfaceEffects.update`, [road.update](../../xhaptics/forza/road.go), then `Grips.bodyCandidate` |
| `20359a–2036d2` | Upon exhaustion, clear contact smoothing. If the stale candidate is a strip, clear it before retrieving a general hold. Otherwise a still-valid previous candidate can supply the result. | `contactHistory`, `Grips.held`, `until` and the per-effect playback counters |
| `1fed90`, `201c50`, `1ff5e0` | Only a named, positive-strength candidate can be submitted or returned. Submission copies kind, strength, side weights and event metadata and appends the candidate name to the result. Retrieval carries the saved candidate through to the result, with a hold tag. | Go saves the fields each playback routine consumes. It omits the native result tag list and unused impact metadata. |

The default hold is 100 ms and release is 80 ms. Submission takes the maximum of
release, hold and the type-specific minimum, then truncates to integer
milliseconds. Wall and smashable use at least 420 ms, landing 160 ms, suspension
120 ms, and slip, ABS and wheel lock 90 ms. Asphalt replaces the hold with 40 ms
before applying release, but its classifier is disabled in both presets. New
wall/smashable submissions also start a separate 450 ms collision cooldown.
Retrieval tests the strict upper boundary `now < deadline`. It adds 8 ms to a
strip's retrieval deadline. The prior strip-clearing branch and the independent
120 ms strip detector determine whether the retrieval path is reachable.

## Collision and suspension gates

All speeds and drops here are in km/h. Let `d` be the positive part of previous
speed minus current speed, and `p` the largest absolute acceleration component.
Both presets floor the configured speed-drop threshold of 10 at `D = 12` and
the acceleration threshold of 18 at `A = 22`. Absolute accelerations below
are denoted by `x`, `y`, and `z`. The [Go predicates](../../xhaptics/forza/impact.go)
use the same decoded fields. Rows are in decision order.

| Windows RVAs | Predicate and consequence |
| --- | --- |
| `1ff6a6–1ff82a` | Both impact gates must be enabled and the 450 ms cooldown must have expired, including equality. A smashable requires current speed ≥2, absolute first impact channel >3 and absolute second channel >1. It may fire on the first frame. |
| `1ff831–1ff962` | A wall requires a previous receipt, elapsed time in (0, 450 ms], and previous speed ≥18. Proceed if `d > D`, `p > A`, or the high-speed exception holds. That exception requires previous speed ≥150, `d ≥ max(7.5, 0.6D)` and `p ≥ 0.85A`. |
| `1ff968–1ffa61` | The lateral-only rejection is `x ≥ 1.2A`, `y < 1.25A`, `z < 1.45A` and `d < 1.75D`. The strong-impact flag is `d ≥ 1.55D` or `y ≥ 1.25A` with either `d ≥ 0.35D` or `p ≥ 1.35A`. Outside the high-speed exception, reject lateral-only events, and reject `d < D` unless strong. |
| `1ffa61–1ffb4b` | With `p ≥ 1.45A` and `d ≤ D`, excess suspension compression vetoes a weak event outside the high-speed exception. The next guard rejects a weak event with `d ≤ 0.35D` and `p < 1.45A`. Its rejecting edge is already excluded by the preceding stock gates. |
| `1ffb56–1ffc29` | Brake ≥120, first impact magnitude ≤2 and `max(x,z) < 1.2A` identify a braking event. Reject unless both `d ≥ 3.2D` and `p ≥ 2.1A`, or the high-speed exception applies. Final acceptance requires the strong flag, `d ≥ 1.1D` or the high-speed exception. |
| `200086–200241` | Suspension/landing require both gates, current speed ≥2 and a previous receipt in (0, 450 ms]. If any current travel magnitude exceeds 1e-6, take the largest positive previous-minus-current travel on each side and threshold `T = 0.015` m. Otherwise use the largest absolute normalized delta per side, require `p ≥ 12.5` and use `T = max(0.015, 0.35 × 1.8 × elapsed seconds)`. |
| `200241–2005bc` | Require peak compression >1.18T. An explicit strip, rough magnitude above the preset light threshold or positive water depth also requires `p ≥ 23`. A landing requires both side compressions >T, peak >1.25T and `p > 18`. Otherwise `p ≥ 11.25` selects a suspension hit. The ordinary receipt path intercepts water before this routine. Direct entry independently reaches the wet-surface veto. |

Native smashable strength uses the first impact channel, with limits 0.42–1.
Signed lateral acceleration below −5 attenuates the left weight to 0.25, above
+5 attenuates the right, and the interval including both endpoints is bilateral.
Wall impact uses the same side test with a 0.28 floor and strength 0.6. Windows
also derives wall punch metadata from impact severity and previous speed,
including branches at 90 km/h and normalized severity 0.436. Landing derives
both side weights from compression with a 0.45 floor and an overall 0.62 floor.
Suspension can leave a side at zero and floors the overall level at 0.30.
Go keeps the impact kind. With channels (4, 1.1) and acceleration (−6, 0, 0)
the native candidate was (strength 0.667, left 0.25, right 1). Changing −6 to
+6 swapped the weights. Both presets emitted the same bilateral strike for the
two cases. The native dispatcher at `206a09` overwrites the weights for all
four impact kinds.

## Wheels, curbs and shared contact state

The wheel order is front left, front right, rear left, rear right. Side peaks
combine front and rear on the same side. The [surface implementation](../../xhaptics/forza/surface_effects.go)
holds the four wheel timestamps, the side masks and the rolling motion samples.

| Windows routine or branch | Stock path and boundary |
| --- | --- |
| `201f40`, used in `202d20` and `200640` | Use depth magnitude. Zero gives zero, (0, 0.00005) gives 0.30, and ≥0.5 gives 1. Between those boundaries, clamp depth divided by `max(0.08, 8 × configured depth)` to [0.30, 1]. Both presets use configured depth 0.01. The candidate takes each side peak and their maximum. A positive shallow depth can select a grip puddle independently of the native-water mode timer. |
| `2017f0`, `1ff2b0` | Explicit strip bits immediately select the reporting sides. The inferred detector timestamps magnitudes in [0.22, 0.28] and tracks a wider [0.18, 0.32] band. A side can match when both its axle observations are initialized and their ages and separation fit `clamp(3.4 / max(0.1, speed / 3.6), 0.08, 0.6)` seconds. A single near side can sustain the same pending or active side. |
| `2019d6–201bbc` | Confirm a changed inferred side after ≥60 ms, refresh an active match immediately, and expire it only after >120 ms. Both inferred sides can persist if already bilateral or follow a recent single side within 250 ms. From an empty active mask, a simultaneous match alone cannot start both sides. Explicit sides bypass debounce. |
| `1ff390 → 200640`, `1ff150` | A strip side mask is applied to a decoded-frame copy and submitted to the wheel classifier. The selected side starts at ≥0.55 and uses the rough threshold span for additional surface magnitude. Omit unselected sides. Although the dedicated rumble-strip switches are false in both presets, this classifier is controlled by the enabled rough-surface switch at adapter offset 0x35 and the stock rough output route plays it. |
| `200d5c–201307`, `202320` | Rough requires speed ≥2 and peak surface magnitude strictly above the light threshold (Balanced 0.22, Enhanced 0.10). Peak strictly above 0.30 selects heavy. The width is the heavy threshold minus light. The span is the largest of 0.75, width + 0.35, and width + 3 × max(0.05, width). The clamped side excess divided by that span is raised to 0.75. See [road.update](../../xhaptics/forza/road.go). |
| `2008af–200c78`, `200e0f–201106`, `202470` | Rough and strip share two prior side levels. Motion requires the same source on the two frames and a positive receipt interval ≤200 ms. Prefer normalized suspension if any magnitude exceeds 1e-6, otherwise use travel in meters. Rough divisors are 0.16 normalized and 0.025 m. Strip uses 0.025 m or the normalized side's rolling 90th percentile. Evict observations older than 2 s, pick index ceil(0.9 × count) − 1 and clamp to [0.012, 0.08]. |
| Same contact paths | Start a new contact at base strength. For continuing contact, the target is the larger of base and 0.55 × base plus motion. The motion term is the clamped delta/divisor times 0.85 × (0.78 + 0.22 × min(1, speed/80)). Rise uses a 35 ms time constant, fall 70 ms. Rough reinitializes to base on invalid intervals. Strip drops the impulse and still uses its elapsed-time smoothing for active sides. Water and classifier exhaustion clear shared contact history. |
| `201307–201485`, `2037b0` | Balanced permits a grip lock at brake ≥70 and speed ≥12. For each side, any absolute wheel rotation strictly below 0.7 contributes positive lock. Return binary weights for affected sides and max(0.28, largest normalized deficit) as strength. Exactly 0.7 gives zero for that wheel. Enhanced disables the grip lock classifier. |
| `201485–2015c3` | Balanced ABS follows the lock test at the same brake/speed boundary. Peak absolute slip ratio ≥1 or combined slip ≥1 qualifies. Its side weights are both 1 and strength is the larger normalized excess clamped to [0.28, 1]. Each denominator is max(0.4, 1.8 × its threshold). Enhanced disables grip ABS. |
| `2015c3–20168b`, `202a60` | Both presets allow tire slip at speed ≥8. Each side uses its peak absolute combined slip times 3/7. Subtract the stock threshold (0.60 Balanced or 0.82 Enhanced). Only positive excess proceeds. Anchor it at the last zero-output curve point, then interpolate the sorted five-point curve, saturating at its endpoints. Return a candidate only if either side is positive. See [Grips.slip and bodyCandidate](../../xhaptics/forza/grips.go). |
| `20168b–201766` | The final asphalt candidate has its own enable and strict speed-above-minimum gate. Both presets disable its classifier and its output. Ordinary smooth-road output can still contain the independent engine bed. |

## Accepted menu packet reproducer

Use the `cruise` fixture from the [trace driver](../../tools/trace-xhaptics-forza)
at 0 and 8 ms (23 m/s, 4,500 RPM, gear 3, throttle 72). At 16 ms send that
fixture with `race=0` and exactly one cue from the table. At 24 ms and onward
resume ordinary cruise. Request a motor report after each packet. Native
candidate and hold records can be read at session offsets 0x1660 and
0x340 + 0x450 respectively. The reported strengths in the table are Balanced's
16 ms (strength, left, right), rounded to three decimals.

| Cue on menu receipt | Native candidate | Levels | First differing motor tick |
| --- | --- | --- | --- |
| Surface (0.9, 0, 0, 0) | rough_surface_heavy | (0.929, 0.929, 0) | 24 ms on both presets |
| Combined slip (3, 0, 0, 0) | tire_slip_body | (0.278, 0.278, 0) | 24 ms on both presets |
| Explicit strip (1, 0, 0, 0) | rumble_strip | (0.550, 0.550, 0) | 24 ms on both presets |
| Puddle (0, 0.03, 0, 0) | puddle | (0.375, 0, 0.375) | 24 ms on both presets |
| Brake 255 and wheel rotation (0, 50, 0, 50) | wheel_lock_body_pulse | (1, 1, 0) | 24 ms on Balanced |

At 24 ms in the Balanced rough case, the first trigger/left/right samples
were (136, 132, 128) on Windows and (136, 134, 134) in Go. Both traces selected
RT. At 16 ms the native adapter had already saved the directional candidate.
Go's early return in `Grips.Update` cleared the non-impact hold and skipped the
wheel classifier. Changing the single receipt back to `race=1` made all the
active-race controls agree. These inputs establish a protocol-level difference.
Its frequency in game-produced menu traffic was not measured.

## Conditional coverage and limits

The stock linear FH6 baseline exercised 125 named scenarios per preset.
Additional receipt probes ran 24 sequences of 220 frames per preset
(seed 479) with varied receipt gaps, race state, wheel inputs and contact
history. A separate direct comparison fed 1,200 pairs per preset (seed 137)
into both Windows collision helpers and the corresponding Go decisions. All
2,400 pairs agreed on both candidate kinds. A further 420 directed native
pairs per preset covered weak high-speed events, compression vetoes, the final
drop cutoff, wall punch metadata, and the otherwise intercepted wet suspension
path. Cold-start probes led with a curb, rough road, tiny/full puddle and peak
slip. The following counts are the union across presets and probes. Each row
counts conditional jump instructions by how many successors were observed.

| Routine | Both successors | One successor | Unexecuted instruction |
| --- | ---: | ---: | ---: |
| Candidate dispatcher `202d20` | 26 | 9 | 2 |
| Collision `1ff620` | 50 | 5 | 0 |
| Suspension `200020` | 20 | 6 | 0 |
| Wheel contact `200640` | 64 | 12 | 1 |
| Hold submission `1fed90` | 29 | 7 | 1 |

Every remaining core site is listed below. F means only the instruction
immediately following the jump executed. T means only its target executed.
A dash means the conditional instruction itself was never reached. These
dispositions apply to both unmodified profiles, valid decoded frames, and
the real monotonic receipt clock.

| RVAs and observed directions | Reason the other path is unavailable to stock packets |
| --- | --- |
| `1ff6a6 F`, `1ff6b0 F`, `200086 F`, `200090 F` | Both impact classifier flags (+0x3b, +0x3c) are true in each preset. These same two bytes guard collision and suspension. |
| `20311c F`, `20073d F`, `2007fe F`, `200d8c F`, `20164f F` | Both profiles enable puddles (+0x33), rough contact (+0x35) and tire slip (+0x36). The downstream speed, magnitude and side checks still have independent outcomes. |
| `1ff847 F`, `2000b3 F` | Both compare receipt time to the previous time. The backwards-clock jumps require decreasing monotonic time. The separate equality jumps can fire when two receipts share a timestamp. |
| `1ffb4b F` | The rejecting successor would require a weak event with `d ≤ 0.35D` and `p < 1.45A`. Reaching it already requires `d ≥ D`, the strong flag, or the high-speed exception. The exception itself requires `d ≥ 7.5`, exceeding 0.35D = 4.2. All three possibilities contradict this edge. |
| `1ffa61 F`, `200145 F`, `20022d F`, `200260 F`, `20091f F`, `20094e F`, `200e85 F`, `200ec0 F`, `20149e F`, `203129 F` | Fixed-size wheel-range starts are compared to an end at a positive constant offset from the same object. A decoded four-wheel range always enters these loops, even if all four values are zero. |
| `2008e1 F`, `200e50 F` | The shared contact-history flag has already succeeded. Such a history requires an earlier receipt. Cold-start probes took the preceding history bypass for strip and rough respectively. |
| `20168f T`, `2016a2 –` | Both profiles disable asphalt (+0x39). Enabling it is a prerequisite for its speed test. |
| `1ff024 T`, `1ff035 –`, `1ff049 T` | The hold override checks the 11-byte name `asphalt_hum`. Only `wall_impact` reaches its length test on these profiles. Its first eight bytes differ, so the suffix comparison never runs and the full comparison is unequal. |
| `202ef6 T`, `1feece T`, `1ff0b5 T` | The three 11-byte comparisons against `wall_impact` can only receive that stock name. They govern early hold, minimum hold, and cooldown respectively. |
| `2035dd F`, `1fede8 T`, `1fefdf F` | The only generated 12-byte name is `rumble_strip`, the only four-byte name is `none`, and the only 21-byte name on the final pulse-hold test is `wheel_lock_body_pulse`. Balanced reaches the 21-byte compare. Enhanced's wheel lock is disabled. |
| `202f6c T`, `202f76 F` | An early held impact produces either the four-byte `none` sentinel or its original positive-strength candidate. The former jumps directly past the strength test. The latter was validated by the retrieval helper. |
| `1fee54 T`, `202fcb T`, `203689 T` | The dispatcher initializes the result vector with begin, end and capacity zero. Submission, early hold and general hold each append the first name then finish. The in-capacity append branch lacks an existing element or allocation on all three paths. |
| `203016 T`, `203026 –`, `203037 –` | The early-held impact builds a temporary name ending in `_hold`. Appending moves it into the result. The moved-from source has inline capacity 15 when destroyed. Its heap-size and large-allocation pointer tests are behind the untaken heap-storage branch. |

## Helper edges

Three directed curb schedules resolve equality, side ownership and history-size
branches that the mixed receipt corpus missed. At 288 km/h the axle window is
80 ms. A front-left 0.25 at 0 ms and rear-left 0.25 at exactly 80 ms made the
left side pending. Repeating the rear cue at 140 ms made it active at exactly
60 ms of debounce. A front-to-rear interval of 81 ms left the side inactive.
An explicit bilateral strip followed by all four surface magnitudes 0.25
exercised the already-bilateral branch at `201a51`. Direct reads of the pending
and active masks were identical on the two profiles.

On a continuing bilateral strip the first normalized delta was sampled at
50 ms. At 2,050 ms the native deque still contained 41 samples spaced 50 ms
apart, including the first at exactly two seconds old. At 2,100 ms it still
contained 41, with the original first observation evicted. A 1 ms cadence grew
the history past 1,024 entries and exercised the 4 KiB aligned allocation and
free at `202655` and `2029ae`. Both sizes returned a valid strip candidate.

| Routine | Remaining limits after the directed probes |
| --- | --- |
| `1ff2b0`, `1ff150`, `202320`, `2037b0` | Both successors of each conditional jump in axle timestamp matching, strip magnitude mapping, rough mapping and lock-side selection were observed. |
| `2017f0`, `1ff390` | The rough enable at `201813` is fixed. At `201b2b` and `201b69` earlier tests limit the side mask to 1 or 2, so the subsequent zero check is redundant. A synthetic strip submission yields the 12-byte strip name or the four-byte empty sentinel at low speed. Its string fits inline (`1ff4a3`), and the only 12-byte prefix and suffix match at `1ff4c8` and `1ff4d8`. |
| `201f00`, `201f40` | The wheel maximum folds four entries. Its initial empty-range edge is impossible. The depth helper was observed below, at and above both stock depth regions. At `201fc7` the input is already ≥0.5, so its repeated check for magnitude <0.00005 cannot succeed. |
| `201c50`, `1ff5e0` | In the normal dispatcher the early hold accepts only wall/smashable and the general hold clears stale strips before calling. Thus the strip-only grace check at `201cc6` is absent from ordinary stock calls. The four-byte sentinel, positive level, strict expiry and copied result account for the remaining held-result checks. The moved-from temporary's allocator checks at `201e91` and `201ea2` have no packet-dependent outcome. |
| `202a60` | Windows sorts exactly five copied points. The longer-sort branch at `202aff`, empty/single-point cases and the large-vector destructor do not apply. Both stock curves start at x=0. Positive excess above the selected zero-level anchor gives x>0, so the below-first-point return at `202c29` is unavailable. Interior interpolation and last-point saturation are reachable. Go validates the stock order at load time. |
| `202470` | Each invocation appends the current observation before evicting older ones. A nondecreasing clock leaves at least that observation, making the empty/signed-negative-count paths unavailable. The temporary vector reserves exactly the deque size and then copies that many values, so its fallback growth block `20275a–20288b` is dormant. Deque-slot reuse, both sides of the two-second comparison and both allocation sizes were observed. Integer-size overflow, invalid allocation alignment and failed allocations were outside the valid-input run. |

Eight additional full-output replays covered the exact axle window (92 motor
ticks per preset), dense normalized motion (251), the two-second history expiry
(802), and the tiny and saturated puddle boundaries (11). All 2,312 motor ticks
matched in packet acceptance, mode changes, waveform presence, masks and
trigger/grip bytes. Across all 42 directed full-output sequences, the nine
menu/resume combinations listed above were the only differences. The mixed
receipt corpus measured branch coverage, and the 2,400-pair comparison checked
candidate kinds. Exact equality of every intermediate float remains unverified.

## Menu cue can start software output on Enhanced

A stationary four-cylinder car makes the emission consequence visible. Start
with the cruise fixture, override cylinders to 4, RPM to 1,200, gear to 3,
speed, throttle and brake to zero. Send three racing packets at 0, 8 and
16 ms. At 24 ms change only race to zero, speed to 4 m/s and front-left
combined slip to 3. From 32 ms onward resume the stationary racing fixture
every 8 ms. Sample the motors immediately after each receipt.

On Enhanced with linear grips, Windows selected `tire_slip_body` at 24 ms.
At 32 ms the rendered label became `tire_slip_body` and the grip render's
active byte at output +0x1a became 1. Its engine-bed amplitude remained zero.
At `1fba0e` the trigger-active aggregate, calculated RPM-live flag and saved
race-with-RPM flag were all zero. The capability-gated grip flag in R12B
was 1. That tick emitted both realtime setup reports followed by a waveform
with mask 0x98. Windows sent 23 waveforms from 32 through 208 ms. At 216 ms
the rendered label and output became idle. Go sent no setup or waveform in
the 60-tick replay. Omitting the slip cue or setting race to 1 on the cue
made the output agree. A single right-side puddle of 0.03 in place of slip
gave the same 23 missing waveforms and first-tick setup.

On Enhanced rotary the same native candidate and rendered label were active,
but `1fb757` gated R12B to zero, and both implementations stayed silent.
Balanced kept its independent racing RPM request. Both implementations sent
frames on resumption, with 23 different grip-enable masks on linear and
differences in the serialized, disabled grip samples on rotary.
