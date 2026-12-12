# Horizon effect handling in Flydigi 5.0.2.12

This audit compares OpenFlydigi's stock Balanced and Enhanced racing effects at
`3651f8a` with the Windows x64 engine in the [release evidence](xhaptics.md#release-evidence).
`29caafe` has the same racing mixer. The engine SHA-256 is
`f98397ae3fdef32925335c64b5d6b446b9e67c498502f8b3233a4a77498ffb26`.
Addresses below are RVAs. The stock Horizon 4, 5 and 6 archives at revision
`2026082001` contain identical settings for each corresponding preset.
The audit concerns the engine's controller reports and the decisions that produce them.
The waveform a particular firmware plays on a physical motor is a separate measurement.

## Mixer verification after the fixes

The baseline differed from Windows on 4,459 of 923,680 motor ticks. At
`838a379ea3a552e53a260ad1814d151c9a438a37`, all **7,728 comparisons matched
on all 923,680 ticks**, including the recorded FH6 drive.
The comparison covers packet acceptance, mode changes,
waveform emission, enable bits and the three interleaved sample columns for
the stock Balanced and Enhanced presets on linear and rotary controllers.

* The pedal mixer saves wheel lock when a motor tick installs an LT shift.
  LT and RT advance independent clip cursors. A side can restart while the
  other continues, or finish and stay quiet while the other plays.
* A quiet engine bed advances through the grip shift tail. An ABS grip slot
  uses the vehicle speed from its last submission, including a refresh
  before the packet-side hold expires.
* Menu receipts update grip classification and hold deadlines. They clear
  active playback slots. On resumption an unexpired cue can start software
  output, including first-time setup on Enhanced with linear grips.

An additional FH6 check changed gear again 160 ms into a playing shift.
It crossed LT, RT and both-pedal requests for the first and second shifts,
then delayed the next motor tick to 217, 218 or 250 ms after the second change.
The previous slots still determine eligibility at that tick, before the new
clip starts at sample zero. On linear grips, 18 Balanced schedules differed
on 264 ticks at the baseline. All 54 comparisons across both presets matched
after the fix (1,350 ticks). The [pedal regression tests](../../xhaptics/forza/pedals_test.go)
include the LT-to-RT handover at the guard deadline.

## Reproduced output differences

The table describes the baseline at `3651f8a` and `29caafe`. All five
differences also reproduced at `6211e8f`. The timing changes in `3651f8a`
had already corrected three other handovers.

| Case | What the Windows instructions do | Baseline Go behavior |
| --- | --- | --- |
| Wheel lock, then a shift with no motor tick until after the guard | Start with LT wheel lock at steady braking. Shift at 0 ms, release the brake at 100 ms, tick at 220 ms. Packet classification selects `gear_shift`, but the LT playback slot remains `wheel_lock`. The motor branch at `1fa7ca` finds the 218 ms deadline expired. `2146b1` starts a 60-sample lock release; `2170e3` decrements it once per sample. Adding a motor tick at 0 ms actually installs the shift. | `Pedals.updateShift` set `lockPaused` at packet receipt. Balanced differs on five trigger reports in the delayed case on both `6211e8f` and `3651f8a`. Enhanced matches this replay. |
| Quiet engine vibration during a grip shift tail | In the same four-cylinder car, hold 1,200 RPM at rest, change gear with a short throttle input, then increase RPM. The tail renderer sets the force flag at `20c8b3` and calls `208ea0`. At `208f87–208f91` this flag lets the oscillators advance even at effective amplitude ≤0.5. | The ordinary early return in `EngineBed.advance` froze their phase. On both revisions Balanced differs on the grip samples for 45 of 110 ticks, starting at tick 65 when the engine becomes audible. The same schedule with the throttle pulse omitted and Enhanced both match. A local experiment advancing the oscillators only on this tail removed all 45 differences. |
| A held ABS grip pulse while speed changes | `20f482–20f4a3` restores the playing body event. Its saved speed supplies the modulator at `209bc1` and `20b573`. One short ABS event followed by acceleration at 2 m/s² reaches this path on an ordinary 8 ms cadence. | Go read the latest frame's speed. At tick 16 the outgoing grip byte was 48 in Windows and 46 in Go. The constant-speed control matches. Enhanced disables grip ABS. [ABS state and speed boundary](horizon-grip-playback.md#reproduced-difference-in-a-cached-abs-pulse) |
| A second shift after menu exit and re-entry between motor ticks | Flydigi retains independent LT/RT playback cursors. In the 37-tick reproducer, releasing and re-pressing RT leaves LT at sample 24 and RT at sample 8. At `21656c` the finished side returns neutral while the other plays on. | Go advanced one shift cursor. Balanced differs on 14 of 37 ticks with cached input or 5 with fresh packets every 16 ms. Before the timing fix both cases differed on 32 ticks. Enhanced, a menu tick, and the no-menu control match. [Timeline and ownership](horizon-pedals.md#independent-shift-cursors-after-menu-re-entry) |
| A grip cue in an accepted menu packet | Windows calls its grip classifier at `1fcade` even with the race flag clear. A wheel cue in that packet survives into resumed driving. Rough road, strip, slip and puddle reproduce on both presets. Wheel lock also reproduces on Balanced. | Go skipped grip submission on the menu packet. With Enhanced and linear grips at quiet idle, a single slip cue makes Windows send its two setup writes and 23 waveform reports that Go omits. A race-active cue or a menu packet without the slip matches. [Four-receipt reproducer](horizon-grip-selection.md#menu-cue-can-start-software-output-on-enhanced) |

## Timing changes in 3651f8a

* If a Balanced RT shift is already playing when output stalls, Windows keeps the
  sample cursor. At 223 ms the guard is over, but the cached request still owns
  the RT slot. The next tick advances the cursor from 48 to 56 without a new
  datagram. The original implementation lost nine audible blocks. The fix
  reproduces both the cursor and the emitted samples.
* On either preset a collision during a grip shift leaves its cursor at sample
  32 throughout the strike and the 480 ms quiet interval. Windows arms a 420 ms
  fade at `20f688`. The next tick advances the shift to 40 at `20cd05` and the
  fade to 412 at `20ff1b`. The fixed mixer makes the same transitions.
* A Balanced shift can hand over to a cached RT wheelspin or LT wheel-lock
  request on a motor tick between packets. The stock handover replays select
  the new slot at tick 81, without a new packet. All six timing regressions
  in the [effect checker](../../tools/trace-xhaptics-forza) match for all 234
  motor ticks per case on both FH6 presets with linear grips.

## Internal state differences

* **Stationary handbrake below redline.** At 1,200/8,000 RPM, 0.36 km/h,
  throttle 204 and handbrake 17, `211cd7` selects `rev_limiter`. Throttle
  203 or handbrake 16 selects ordinary `throttle_resistance`. At `1fac97`
  the motor removes the low-speed request when its separate redline flag is
  clear. Go omits the intermediate request. The motor decisions agree.
* **A second impact during recovery.** Both presets leave the old recovery
  counter at 308 ms on the second strike in `repeated-impact`. The corrected
  Go mixer also retains it through the strike and guard.
  The native strike and guard skip the recovery mix. In the extended replay
  the new guard overwrote the counter with 420 before it could affect a
  report. The menu and water interruptions also gave matching output.
  [Native state and controls](horizon-grip-playback.md#repeated-strike-during-recovery)
* **Collision metadata.** Flydigi computes directional candidate strengths
  for a smashable collision from lateral acceleration. The stock output
  slot replaces both weights with 1 when starting the strike. The Go
  classifier retains the candidate kind without preserving that intermediate
  pair. [Collision gates](horizon-grip-selection.md#collision-and-suspension-gates)

## Runtime paths

| Decision | Windows evidence | Corresponding Linux behavior |
| --- | --- | --- |
| Accept a Horizon dash frame | `1f3330` reads the dash layout from packets of at least 323 bytes. `1f372b–1f374e` gates the decoded maximum RPM and speed. `1f3774` computes the bounded RPM ratio when the maximum is positive. | [Decode](../../xhaptics/forza/telemetry.go) checks the selected finite fields, max RPM from 0 to 50,000 inclusive and converted speed up to 2,000 km/h. The extra bytes in a 324-byte Horizon packet are accepted. |
| Validate float fields | `1f2e30` tests the binary32 exponent in the decoded fields. Its loops reject NaN and either infinity. The speed conversion first uses `maxss` with zero, which also maps unordered speed to zero. | The length sweep from 0 through 328, nonfinite field substitutions and binary32 neighbors at the max-RPM and speed limits matched on all three games. Both gaps in coverage for `1f2e30` are fixed-size array pointer comparisons at `1f2edc` and `1f2fae`. |
| Order accepted packets | `1fc5bd–1fc5dc` compares the unsigned 32-bit timestamp difference to `80000000` hex. If either timestamp is zero, the order check is bypassed. The equality case (duplicate timestamp) is accepted. | [Stream.Push](../../xhaptics/forza/telemetry.go) uses the sign of the signed 32-bit difference after wrap. A rejected packet does not renew freshness. |
| Submit effect requests | `1fc8fd` classifies pedals, `1fcade` classifies grip candidates, `1fcc22` updates engine input, and `1fcdb8` submits grip slots. One motor tick can see several accepted packets. | [Pedal selection and sampled loops](horizon-pedals.md), [grip candidates and holds](horizon-grip-selection.md), [grip playback](horizon-grip-playback.md). The pages distinguish a requested effect from the slot that actually renders. |
| Wet/dry and stale telemetry | In `1fc560`, a change in whether *any* of four depths is nonzero starts the relevant timer. In `1fa2b0`, expiration wins first at `1fa39c` when age is strictly greater than 500 ms. The wet transition at `1fa3cd` occurs at 80 ms, the dry transition at `1fa413` at 250 ms. | [Mixer.renderAt](../../xhaptics/forza/mixer.go). The wet transition changes controller mode and pedals continue to advance. The dry transition resets grip playback and emits an empty tick. The last game timestamp survives expiry. Exact thresholds and their ±1 ns neighbors were exercised on both presets and capabilities, including changes between motor ticks. |
| Apply queued requests and resolve pedal ownership | `1fa5a0–1fa655` processes pending state. `1fa74f–1faa31` evaluates the guard against the current motor time. `1fad20–1fb123` resolves surviving requests and renders the selected pedal slots. `1fb221` calls the RPM generator. | [Pedal ownership, latch lifetimes, interrupted shifts and saved slots](horizon-pedals.md). `shift-guard-{left,right,both}-{before,exact,after}` exercises the motor deadline at 218 ms and its two adjacent nanoseconds for Balanced. |
| Render the grips and decide whether to write | `1fb751` calls grip rendering, `1fb757` gates grip activity on the controller capability. Active generators can request a neutral waveform. On first software output, `1fbab2` sets up the triggers and `1fbb03` also sets up linear grips where present. | [Mixer](../../xhaptics/forza/mixer.go) and [grip playback](horizon-grip-playback.md). A quiet tick, a neutral waveform, and a mode write are three distinct observations in the comparator. |
| Emit a neutral waveform during a shift guard | `1fb1fd` clears the current RPM-live flag before the guard. On an ordinary RPM render, `1fb5cc–1fb602` already folds live RPM or the qualified RT slot into trigger activity. The final gate at `1fba1c` can still emit from the saved race/RPM-enable byte alone. | In `quiet-rpm-guard`, Balanced resumes idle in gear 4. For ticks 5–17, trigger activity, eligible grip activity and current RPM-live are all zero. Both implementations send neutral waveforms on both grip capabilities. Enhanced keeps the saved flag clear. |
| Choose the one trigger column | At `1f7ed0` a block is active if any of its eight unsigned samples is more than one count from 128. Identical active blocks return selector 2. Otherwise the greater absolute peak wins. `1f7fbb–1f7fbe` selects RT on equal peaks of different blocks. Both inactive returns the native sentinel 3. | [Select](../../xhaptics/forza/output.go) returns the same active selector and block, using an enable flag for the disabled state. The comparisons use only the two peaks and whole-block equality. All 16,769 feasible combinations of those quantities matched, including every tied-peak class. |
| Scale and pack the waveform | `1f7150` doubles the centered grip value and clamps to a byte. `1fd0db–1fd12b` sets the trigger and grip enables. The packer copies all 24 interleaved samples independently of these enables, then checksums the report at `1fd21d`. | [Output](../../xhaptics/forza/output.go) matched the scalar grip transformation for all 256 input bytes. In stock software output the two grip enables are set together. A differing disabled grip byte on a rotary controller is observable in the report, with no demonstrated grip actuation. |

### Interpreting one-sided instructions

The input, renderer and adapter have many branches whose machine purpose is
outside the haptic decision being reconstructed. The register comparisons at
`1f7ee2`, `1f7f17` and `1f7f78` compare the start of a fixed 8-byte block
with its end. The equal-pointer arm and its `1f7fcc` selection cannot occur
in an ordinary call. The tie-rounding path of `1f7150` likewise cannot be
selected by an integral input byte after doubling and clamping. In the packet
writer `1fd0fa` excludes selectors above 2; the adapter already clears the
active flag for the disabled sentinel. These facts come from the operands and
caller contracts. An empty coverage cell alone supplies no such explanation.

The slip-curve helper `202a60` copies five pairs. At `202aff` the long sort
requires more than 32. That edge is the sole entry from the runtime graph
into the recursive pair-sort helpers `1fe330`, `1fd490`, `1fd5b0`, `1fd910`,
`1fdbe0` and `1fde30` (plus the unconditional helper `1fd3a0`). This
accounts for 91 unvisited conditions. The separate scalar sort at `1fe000`
is reached with both short and long vectors in the rolling strip history.
Another 42 unvisited conditions in the timeout helper `1f7360` destroy the
empty vectors and short strings in its temporary replacement state. The
effect-reset calls themselves ran during all 168 directed expiries.
[Timeout instructions and resumed output](horizon-grip-playback.md#telemetry-expiry-and-first-resumed-output)

Other examples include the 15-byte inline string capacity, report vector
growth, copies between distinct stack and object storage, C runtime alignment
checks and the allocator-failure exits. The inventory includes those sites
when they are in the direct runtime call graph. Stock-invariant feature gates,
fallback labels, fixed wheel geometry and the remaining unverified outcomes
are identified in the corresponding subsystem pages. External direct call
targets are listed separately in the generated call inventory.

## Coverage and reproduction

The static walk starts at the dash decoder `1f3330`, accepted-packet update
`1fc560` and motor tick `1fa2b0`. It follows both successors of conditional
jumps and direct calls and tail transfers through the racing code at RVAs
`1f0000` to `218000` (exclusive). PE unwind records associate split blocks
with their parent function. Direct targets identify leaf routines without
unwind entries. This yields 117 routines, 19 of which contain no conditional
instruction, and 53 distinct direct dependencies outside that address range.
There are no unresolved indirect transfers inside the walked graph. Of the
53 dependencies, 48 executed in the dependency probe. The other five handle
storage or exceptions. The sample math, percentile sort, label checks
and five harness substitutions are identified in the
[dependency trace](horizon-dependencies.md).

| Instruction | Both outcomes observed | One outcome observed | Instruction unvisited | Total |
| --- | ---: | ---: | ---: | ---: |
| Conditional jump | 1,301 | 725 | 473 | 2,499 |
| Conditional move | 184 | 347 | 56 | 587 |
| Conditional set | 46 | 15 | 6 | 67 |
| **Total** | **1,531** | **1,087** | **535** | **3,153** |

For each conditional jump the instruction probe records the actual next
instruction. For each conditional move or set, it reads the x86 flags before
execution. Each observed polarity has a game, preset, capability and case
witness. As an independent check, the instruction probe and an earlier
basic-block probe agreed on all 1,065 overlapping conditional jumps for each
preset on the original 126 FH6 schedules. The coverage table counts native
instructions, including shared runtime support. Conditional floating-point
data operations such as SIMD minimum/maximum have separate arithmetic checks.

The [predicate tracer](../../tools/horizon-audit/predicates.py) follows
flags back through the control-flow graph to their defining instructions.
At 3,151 sites the flag producer is unique. At `1ffdf9` and `209243` it
depends on the incoming path. The ledger records both producers and their
operands for each of those sites.

The comparison tests each packet acceptance decision, each motor tick's mode
change and decision to send a waveform, then the motor enables and 24
interleaved samples when both implementations emit. It recognizes the native
setup commands and compares their meaning to the Go mode. USB transfer
completion, report headers and checksum generation in the transport layer
are outside this comparator.

The baseline replay ledger contains **7,728 comparisons and 923,680 motor
ticks**. Packet acceptance agreed throughout. **211 comparisons differed on
4,459 ticks.** Of those comparisons, 65 reproduced grip cues across menu
packets, 60 split shift cursors, 42 early LT lock pause, 30 cached ABS speed,
and 10 the quiet grip shift tail. Four more reproduced both early lock pause
and cached ABS speed in the same schedule. These totals count repetitions
across games, presets and controller capabilities. A differing disabled grip
column on rotary counts as a byte difference.

### Input sets

* **Across FH4, FH5 and FH6.** The 126 curated schedules and 45 directed
  schedules exercise each stock preset and each grip capability. The latter
  include menu-cue controls, signed clock-wrap boundaries, float validation,
  shift deadlines, split shift cursors, and ABS speed capture.
* **Recorded FH6 drive.** One trace including its menu tail contributes
  9,127 ticks per configuration. Input decisions, modes, emission, enables
  and waveform payloads matched throughout all four replays.
* **Mutated drive windows.** For seeds 0 through 23, take a moving window
  from the capture, then replay it with four overlapping or consecutive
  changes drawn from curb, puddle, brake lock, shift, surface and wheelspin.
  The original and mutated windows matched over 39,936 motor ticks across
  both presets and capabilities.
* **FH6 boundary and transition suites.** The additional input schedules
  cover the pedal slot transitions and interruptions, grip fades and
  direction changes, repeated strikes, sampled-loop and RPM timing, and
  both possible orders of the first receipt and motor tick after a timeout.
  The six CPU-capability cases separately exercise
  the optional SIMD sample-peak scan. The subsystem pages give the exact
  schedules, direct helper comparisons and native state probes. Their
  sample and instruction counts use the denominators specified on each page.

Two finite domains have complete output checks. The final selector matches
in all 16,769 feasible peak/equality classes. All eligible ordered transitions
between directional fade endpoints were compared, 242 on Balanced and 132
on Enhanced. Continuous telemetry, oscillator phase near a rounding boundary
and arbitrary packet/clock histories still allow additional outcomes. A site
visited in both directions establishes native reachability. Establishing
equivalence also requires comparing the state each direction leaves behind.

### Replaying the audit

The [audit runner](../../tools/audit-horizon-effects) takes the pinned local
engine, a stock racing archive and an output directory. It uses Python 3.10 or newer,
`pefile`, Unicorn 2.1, GNU `objdump` with PE support and a C99 compiler. From
the checkout root, this example regenerates the curated and directed FH6
cases and compares both stock presets with the current Go mixer. Supply an
absolute output path so that the Go test can open the reference after its
working directory changes.

```sh
d="$PWD/work/xhaptics-5.0.2.12"
out="$PWD/work/horizon-replay"
exe="$d/unpacked/{app}/xHaptics Engine.exe"
tools/audit-horizon-effects "$exe" "$d/racing/3230.zip" "$out/linear" --save-trace
FORZA_EFFECT_TRACE="$out/linear/reference-linear.json" \
  go -C xhaptics test -count=1 -run '^TestHorizonEffectTrace$' -v ./cmd/xhaptics-render \
  > "$out/linear/comparison.log"
python3 tools/horizon-audit/summary.py --require-comparisons "$out/results" "$out/linear"
python3 tools/horizon-audit/predicates.py "$exe" "$out/results/predicates.csv"
```

The comparison exits nonzero if any case differs from the native reference. The
[summary tool](../../tools/horizon-audit/summary.py) reads every case,
including passing controls, and requires a completed comparison when
`--require-comparisons` is set. Use `--case NAME` to isolate a reproducer,
`--rotary-grips` for the base controller, or change the archive to `444.zip`
(FH4) or `268.zip` (FH5). Generate each configuration in a separate directory.
Use `--capture FILE --case recorded-drive` alone for the drive, or
`--schedules FILE --supplement-only` for supplemental timestamped inputs.
The schedule format is JSON, optionally gzipped. Each named case contains
motor times and the datagrams received before that tick, as
`[tick_ns, [[receipt_ns, base64_datagram], ...]]`, under
`{"game":"3230","cases":{...}}`.

The retained local evidence is under `work/horizon-effect-audit/`. The
input-only files include `supplement.json.gz`, `supplement-b.json.gz`,
`fade-pairs.json.gz`, `pedal-slots.json.gz`, `phases.json.gz` and
`expiry.json.gz`, plus `receipt-first.json.gz`. The
captured drive is `work/xhaptics-5.0.2.12/racing/fh6-1796932813.bin`.
`results/conditions.csv` contains one row per decision,
`results/predicates.csv` records flag origins, `results/routines.csv`
includes the leaves, `results/calls.csv` lists callees,
and `results/comparisons.csv` gives the first differing tick and discrepancy
counts for each replay. A cited section identifies a note mentioning that
RVA or an interval containing it. Empty witness columns mark the remaining
coverage gaps.
