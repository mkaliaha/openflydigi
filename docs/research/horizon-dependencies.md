# Horizon racing engine dependencies

The [runtime call inventory](../../tools/audit-horizon-effects) finds 884 direct
calls to 53 distinct destinations outside the racing address range beginning
at `1f0000` and ending before `218000` in [Flydigi 5.0.2.12](xhaptics.md#release-evidence). This table
groups **all 53 entry RVAs** by what their instructions and callers do. All
numbers are hexadecimal. Each listed function executes native code in Unicorn
unless identified as a harness substitution below.

| Direct destinations | Work done and effect on playback |
| --- | --- |
| `2b26d0`, `2b4ff0`, `2b5830`, `2b7370`, `2b7ac0`, `2b7d50` | Single- and double-precision power, then double sine, exponential, arcsine and hyperbolic tangent, respectively. They shape gains, envelopes and oscillator samples. For example, `209a70` applies arcsine to a value clamped to ±0.92 before adding phase and taking sine. |
| `2b2140`, `2b2210`, `2b3f90`, `2b6ce0`, `2b7790`, `2b3920`, `2b7a50` | Double ceiling and floor, single floor, single and double floating remainder, then single/double rounding to signed integers with halves away from zero. These affect percentile rank, sample quantization, oscillator phase or clip length. The sample renderer's half-even rule combines floor, remainder and its own parity comparison. |
| `29a250`, `29a2c0` | Return the address of the maximum value in a `double` or `float` range. The slip, collision and suspension calculations dereference it. Each routine has a CPU-dependent reduction path and a scalar scan. |
| `1d2bd0`, `1d3070` | Choose an ordered float pivot and partition the range around equal values. Caller `1fe000` sorts the contact-history scratch values from which `202470` selects the 90th percentile. Changing the selected value can change a grip candidate. |
| `002d90`, `299d70`, `2d4b80` | String equality, bounded byte search and byte comparison. `2064d0` tests whether two grip labels differ. `20c31c` and `20c45f` use the search to test a `rough_surface` prefix. Other callers compare literal effect names, often after a length test. These results select real effect branches. |
| `002f60`, `2d56d0` | Concatenate a string and NUL-terminated suffix, or measure a NUL-terminated string. `202fbd` and `20367b` append `_hold` to an already selected name. Other callers measure fixed engine, electric or impact labels. |
| `003400`, `00ca30`, `0127a0`, `0128b0`, `018a50`, `018af0`, `018b30`, `02aa30`, `016300`, `016310` | Construct, copy, move, assign or destroy MSVC strings, including inline/heap storage and thin wrappers. They carry the selected effect name or decoder status. The caller supplies the value. `016300` jumps to `016310`. |
| `005780`, `013880`, `106d10`, `016f20`, `029570`, `054aa0`, `1ed620` | Insert, copy, move or destroy vectors of candidate names and the records that hold them. `1ed620` destroys the two candidate vectors and their enclosing record's strings during queue cleanup. The retain/release decisions reside in the racing callers. |
| `0f3ce0`, `0f3ef0`, `0203f0`, `016bb0` | Grow or release the contact-history deque's storage, and allocate or release a byte vector for a copied pedal slot or shift clip. The populated history, cursor and waveform bytes are playback state. These helpers implement storage management. |
| `29e740`, `29e790`, `29f050`, `29f040`, `2d4c80`, `2d5330` | Allocate, release, optionally allocate temporary storage without throwing, release that storage, move bytes, and fill bytes. In particular, the shift builder fills its delay/padding with 128. `29f050` and `29f040` occur in the large-sort scratch path of `202a60`. Stock slip curves have five points. |
| `029130`, `029e40`, `29ef20`, `29ef80` | Throw `std::bad_array_new_length`, report an excessive vector length, probe the stack and check the stack cookie. `029130`'s PE exception metadata identifies the thrown type. These protect storage and execution. |

## What the replay substitutes

The [racing harness](../../tools/check-xhaptics-forza) replaces `29e740` with
aligned allocation in a bounded arena, `29e790` with a no-op release, `2d4c80`
with an overlap-safe byte copy, and `2d4b80` with a lexicographic byte comparison.
The [base harness](../../tools/check-xhaptics-stft) skips `29ef20` because its
stack is pre-mapped. Those are the five substituted entries in the inventory.
During setup it also compiles the stock settings with native `19ffe0` and
substitutes a copy of that compiled configuration for the Windows thread-local
lookup at `1a21f0`. That lookup lies outside the three runtime roots.

Instruction hooks at the **call sites** observed 48 of the 53 destinations on
FH6 linear. The checks included cruise, menu, timeout, gear changes, redline,
wheel lock, contact, suspension and effect overlaps on stock settings. One
additional Balanced case held brake and throttle at 255 with slip ratio and
combined slip 2, handbrake 17 and RPM 7990, then changed from gear 3 to 4.
It exercised the inline vector insertion at `00ca30`. The five destinations
without a witness in this run were `0203f0` (reserve byte storage), `029130`
and `029e40` (exceptions), and `29f040`/`29f050` (large-sort scratch storage).
`0203f0` also serves a unity-gain raw-copy alternative in the shift builder.

Direct numeric probes independently checked the 13 math entries against
finite inputs and the two integer conversions against ±2.5. The native math
implementations, name checks and sorting operations can change the output in
identifiable ways. All reached targets have an identified role. The inventory
stops at these functions and excludes Windows transport, runtime allocation
failures and the full set of CRT CPU-dispatch paths on physical PCs.
