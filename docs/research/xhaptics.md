# xHaptics signal processing and measurements

For renderer commands, live preview and experimental playback, see the [Linux engine](../development/xhaptics.md).

## Release evidence

Flydigi's [web Space Station](https://space_station.flydigi.com/) offered
[5.0.2.12](https://tencent-api.cdn.flydigi.com/app/Flydigi-Engine-5.0.2.12-x64-setup.exe)
to a client reporting 5.0.1.4 on December 2, 2026. The release is dated
November 26. The update endpoint may return a different build over time.

To query it with the same client version, run

```sh
curl -fsS -H 'Content-Type: application/json' \
  --data '{"version":"5.0.1.4","app_class_type":22}' \
  https://space_station.flydigi.com/api/Update/software
```

The response supplied the installer URL and `force=false`. The response,
installer, and extracted files are under ignored `work/xhaptics-5.0.2.12/`.
The archive uses Inno Setup 6.7.0. The extraction used innounp 2.71.1 under Wine. The release manifest identifies build
`2026-11-26T03:57:22.0191737Z`. The sizes and SHA-256 digests of all 170
listed files matched.

| Artifact | SHA-256 |
|---|---|
| 61,250,144-byte installer | `097a867c9192c7b3104cd07ef6c2e0fdde31a2c7884a76dcdf885f200a89b0b8` |
| Extracted `{app}/xHaptics Engine.exe` | `f98397ae3fdef32925335c64b5d6b446b9e67c498502f8b3233a4a77498ffb26` |

5.0.1.4 shipped global grip and trigger presets. 5.0.2.12 ships a versioned
`realtime-audio-template/`, module profiles, ONNX Runtime and a Silero voice
activity detection (VAD) model. Its business template is schema 3, with
`enabled=false`, responsive auto-gain, strict voice detection, separate
grip/trigger mixes and a 70 ms handover. In 5.0.2.12 the real-time audio
package handler at `95662`–`95748` returns HTTP 410 with
`realtime-audio-profile-packages-retired`. The response builder at `8a180`
directs clients to single-config. The executable advertises
`realtime-audio-single-config-v1`. Its bundled config README still describes
the earlier StyleSpec contract, in which a preset-v1 grip disables Fusion.
The [39 published single-config games](#single-config-game-playback) explicitly
enable Fusion for both grips and triggers.
[Game catalog findings](../development/game-detection.md#apex-6-xhaptics-catalog) · [Earlier engine evidence](apex6.md#evidence-and-versions)

## Signal path recovered from the executable

Addresses are RVAs in the pinned engine above, with image base
`0x140000000`. The stereo HPSS path performs harmonic/percussive source
separation before mapping sound to motor carriers.

| Stage | RVA | Observation |
|---|---|---|
| PCM adapter | `13e620` | Requires 48,000 Hz. Accumulates 512 frames, advances by 512, and produces left, right and `(L + R) / 2` arrays. |
| Automatic gain | `1e5710`, `1e5a90`, `1ec1c0`, `1ebc80` | Estimates the level from raw mono audio, then applies a shared dB ramp to both grip channels before separation. |
| Stereo grip setup and processing | `1aee90`, `1af410` | Configures separate STFT, HPSS and mapper state on each side. The stereo branch calls analysis, masking, inverse transform and then the mapper on each channel. |
| Window and analysis | `1d7dd0`, `1d75b0` | Symmetric 1,024-point Hann window with denominator 1,023. Each transform combines the preceding hop with the current one and returns 513 unscaled complex bins spaced 46.875 Hz apart. Startup and sequence gaps clear the preceding hop. |
| HPSS mask | `1d3760`, `1d3c10` | Estimates harmonics across prior hops and percussion across adjacent frequencies. Clips isolated peaks, weights occupied bands and boosts qualifying onsets. Feeds a complex spectrum to the inverse transform. |
| Reconstruction | `1d7f70` | Rebuilds the conjugate half, runs the inverse FFT, applies the window and divides the overlap sum by the accumulated squared-window weights. The first result after reset is silent. Subsequent results reconstruct the preceding hop with an identity mask. |
| Grip mapper | `1d60b0`, `1d6e20` | Initializes at 48 kHz and takes 512 reconstructed samples at a time. The bundled balanced grip profile maps 1–3, 3–6 and 6–12 kHz to 60, 90 and 170 Hz carriers with a 180° right phase offset. |
| Grip rate conversion | `1cf180`, `1cf250` | The stereo HPSS path calls the reducer for each grip at `1d0a4f` and `1d0a94`. Mode 1 takes the final sample in each group of 48. Mode 0 retains the signed sample with the largest absolute value, keeping the first on a tie. Reset clears the partial group and preserves the mode. |
| Motor-rate mixing | `1cf260`, called at `1d0cd3` and `1d0d1f`, then at `13f682` and `13f6dc` in the live path | Adds the grip and Fusion samples with their respective linear gains. The longer input sets the output length. Missing samples contribute zero, either input can exceed full scale, and the result carries the Fusion sequence. Any nonempty output is marked valid. |
| Composer grip limiter | `1d24f0`, `1eb2c0` | Shapes trigger, left grip and right grip independently after mixing and before trigger-pressure ducking. The default grip settings disable the soft knee and retain RMS limiting and a hard ceiling. |
| Pressure and output routing | `1d23c0`, `1d1dd0`, `1d24f0` | Converts trigger travel to gain, samples the controls every eight valid motor ticks and assigns one enable bit per motor. Valid trigger blocks set the output duration. Their clock continues across 10- and 11-frame audio blocks. |
| Output clocks | `103a3d`, `103ab8` | Diagnostics specify 125 packets/s and 1,000 algorithm samples/s. The PCM hop is 10⅔ ms and the packet period is 8 ms. |
| Private HID frame | `28ac80`, `2942f0`, `293d80` | Selects eight samples from each input, emits trigger, left grip and right grip in that order, uses 128 for disabled columns, then frames command `0x57`. |

The packaged trigger “punch” profile uses 60, 80 and 130 Hz carriers. Fusion
has its own carrier bank, native-rumble window, handover and mix gains. The
fixed Composer stage shapes the mixed signal before grip ducking by trigger
pressure. The packaged Composer default enables trigger shaping with 8 dB
drive and a 0.8 ceiling. The voice detector has per-path attenuation and hold
settings. Numeric comparisons cover grip and
trigger synthesis, mixing, shaping and a separate pressure-routing pass. The packet builder has separate fixtures.

### Single-config game playback

The December 10 catalog's 39 audio games all select Balanced grip HPSS,
Punch trigger HPSS, Texture High Fusion, Responsive automatic gain and Strict
voice detection. Their revision 5 configs match the packaged default after
removing the game ID. This includes Onimusha: Way of the Sword and Hollow
Knight: Silksong. The two Fusion gain settings are 0.8 for grips and 0.6667
for triggers. Both mixes specify a 70 ms handover.

The [game comparison](../../tools/check-xhaptics-game) replays identical
48 kHz float32 stereo, rumble reports and trigger pressures through the pinned
Windows routines and the Go game loader, mixer and output router. It exercises
audio alone, rumble handover and recovery, stale and invalid reports, and
neither, one or both triggers held. Speech attenuation is held at unity.
Each run compares the trigger and both grip amplitudes and the motor enable
bits before HID encoding.

Two operations affect all 39 defaults. In `1e5d8b`–`1e5fb0` automatic gain
ramps the stereo channels and multiplies the raw mono average by the final gain
for the entire trigger hop. The live path applies a fixed +3 dB to both grip
audio carriers (`11b0`, `13efa5`, `13f067`) before rate reduction and the
profile's mix gains. The rumble-driven Fusion carriers bypass this boost.

| Comparison | Motor ticks | Maximum absolute error on a full-scale amplitude of 1 |
|---|---:|---:|
| Published Balanced grip / Punch trigger | 725 | 0.00000185 |
| Every pair of five grip and three trigger HPSS presets | 10,875 | 0.0000212 |

Every motor enable bit matched. A separate Fedora playback check installed
all 39 cached audio packages into a temporary data directory and resolved each
through both Manual and Auto. With the voice-enabled renderer and synthetic
capture, a per-game Sharp grip override changed only Onimusha's grip samples,
and a Vehicle trigger override changed only Silksong's trigger samples.
Manual and Auto produced identical output for each game across 720 packetized
ticks.

### Onimusha audio preset retest on the Apex 6 Pro

On December 11, 2026, an Apex 6 Pro on firmware 9.0.8.6 ran the corrected
mix in Manual with live Onimusha audio and rumble. The game used its published
Balanced grip and Punch trigger presets, with Strict speech filtering active.
The operator felt slightly punchier triggers and some grip vibration while
walking. The change in grip strength was inconclusive. The walking observation
did not isolate the HPSS audio and Fusion contributions.

The three-minute run sent 22,496 packets with zero drops, underruns or
resyncs. Peak amplitudes were 1.000 and 0.965 for the grips and 0.800 for
the triggers. The active slot, mapping, lighting, motor block and global
settings matched the pre-test snapshot after playback stopped. The speech
filter processed 5,624 windows and applied no attenuation during this run.

### Voice activity detection

The model in both packaged locations matches the public
[Silero v6.2.3 ONNX file](https://github.com/snakers4/silero-vad/blob/v6.2.3/src/silero_vad/data/silero_vad.onnx)
byte for byte (2,327,524 bytes, SHA-256
`1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3`).
This identifies a compatible release. Several tags can share weights.
Use upstream sources and retain the [MIT notice](https://github.com/snakers4/silero-vad/blob/v6.2.3/LICENSE)
if redistributing the model.

1. Before automatic gain, `1eab10` collects three 512-frame mono hops at
   48 kHz. It takes samples 0, 3, 6 and so on, yielding 512 samples at
   16 kHz every 32 ms. It prepends the previous 64 samples (4 ms).
2. The worker at `1b16e0` calls `1b2150` with 576 samples. ONNX Runtime
   returns a speech probability and recurrent state for the next call.
   The [upstream streaming wrapper](https://github.com/snakers4/silero-vad/blob/v6.2.3/src/silero_vad/utils_vad.py)
   uses the same framing. At each three-hop boundary the engine submits
   work and reads the latest available result (`1b2db0`, `1b2c20`).
   That score can belong to an earlier window.
3. Each 512-frame hop, `1d04fe` and `1d053d` update independent grip and
   trigger gates using the cached result. Both use `1eaf50`. A missing
   valid result leaves the gate unchanged. Two consecutive updates at or
   above the start threshold activate it. The first update below start
   holds the old gain and the second restores unity. At exact equality
   the counter advances but the gain stays unchanged.
4. While active and above start, compute
   `t = clamp((p - start) / (full - start), 0, 1)` and
   `gain = 1 - (1 - minimum) * t² * (3 - 2t)`. The engine scales the
   synthesized grip pair and trigger waveform before rate conversion.
   Fusion receives the separate post-auto-gain PCM at `1d0b53`. Speech
   can therefore weaken simultaneous audio effects while leaving the
   rumble-driven contribution intact.

| Template profile | Start | Full | Minimum amplitude |
|---|---:|---:|---:|
| Strict | 0.20 | 0.35 | 5% |
| Balanced | 0.35 | 0.60 | 15% |
| Relaxed | 0.50 | 0.80 | 35% |

All three ship identical settings for grips and triggers. In an emulated
Strict test with injected results, a score of 0.35 on hop 3 left gain at
1 on hop 3 and reduced it to 0.05 on hop 4. A score of 0.275 on hop 6
gave 0.525. A score of 0.10 on hop 9 held 0.525 until hop 10 restored
unity. Thus confirmation takes one additional 10⅔ ms hop after a high
score becomes available. This test excludes worker scheduling latency.

In a separate CPU smoke test with the public model, 150 of 179 windows
reached the Strict start threshold for synthesized speech, 0 for a rising
tone with noise bursts, and 173 for their equal-RMS mix. Silence also
scored below threshold throughout. These counts measure detector output
on synthetic clips. The [controller test](#synthetic-speech-effects-and-rumble)
below also measures the routed motor output.

### Linux voice filter checks

The Go gate matched the gain returned by the emulated Windows routine
at `1eaf50` exactly for 2,000 probability updates per preset (6,000
total). The sequences included both thresholds, zero, one and seeded
random scores inside and outside the transition range. This comparison
isolates the gain calculation and counters from inference scheduling.

The [optional Go renderer](../development/xhaptics.md#voice-filtering)
used Silero v6.2.3 and ONNX Runtime 1.32.0 on CPU. For each clip the
table gives stereo grip RMS as a percentage of the same render without
voice filtering. Each run used Balanced HPSS without auto-gain, duplicated
mono input and 5,756 output ticks including the final flush.

| Input | Strict | Balanced | Relaxed |
|---|---:|---:|---:|
| Synthesized speech | 21.2% | 25.7% | 40.4% |
| Rising tone, harmonic and noise bursts | 100% | 100% | 100% |
| Equal-RMS mix of both | 25.7% | 34.0% | 50.0% |

Effects-only output was byte-identical across all four runs. The mix
demonstrates the cost of applying one gain to all simultaneous sounds.

With a paced substitute for PipeWire, 537 complete speech hops produced
5,728 ticks, matching the corresponding offline Strict output byte for
byte. All 179 windows were submitted with zero missed deadlines. Four
more runs used the live Fusion packet path with a silent rumble pipe and
full right trigger pressure. Comparing filtering off, grip only, trigger
only and both showed byte-identical unaffected channels. With both gates
enabled, trigger RMS was 26.1% and each grip was 21.1% of its unfiltered
level. A separate [unit test](../../xhaptics/voice_test.go) checks that
active rumble-driven Fusion survives even zero audio gains. These tests
did not use physical motors or capture a game.

### Synthetic speech, effects and rumble

On December 11, 2026, the native renderer replayed a 35.2-second sequence
twice with the bundled 5.0.2.12 default game profile (Balanced grips,
Punch triggers). The only profile change between passes was switching
voice filtering from off to Strict. Each pass received the same 48 kHz
stereo PCM and the same checksummed rumble reports. The offline comparison
held RT at full pressure. The table gives motor RMS with Strict as a
percentage of the unfiltered value over each scene, including its decay.

| Input | Trigger | Left grip | Right grip |
|---|---:|---:|---:|
| Three clicks | 100% | 100% | 100% |
| Three rumble pulses | 100% | 100% | 100% |
| Speech | 31.0% | 29.3% | 29.3% |
| Speech with clicks | 13.6% | 14.7% | 14.7% |
| Speech with rumble pulses | 86.3% | 98.4% | 97.7% |

The speech was eSpeak NG's US English voice at 156 words per minute
saying “We can hear the footsteps coming down the hall.” Each click
was a decaying tone and noise burst. Each rumble pulse lasted 320 ms
at left/right levels 108/84 on a 0–255 scale. Clicks alone and rumble
alone produced byte-identical motor samples in both passes. During speech
with rumble, all three motor channels also matched sample for sample
from 139 to 277 ms into each pulse. Across the sequence, Strict attenuated
756 of 3,300 hops on each path and missed none of its 1,100 inference
windows.

The same two passes ran on an Apex 6 Pro with firmware 9.0.8.6, using
live trigger pressure, the normal Fusion sender and audible scene cues.
The cues played through PipeWire and were excluded from the motor input.
The operator felt softer speech with Strict and could still clearly feel
the rumble pulses. The live renderer produced the same motor samples as
the corresponding offline pass and met all inference deadlines.

The sender wrote 4,293 of 4,400 packets with filtering off and 4,269
with Strict. It dropped 856 and 1,048 motor ticks, respectively, and
resynchronized 11 and 16 times. The off pass had one underrun. This
confirms the perceived filter effect with some gaps in hardware delivery.
After playback the active slot, all slot CRCs, global CRC and all four
readable RAM blocks matched the pre-test snapshot.

### Profile and live reload checks

On December 10, 2026, the unified default profile produced byte-identical
output to the earlier explicit module invocation in six paced replays.
The checks covered grips alone, triggers alone and both, each with and
without simulated rumble. Each run produced 5,728 ticks. Routed output
contained 716 complete packets. The comparison used the Linux renderer
before and after profile loading was added.

A separate replay rejected malformed JSON and applied five valid edits,
including changing the voice preset and disabling and re-enabling filtering.
Muting both audio gains produced zero output during the muted interval.
The [persistent settings](../development/xhaptics.md#save-and-restore-settings)
replay started without a global file, muted the global grip gain, overrode
it for a custom game, saved a snapshot, reset the game, restored the snapshot
and reset the global setting. The observed output followed each change.
All 537 audio blocks and 179 voice windows completed without dropped blocks
or missed voice deadlines. These replays used synthetic input and a substitute
for PipeWire. Physical dialogue filtering and the feel of live profile
transitions remain unverified.

### Fusion reference checks

`--fusion` compares [Go Fusion](../../xhaptics/fusion.go) with the pinned
Windows routines offline. It uses synthetic reports and audio. A separate
[SDL check](#apex-6-pro-rumble-reporting) exercised the controller.

- The reporting switch at `28b290` opens a reader and starts its worker
  before sending `00 5a a5 fc 03 01 00` and `00 5a a5 fc 03 03 02`. It
  sends `00 5a a5 fc 03 02 01` before joining the worker on shutdown.
  Each write is padded with zeros to 33 bytes and has a 250 ms timeout.
  A failed reader open produces no writes and permits an immediate retry.
  Repeating the current state also produces no writes. The fixture simulates
  thread and I/O services, so it cannot establish what the pad does with
  the commands.
- The report parser at `289abb` accepts both tested `5a a5 fc` layouts
  (length bytes `0a` and `0b`) and expands each intensity by 257. The
  snapshot at `285d20` requires a valid checksum for usable rumble. A report
  aged exactly 250 ms is fresh. One microsecond later it expires.
- Fusion initialization at `1e8ab0` sets up two delay buffers, three filter
  bands per side and two gamma tables. The window at `1b0750` delays the
  normalized levels by 0 ms for Native First, 10 ms for Texture Soft and
  20 ms for the other three presets. It smooths each sample toward its
  target with separate attack and release coefficients. The fixture checks
  the delayed step and decay without adding a separate 80 ms hold.
- `1e93b0` processes 512 stereo frames at 48 kHz. With silent audio and
  valid rumble, the supplement can generate output. Audio alone with a
  fully closed window gives silent Fusion output. The independent HPSS
  source can still play.
- The live routine uses separate clocks for trigger DSP, both grip DSP
  channels and both Fusion channels (`13ef87` through `13f13d`). At
  `13f293`, either ending envelope above 0.0001 activates handover for
  each enabled pair. The engine zeros the corresponding audio-only samples
  and reloads the timer. Once inactive, it counts down in 1 kHz ticks,
  allowing audio to resume partway through a block. This is separate from
  the inner hop counters at `1d0d68` and the router's activity fade.

`DecodeRumble` takes the age of a captured report in microseconds.
For each 512-frame stereo hop, pass the latest snapshot and audio to
`FusionGrip.ProcessMotor`. The optional automatic gain ramp feeds both
branches. HPSS reconstructs the preceding hop while Fusion uses the current
hop and its own rumble delay. The returned block goes to the grip limiter
and the activity flag goes to `MotorControls.FusionActive`. Call `Reset`
when switching sources. The library does no device I/O.

The [comparison](../../xhaptics/fusion_test.go) checks five presets over
68 hops each, including delay-buffer wraparound. Constant trigger and grip
signals expose the exact mute boundaries with 20 ms trigger and 70 ms grip
handover settings. A second mix uses Balanced HPSS from the same PCM with
the fixed +3 dB live grip boost, 0.8 Fusion gain and 0.3 HPSS gain. Both comparisons end at the grip mixer.
The separate `--auto-gain` and `--routing` checks cover the upstream gain
ramp and downstream processing.

Across 348,160 individual channel samples, Go matched every native rumble
envelope exactly. Maximum absolute carrier error was **0.000000477**.
Across 3,625 stereo ticks, maximum absolute mixed sample error was
**0.000000358** with constant audio contributions and **0.00000203** with
Balanced HPSS. Trigger handover matched exactly. The Python check also
compares the native envelope to a separate double-precision calculation.

### Synthetic grip handover timing

On December 10, 2026, the Go renderer ran a 3.2-second clip of repeating
48 kHz stereo noise (Python random seed 123) with two 300 ms rumble bursts
at left/right levels 90/65. The run used Responsive gain, Balanced HPSS,
Texture High Fusion and the default grip mix. The pinned 5.0.2.12 Windows
routines then processed the same post-gain PCM and rumble snapshots under
emulation. Both mixers agreed on every mute boundary and every zero versus
nonzero sample. Maximum absolute error before limiting was 0.000000358
across 3,178 stereo ticks.

| Event on the 1 kHz mixer clock | First burst (ms) | Second burst (ms) |
|---|---:|---:|
| First hop with nonzero rumble | 576 | 1877 |
| Audio-only contribution muted | 586 | 1888 |
| First nonzero Fusion sample | 596 | 1897 |
| First hop with zero rumble after the burst | 885 | 2176 |
| Fusion envelope inactive | 981 | 2272 |
| Audio-only contribution resumed | 1051 | 2342 |

The audio gate acts on whole hops at onset, so it closed 10 or 11 ms
after the input changed. The first Fusion sample arrived at 20 ms in both
cases. After each zero report the envelope took 96 ms to become inactive.
The configured 70 ms hold then brought the total to 166 ms. These timings
depend on the preset, levels and hop alignment. They exclude transport and
physical motor response.

#### Apex 6 Pro waveform writes

The same clip ran through the receiver on Pro firmware 9.0.8.6 with
simulated controls at rest. The operator felt both rumble bursts.
The logged PCM, report snapshots, timer
states, carriers and mixed grip samples matched the offline run byte for
byte. The table measures elapsed time from injecting each synthetic report
into the renderer's input pipe to completion of the host write containing
the first corresponding nonneutral grip sample.

| Transition | First burst | Second burst |
|---|---:|---:|
| Rumble starts to first Fusion write with signal | 78.8 ms | 82.8 ms |
| Rumble stops to first write with audio restored | 234.8 ms | 222.9 ms |

These intervals include input scheduling, buffering and eight-sample
packet alignment. The second burst began with a neutral packet. Neither
measurement establishes when the motors moved.

With no simulated button or axis activity, the grips woke on Fusion and
stayed enabled briefly after audio returned. The router skipped 276 idle
packets and the sender wrote 121 grip packets. The 820 ms gap between
bursts triggered the normal motor setup before the second burst. There
were no drops, underruns, resyncs or DSP resets. Slot 0, profile blocks
and global settings matched the backup after cleanup.

### Offline trigger Fusion

The trigger presets select the mono HPSS mapper. The engine initializes it
with mode 1 at `1cfd0e` and takes the first mapper output at `1d128e`–`1d1370`.
It analyzes the stereo average, so opposite-polarity channels cancel before
separation. Both triggers share this waveform. Their pressure enables are
independent.

- The live audio branch multiplies the carrier by 10^0.3 (about +6 dB,
  `11e0`, `13eede`). Trigger clock mode 0 keeps the first signed sample
  with the greatest magnitude per 48 frames. Both Fusion clocks use mode 1,
  retaining the last sample. The clock setup is at `ee950`–`ee9ba`.
- After handover, `1cf2f0` combines the two Fusion channels using the game
  profile weights. The default mix is
  `0.5333 × audio + 0.6667 × (0.2 × left + 0.8 × right)`. Its 70 ms
  handover mutes only the audio term while Fusion is active and for 70
  motor ticks after it becomes inactive.
- Composer (`1eb2c0`) applies RMS control before a symmetric soft knee.
  Above magnitude 0.5 the output magnitude is
  `0.5 + 0.3 × tanh((magnitude − 0.5) / 0.3)`. The preset lists 8 dB of
  drive, but this routine does not multiply the mixed waveform by that gain.

The `--trigger` check compares [Go trigger output](../../xhaptics/trigger.go)
with the individual native routines using Punch, Sensitive and Vehicle,
each with Texture High Fusion and the default mix. Across 68 synthetic
stereo hops per preset (2,175 motor ticks total), the largest absolute
errors were **0.00001181** before handover and **0.00000304** after mixing
and shaping. A separate 99-tick sequence exercised the knee, sustained
overload and RMS release within 0.000001. The comparison supplies PCM
directly, with voice attenuation disabled and no automatic gain. It ends
before pressure routing, packet delivery or physical trigger playback.

### Motor selection on the base Apex 6

The [device flags](apex6.md#what-the-new-haptics-expose) distinguish haptic
triggers from linear grips. In 5.0.2.12 the backend at `102a33`–`102a7f`
checks grip support before requesting either grip. Trigger selection is
independent. Both triggers enabled select target 2.

Flydigi’s [Space Station xHaptics page](https://space_station.flydigi.com/assets/XHapticsPage-CsggJAeO.js)
uses the same game sidebar for both models. Horizon’s racing presets are
available on both. The base shows the trigger section in the audio editor
and the standard settings in the custom racing editor. Linear grips add a
grip audio section and additional custom racing settings. When a game
advertises a native integration, the Pro is offered Native. The base gets
the game's remaining advertised modes. The December 12 catalog marked
Phantom Blade Zero as native and the three Horizon games as racing telemetry.

| Stage | Haptic triggers with rotary grips | Additional commands with linear grips |
|---|---|---|
| Setup (`2834d0`) | `53` payload `01 02 03 00 40` | `01 12 02 40 00` if enabled, `01 12 00` otherwise |
| Stop (`283920`) | `01 02 00` | `01 12 00` |
| RAM replay (`289285`) | Replay trigger targets 0 and 1, skip targets 16–18 | Include grip entries |

The sender at `fb85b`–`fb902` skips the waveform write when no channel is
enabled. On the trigger-only path, the player retains both rumble inputs for
the weighted trigger mix. It leaves the grip columns neutral and does not
forward synthesized audio to rotary motors. The DualSense relay has its own
rotary conversion path.

The [reference tool](../../tools/check-xhaptics-stft) with `--packets` supplies
the capability result and requested channels to the native selection branch.
It compares complete setup and stop frames with the Python driver for
trigger-only on rotary grips and all three nonempty combinations on linear
grips. In a separate replay of the default audio profile, both capability
sets matched the Windows routing masks for 725 ticks. Peak trigger amplitude
was 0.79145 in both runs and the rotary grip channels stayed at zero.
The packet check also covers the replay target filter. Device opens and writes are
simulated. A separate mock run with the Go worker exercised LT, RT, both
and release without a grip mode write. These checks cannot establish whether
base firmware continues playing ordinary game rumble during trigger streaming.

### Apex 6 Pro rumble reporting

On one Apex 6 Pro receiver, SDL3 used the Linux evdev gamepad while a
separate hidraw reader listened for `0xfc` reports. Each request was
25,000/15,000 for 260 ms. Two runs gave the same report behavior. In the
second run the tester felt the following groups with individual cues.

| Mode | SDL pulses | Rumble reports per run | Vibration felt |
| --- | ---: | ---: | --- |
| Baseline | 1 | 0 | Yes |
| Reporting | 2 | 12 | Yes |
| Reporting and silent grip streaming | 3 | 19, 18 | No |
| Silent grip streaming | 4 | 0 | No |
| After cleanup | 1 | 0 | Yes |

Only the five requests per run during reporting yielded rumble data. Each
produced `5a a5 fc 0b 00 61 3a` followed by zero levels. The first nonzero
report arrived 1.56–2.04 ms after the SDL call returned and the first zero
arrived 260.79–263.80 ms after it returned. These timings measure host
receipt. Levels repeated roughly every 100 ms during each pulse. Go decoded
all 61 rumble reports with valid checksums and excluded six `fc 08` status
replies. Sequence numbers were consecutive within each run.

The sessions sent 790 and 1,936 silent waveform packets with no recorded
drops or underruns. The active slot, global and slot CRCs and all four
saved RAM blocks matched after each cleanup.

On this pad, reporting alone preserved ordinary rumble. Silent grip
streaming suppressed perceptible rumble while the reader could still
receive the requests. This lets Linux leave the game's output path intact,
read the levels for Fusion and drive the grips through the waveform stream.
These silent-stream checks isolated rumble reporting. The following test
also played the synthesized output.

### Apex 6 Pro Fusion playback

On December 8, 2026, an Apex 6 Pro running firmware 9.0.8.6 passed a
[physical Fusion pulse test](../development/xhaptics.md#play-live-fusion).
SDL3 sent 260 ms requests through the Linux evdev gamepad, with low/high
levels of 25,000/15,000. The operator felt one ordinary pulse before
streaming, three Fusion pulses during playback and one ordinary pulse
after normal exit. Ordinary rumble felt stronger.

The five-second run used silent audio, balanced HPSS, texture-high Fusion,
responsive auto gain and the default routing profile from 5.0.2.12.
With zero audio input, the three bursts on each grip came from the live
rumble requests. Peak absolute samples were 0.470 left and 0.374 right.
The sender wrote 624 packets with no drops, underruns or resyncs. Host
write completions averaged 8.003 ms apart, with a maximum gap of 9.99 ms.
These intervals measure host pacing, not actuator latency.

A second run tested Ctrl+C during active output. After one 260 ms Fusion
pulse, the harness requested a 600 ms pulse. About 250 ms into that pulse
it sent Ctrl+C to the playback terminal and immediately stopped the SDL
request. The last packet carried signal on both grips 3.24 ms before Ctrl+C.
The operator felt a slightly shorter second pulse. Because the harness also
stopped the request, pulse length alone cannot establish cleanup timing.

The sender wrote 192 packets without drops, underruns or resyncs. The pad
acknowledged reporting off. The playback process group exited cleanly in
128 ms and the harness reacquired the device claim. The ordinary pulse
after Ctrl+C felt similar to the baseline pulse and produced no rumble
reports on a separate hidraw reader.

The active slot and exported mapping, lighting and motor blocks matched
before and after each run. These checks do not establish exact motor-mode
restoration or sustained playback with simultaneous game audio and rumble.

A separate ordinary rumble check with Fusion off used 260 ms pulses at
25,000/0, 0/25,000 and 25,000/25,000. The operator described the left grip
as lower in pitch and stronger and the right as higher in pitch and weaker.
Both grips responded. Frequency and mechanical amplitude were not measured.

### Apex 6 Pro trigger-only Fusion strength

On December 10, 2026, two runs on Pro firmware 9.0.8.6 used silent audio,
RT held, LT released and grip streaming disabled. SDL3 sent three 650 ms
rumble requests per run at low/high levels of 40,000/55,000. The receiver
reported 156/214 in both runs. Both used the original Texture High carriers
and the default 20/80 left/right weights.

Flydigi’s xHaptics UI scales native trigger strength from 10% to 150%
in 10 percentage point steps. It divides the displayed percentage by
150 and rounds to four decimal places for `trigger.mix.fusion.gain`.
A temporary profile changed only that gain.

| Native trigger strength | Fusion gain | Peak trigger sample |
|---|---:|---:|
| 100% (default) | 0.6667 | 0.522 |
| 150% | 1.0000 | 0.721 |

The operator felt stronger trigger vibration at 150%. The 38% increase
in peak sample magnitude measures the outgoing waveform. The default
profile remains unchanged.

At 150%, the operator also felt the three middle pulses in the palms.
They felt close to the ordinary rumble pulses before and after streaming.
Both grip waveform columns stayed neutral. The test did not isolate the
grip motors from vibration transmitted through the controller body.

### RT binding during grip-only Fusion

On December 10, 2026, an Apex 6 Pro on firmware 9.0.8.6 had both
firmware trigger bindings (Mode 2) and the grips enabled at level 5.
With RT held and LT released, SDL3 sent five identical 650 ms rumble
requests at low/high levels of 40,000/55,000. The first and last used
ordinary rumble. The three middle pulses ran during six seconds of
`fusion-play --no-triggers` with silent audio.

On the repeat run, the operator felt RT vibrate on the first and last
pulses. During all three middle pulses the grips vibrated and RT stayed
silent. RT travel stayed at 204–217 of 255 during streaming. All 749
packets enabled only the grips. There were no drops, underruns or resyncs.
The active slot, mapping, lighting, motor block and global settings matched
the pre-test snapshot. This confirms RT binding resumed after normal exit.
LT and interrupted playback were outside this test.

### Apex 6 Pro grip recovery after an underrun

On December 10, 2026, a seven-second run on Pro firmware 9.0.8.6 paused
synthetic audio delivery for 500 ms with RT held. With audio alone the
operator could not feel the grips. Offline reconstruction matched all 810
logged waveform prefixes and packet peaks from the repeat run. The Pro
firmware halved each grip sample’s signed distance from 128 and interpolated
between samples. In emulation about 78% of the resulting grip samples were
within one count of neutral on both sides of the gap. This weak signal made
the audio-only run inconclusive.

A controlled repeat added simulated rumble reports (156/214) around the
pause. The operator felt strong vibration in both grips before and after
the gap without releasing RT. The host trace showed 400 waveform writes,
a 450 ms gap and 410 more writes. Both motor setup commands preceded the
first resumed packet. The sender counted two underruns with one prolonged
gap, no drops and no resyncs. The renderer reset once. The active slot,
profile blocks and global settings matched the pre-test snapshot.
The [replay error](apex6.md#native-engine-restoration-investigation)
occurred during cleanup after the last waveform write.

### Apex 6 Pro sustained Fusion pacing

On December 10, 2026, an Apex 6 Pro on firmware 9.0.8.6 ran combined
Fusion through its receiver for 15 minutes. A synthetic source supplied
48 kHz stereo noise in 512-frame blocks. Simulated rumble bursts lasted
500 ms every five seconds. Simulated trigger travel cycled through RT,
neither, LT, both and neither at two-second intervals. This measured host
write timing with real hardware. It did not measure actuator latency or
exercise live PipeWire capture.

The renderer processed 84,373 blocks and produced 899,978 motor ticks.
The sender wrote all 112,497 complete eight-tick packets. The final two
ticks did not fill a packet. There were no dropped blocks or motor samples,
DSP resets, underruns, resyncs or motor mode reinitializations. DSP time
averaged 0.794 ms per block and peaked at 1.425 ms. The longest wait for
DSP processing was 0.109 ms. The sender held 48–64 ticks before each
write until the final queue drain.

Host write completions averaged 8.000 ms apart across all three five-minute
windows. The 99th percentile was 8.018 ms overall. Of 112,496 intervals,
329 exceeded 10 ms and the longest was 10.030 ms. The latest completion
was 2.319 ms after its scheduled send time, so every write finished before
the next scheduled send. The trace showed one setup per motor group and
the usual stop and replay sequence. Slot 0, profile blocks and global
settings matched the pre-test snapshot.

### Forza Horizon 6 grip playback

On December 9, 2026, an Apex 6 Pro connected through its receiver passed
two 60-second Fusion runs with live game audio and rumble. The first of
two FH6 PipeWire playback streams carried game audio. The second was
silent during the level check. Both runs used the pulse test presets
with the first stream replacing silence. Trigger waveform output was off.

Each run sent 7,496 packets with no dropped audio hops, DSP resets,
dropped motor samples, underruns or sender resyncs. Both grip signals
peaked at full scale. A separate reader saw 609 nonzero rumble reports
in 15 seconds of the first run and 786 in 45 seconds of the second.

During the second run, the operator felt a faint low vibration through
the grips while driving an Audi R8 on smooth asphalt. It made no audible
buzz and disappeared after playback stopped during straight driving.
The test did not isolate audio from game rumble, measure handover timing
or exercise underrun recovery.

### FH6 rumble-only Fusion

On December 10, 2026, the operator verified that the Audi R8 produced
no ordinary rumble while driving straight on asphalt. A 60-second run on
the Apex 6 Pro (9.0.8.6) fed paced silence to Fusion while keeping FH6
rumble, Mode 3 triggers and both grips enabled. The operator felt vibration
when the game produced rumble and silence while driving straight.

A separate reader captured 682 valid rumble reports, 513 with nonzero
levels. Both triggers spanned 0–255. The shared trigger signal peaked at
0.570 with LT alone enabled and 0.567 with RT alone enabled. With RT
enabled, the longest stretch of zero output across all three waveform
columns lasted 2.07 seconds. Driving input ended about 22 seconds into
the run. No telemetry was recorded to associate packets with maneuvers.

The sender wrote 7,500 packets without drops, underruns or resyncs.
The active slot, mapping, lighting, motor block and global settings
matched the pre-test snapshot.

### FH6 combined trigger and grip playback

A second 60-second run on December 10, 2026 added the first FH6 PipeWire
stream to live rumble on the same Pro. The second stream was silent during
the level check. The run used the bundled 5.0.2.12 default mix with Balanced
grips, Punch triggers, Texture High Fusion and Responsive automatic gain.
While driving the Audi R8 straight on asphalt, the operator felt light
vibration in the grips and held triggers where ordinary rumble had been
silent. The operator considered the test a pass at the default gains.

From 1.30 to 5.38 seconds, RT was enabled and the separate reader saw no
nonzero rumble requests. Across 511 packets, median absolute packet peaks
were 0.063 for the trigger, 0.023 for the left grip and 0.021 for the right.
The rumble-only run had zero output on all three channels during its
longest comparable stretch with RT enabled and at least one second since
the last nonzero request. The runs were separate drives. They did not
measure handover timing.

Across the full run, 1,099 of 1,370 valid rumble reports were nonzero.
Both grip signals peaked at 1.0 and the trigger signal at 0.798. The
sender wrote 7,496 packets with no dropped hops, resets, dropped motor
samples, underruns or resyncs. The active slot, mapping, lighting, motor
block and global settings matched the pre-test snapshot.

### Onimusha Auto playback on the Apex 6 Pro

On December 10, 2026, the installed detector on Fedora 45 KDE matched
Onimusha: Way of the Sword under Proton (`OnimushaWotS.exe`, catalog ID
`3247`). The Pro ran firmware `9.0.8.6`. Firefox was already playing and
the controller remained available until Onimusha produced audio. The voice
build selected the game stream and enabled speech filtering.

| Auto session | Seconds | Packets written | Idle intervals | Left / right grip peaks | Trigger peak |
|---|---:|---:|---:|---:|---:|
| Before power-off | 82 | 8,009 | 2,260 | 0.800 / 0.807 | 0.795 |
| After reconnect | 48 | 5,974 | 0 | 1.000 / 0.833 | 0.797 |

Both sessions reported zero dropped ticks, underruns and resyncs. The peaks
are routed samples. The operator felt grip and trigger feedback in both
sessions. Power-off ended the first launcher with `ENODEV`. One retry found
no controller. The next started on the same UUID and PipeWire serial 13 seconds
after the disconnect.

On game exit the pad became available and the final log remained readable.
Global settings and the active profile's mapping, lighting and motor blocks
matched the backup. On two game exits, PipeWire lost the capture target and
`pw-record` exited with status 1. Diagnostics showed **Failed** both times.
Stopping detection while the game was running produced **Stopped** and exit 0.

Two further launches tested ownership separately. A manual Fusion session
with paced silence and a masked USB DualSense relay each kept the Pro through
five audible game probes. Auto started only after each owner released the pad.
The [physical checklist](../development/xhaptics.md#physical-auto-test) covers
the setup and cleanup.

After adding the shutdown grace period, a separate Fedora PipeWire check
used a silent `pw-play` stream, the live renderer and a stand-in game process.
Removing the stream and exiting the process 1.5 seconds later gave **Stopped**
after 1.52 seconds. Keeping the process alive gave **Failed** after 3.01 seconds.
This check used no controller.

On the Pro with the updated helper, the Onimusha audio stream disappeared
about 0.6 seconds before the game process exited (sampled every 50 ms).
The log retained the underlying `pw-record` error, then reported
`Game exited after audio stream closed` and **Stopped** with exit code 0.
The 50-second session recorded 6,187 packets, 12 idle intervals, one underrun,
no dropped ticks and no resyncs. The pad was available again. Global settings
matched and only the capture timestamp differed between profile backups.

### Trigger pressure and grip activity

The engine samples each enabled trigger's 0–255 pressure. It converts travel
to a percentage, rescales it between `triggerMixStartPct` and
`triggerMixFullPct`, clamps to 0–1 and raises the result to `triggerMixCurve`.
The shared trigger waveform ramps from the previous gain to the larger of the
two new gains over eight samples. Each trigger gets its own enable bit as soon
as its gain exceeds zero.

The grips use a fixed attenuation for the entire eight-tick group whenever
either enabled trigger's gain is positive. For the bundled default profile,
pressure 25 leaves both grip levels alone. Pressure 26 crosses the 10% start
threshold and selects 80% of the current level. A full pull gives the same
grip level. The bundled `enhance` profile retains 40% and `test` retains 60%.

The XInput poller at `1ced8d` tests the selected pad’s button mask,
including the D-pad, either trigger at 30 or above, and each signed stick
axis independently. Absolute values of at least 7,849 on the left or
8,689 on the right count as activity. The branch at `1cee12` updates the
timestamp while active and on the first neutral poll after activity.
A newly selected pad has no recorded activity. At the default settings,
trigger travel of 26–29 enables a trigger without waking idle grips.

Recent controller activity sets the underlying grip gain to one. Once the
activity hold expires, the gain drops by 0.01 per eight ticks. Active grip
Fusion overrides this fade, with a release timer decremented in 8 ms steps.
Trigger attenuation applies after this activity gain. The mixer and router
can therefore be tested using synthetic source waveforms, timestamps and
pressure snapshots. [Go mixer and router](../../xhaptics/routing.go)

### Apex 6 Pro grip sleep and wake

A 40-second grip-only test on an Apex 6 Pro running firmware 9.0.8.6
used paced synthetic stereo noise and the balanced grip preset. A temporary
copy of the default routing profile set `gripActiveHoldSec` to 3. The
controller’s own sleep setting stayed unchanged. The operator confirmed
that the grips woke on input, stayed active while held and faded to silence
after release.

The sender started idle. Across three wakes, the first grip packet went
out 66–69 ms after the launcher forwarded activity to the renderer.
The two completed cycles returned to idle 3.863 and 3.867 seconds after
release. These timings include the playback queue. They measure packet
delivery on the host, not physical motor latency.

The sender wrote 2,146 packets and skipped 2,852 idle packets, with no
drops, underruns or resyncs. After normal exit, the active slot, mapping,
lighting, motor block and global settings matched the pre-test backup
and settings readout. Trigger output was disabled for this test.

### Apex 6 Pro trigger pressure and grip attenuation

On December 10, 2026, two 35-second Mode 3 Fusion runs on Pro firmware
9.0.8.6 used repeating synthetic stereo noise, live controller travel and
the default 5.0.2.12 routing profile. The operator felt the same response
on each trigger. Vibration built with pressure, both grips softened during
pulls and recovered on release, and all vibration stopped on normal exit.

| Trigger tested | Travel | Other trigger | Grip signal retained on each side | Packets sent | Idle groups |
|---|---|---|---|---:|---:|
| LT | 0–255 | RT briefly reached 51 | 80.05% | 4,361 | 12 |
| RT | 0–255 | LT stayed at 0 | 80.07% | 4,373 | 0 |

For each grip, the percentage compares mean eight-sample peaks during
trigger activation with those during release. The comparison matched
positions in the repeating one-second input after the first four seconds
and excluded packets with both triggers enabled. These percentages measure
the outgoing signal. Mode 3 uses a [shared trigger waveform](apex6.md#waveform-routing).

Neither run had drops, underruns or resyncs. After each run the active
slot, mapping, lighting, motor block and global settings matched the
pre-test snapshot.

### Apex 6 Pro combined playback interruption

A third run used the same synthetic input and Mode 3 profile. The harness
sent SIGINT (Ctrl+C) to the playback process group while RT was at 255
and LT was released. The last packet carried signal on the trigger and
both grip channels. The operator confirmed that vibration stopped. Chat
timing prevented a precise comparison with the interrupt. The 121.6 ms
interval from SIGINT to process exit measures host shutdown only.

The sender wrote 1,070 packets with no drops, underruns or resyncs.
Playback exited successfully. The active slot, mapping, lighting, motor
block and global settings matched the pre-test snapshot. These readbacks
cannot establish the firmware’s runtime motor mode.

### Automatic gain

The engine measures two things on each 512-frame hop. A fourth-order
1 kHz Butterworth high-pass filter on the mono mix supplies the absolute
peak. A separate transform of the raw mix measures 50–300 Hz power.
The difference between its 95th and 5th percentiles controls recovery.
Below 4 dB of variation, gain stays down. Between 4 and 8 dB a smoothstep
curve scales the recovery rate, reaching full speed at 8 dB.

| Preset | History | Peak percentile | Hold | Maximum recovery | Recovery deadband | Confidence exponent |
|---|---:|---:|---:|---:|---:|---:|
| Responsive | 3 s (282 hops) | 95 | 0.5 s | 3 dB/s | 1 dB | 1 |
| Default | 5 s (469 hops) | 97 | 1 s | 1 dB/s | 5 dB | 2 |
| Stable | 10 s (938 hops) | 99 | 2 s | 0.3 dB/s | 1 dB | 2 |

All three start with a tracked peak of −20 dB and target −7 dB, giving
**+13 dB** on a quiet first hop. A peak more than 1 dB above the estimate
immediately moves it to 1 dB below that peak and restarts the hold.
The estimate stays within −25 to −2 dB, giving **−5 to +18 dB** of gain.
Recovery requires a full history, an expired hold and a peak percentile
below the estimate by more than the deadband. At or below −120 dB the
history still advances while the estimate and hold freeze.

The [Go implementation](../../xhaptics/autogain.go) applies the first gain
immediately. Subsequent stereo hops interpolate the change in dB over 512
samples. Mono trigger analysis uses the new gain throughout each hop.
A sequence gap clears signal filters while preserving the estimate. An
explicit stream reset also clears the history, hold and previous gain.

## Offline comparison and timing

The Go implementation keeps one FFT plan and overlap history per channel.
Gonum supplies the forward and inverse real FFT. The project code handles
windowing, reconstruction and sequence gaps. The comparison tool emulates
the pinned executable's numeric routines, including its math functions. It
provides a backed stack and a small allocator for the HPSS lookup tables.
[Go implementation](../../xhaptics/stft.go) · [Gonum FFT](https://pkg.go.dev/gonum.org/v1/gonum@v0.17.0/dsp/fourier#FFT) · [Comparison tool](../../tools/check-xhaptics-stft)

The HPSS separator builds a rolling history of local spectral peaks. For
each bin it compares a percentile of that history against the median of
nearby frequencies in the current hop. The balanced profile retains 29
hops and uses up to seven bins for the median. Broadband attacks can increase
the gain when enough logarithmically spaced bands respond and their magnitudes
rise together. An onset lockout and exponential decay control the boost.
[Separator](../../xhaptics/hpss.go)

The mapper filters each reconstructed channel into three audio bands, each
with four biquad sections. A peak follower and attack/release envelope drive
a sine wave at the band's carrier frequency. In the stereo grip branch the
left source drives the unshifted output, and the right source drives the
phase-shifted output. The raw sums can exceed 1 before downstream processing.
The Go mapper uses single precision for filter state, envelopes and oscillator
phase to reproduce the engine's behavior across hops.
[Carrier mapper](../../xhaptics/mapper.go) · [Stereo grip entry point](../../xhaptics/grip.go)

The grip clock selects sample indices 47, 95, 143 and so on from the
continuous carrier. A 512-frame hop yields 10, 11 and 11 motor frames on
successive calls. Startup or a reset produces 10 silent frames with an invalid
source marker. Each subsequent valid block identifies the preceding audio hop,
which is the one the inverse transform has just reconstructed. The public
`ProcessMotor` and full-rate `Process` methods advance the same clock.

The default grip limiter tracks the mean-square level of each channel at
1 kHz with an 8 ms attack and a 40 ms release. Above 1.25 RMS it scales the
sample by `1.25 / rms`, then clamps output to ±1. After 32 samples at −2.5,
the next sample at −0.8 produces −0.408254. The sixtieth sample at −0.8
produces −0.732013. A simultaneous quiet signal on the other grip stays at
its input level. [Default grip limiter](../../xhaptics/limiter.go) · [Recovery test](../../xhaptics/limiter_test.go)

## Reproduce the comparisons

The first command runs standalone tests and stereo benchmarks. The second
also requires the extracted engine and its presets, plus Python with
`pefile` and `unicorn`.
Omit the `PYTHONPATH` prefix when using system packages.

```sh
go -C xhaptics test -bench BenchmarkStereo -benchmem ./...
PYTHONPATH=work/apex6-research/python-tools tools/check-xhaptics-stft --auto-gain --profiles --fusion --trigger --routing --packets \
  'work/xhaptics-5.0.2.12/unpacked/{app}/xHaptics Engine.exe'
```

For combined game playback, supply a downloaded schema 3 `config.json` or
the packaged default. Omit `--all-hpss-pairs` to check just its selected mix.
The full run applies each pair through temporary per-game settings files.

```sh
app='work/xhaptics-5.0.2.12/unpacked/{app}'
PYTHONPATH=work/apex6-research/python-tools tools/check-xhaptics-game --all-hpss-pairs \
  "$app/xHaptics Engine.exe" "$app/config/x-haptics/game_profiles/default.json"
```

All 15 transform-only hops matched within tolerance, including silence, an impulse, a
bin-centred tone, DC, Nyquist, seeded noise, a skipped hop, a repeated
sequence and a rewind. Each hop compares all 513 complex bins and all 512
reconstructed samples, alternating an identity mask and one that removes
every third bin. Maximum absolute complex-bin error was **0.0004851** and
maximum normalized PCM error was **0.00000500**. The quantizer
matched all 71 fixtures and the packet builder matched
all 48 private frames byte-for-byte, stopping before HID I/O.
[Signal tests](../../xhaptics/stft_test.go) · [Packet fixtures](../../tests/fixtures/apex6-encoder.json)

The [automatic gain comparison](../../xhaptics/autogain_test.go) covered 2,649
hops across all three presets. It varied bass independently of broadband
hits, filled and wrapped each history, and included silence and a sequence
gap. Maximum absolute error was below 0.000002 dB at the stereo ramp
endpoints, below 0.0000002 in normalized stereo PCM and below 0.000000012
in normalized mono PCM.

The profile comparison feeds the same 84 synthetic hops through all five grip
and three trigger presets, 672 preset–hop comparisons in total. Inputs cover
sustained tones, low-level noise, broadband bursts, silence, warm-up, lockout
and a sequence gap during a partial group of 48. At the gap the harness
resets the reference stages to exercise the Linux source-discontinuity policy. Onset decisions
matched on every hop. Across presets the largest absolute errors were
**0.000184** in a masked complex bin, **0.00000587** in reconstructed PCM
and **0.0000139** in a raw carrier sample (rounded up). The reference and Go
produced the same counts, source sequences and validity for all **7,160 stereo
motor frames**. Maximum 1 kHz sample error was **0.00001336** before limiting
and **0.00000394** after limiting in the Go 1.27.4 run (rounded up).
The largest recorded post-limiter error across runs was **0.00000680**.
All eight presets exercised
the grip output path. Separate stereo tests cover independent signals, left-only,
identical and opposite-polarity inputs.
[Profile comparison](../../xhaptics/hpss_test.go) · [Stereo routing and carrier frequency tests](../../xhaptics/grip_test.go)

The `--routing` check compares the [evdev activity test](../../flydigi/xhaptics.py)
against the native XInput branch for 571 states with both prior activity
values. It covers individual buttons, all LT and RT values, stick thresholds
and release. A separate simulated playback run with a one-second hold,
silent audio and LT at 29 produced channel masks 1 → 13 → 1 → 13 as a
button woke the grips, the hold and fade expired, and another press woke
them again. Grip-only playback produced 0 → 12 → 0 → 12. Neither run
exercised physical motors.

The routing comparison exercises the native mixer and full output routine
with 306 synthetic stereo block pairs, including empty and unequal inputs.
It uses the default grip limiter and a unity trigger shaper to isolate the
pressure ramp. All 3,053 routed ticks matched exactly on this build,
including the trigger sample, both grip samples and all four channel bits.
Cases cover independent triggers, non-linear pressure curves, full ducking,
controller inactivity, Fusion release, invalid blocks and resets. A separate
sweep of all 256 pressure values matched the native linear, square-root and
power-2.5 curves within 0.0000001.
[Routing comparison](../../xhaptics/routing_test.go)

On an Intel Core Ultra 9 185H with Go 1.27.4 on Linux/amd64, three runs of
`BenchmarkStereoSTFT` averaged **30.4, 31.7 and 31.6 µs per stereo hop**,
including forward and inverse transforms on both channels. All three measured
**0 B/op and 0 allocs/op** after setup. That uses about 0.3% of the 10,667 µs
hop budget. With the balanced preset, analysis, separation and reconstruction
together took **322–327 µs per stereo hop**. Adding the carrier mapper brought
the stereo path to **411–413 µs**, about **3.9% of the hop budget**, also at
**0 B/op and 0 allocs/op** in all three runs. Three further runs through the
1 kHz grip clock and limiter took **420–431 µs per stereo hop**, about **4% of
the hop budget**, with **0 allocs/op**. These are warmed Go benchmarks.
Full-engine CPU, scheduler jitter, capture-to-motor latency and
physical response remain unmeasured.


## Horizon Data Out replay

On December 10, 2026 a Fedora host received 15,219 local FH6 datagrams,
each 324 bytes long. The 62.4-second drive contained 7,696 active frames,
including 97 with both pedals pressed. It covered a ten-cylinder car,
gear changes, wheel slip, braking and rough surfaces. No puddle depth was
recorded. The recording stayed in ignored local storage. No controller
output was sent during this check.

[The checker](../../tools/check-xhaptics-forza) needs Go, Python with
`pefile` and `unicorn`, the pinned 5.0.2.12 engine and the original
Horizon 6 revision `2026082001` archive. It verifies both SHA-256 hashes.
Use local paths for the two files. The [capture](../development/xhaptics.md#check-forza-horizon-data-out)
is optional.

```sh
tools/check-xhaptics-forza "$engine" "$fh6_zip"
tools/check-xhaptics-forza "$engine" "$fh6_zip" --trace work/fh6.bin
tools/check-xhaptics-forza "$engine" "$fh6_zip" --trace work/fh6.bin --include-menu
```

The test calls the profile compiler at RVA `19ffe0`, supplies its result
in place of the Windows TLS lookup and runs the parser (`1f3330`), feed
(`1fc560`) and tick (`1fa2b0`) routines offline. It assumes linear grips.
The trace comparison starts the 8 ms clock on the first active datagram,
preserves receive timing and normally stops at the first menu packet.
Both replay modes process up to 100 seconds or 16,000 frames. The checker
compares both pre-routing trigger blocks,
the control byte and all 24 interleaved samples. It also checks whether
each tick produces a waveform report.

The synthetic checks matched 248 decoder decisions, 1,024 routing cases,
2,048 isolated RPM blocks, trigger data and control bytes on 480 pedal
reports, and 1,440 complete payloads for smooth roads and idle transitions.
The checker also matched 36 shift buffers, 30 repeating effects and 639
complete event reports per preset. These cover launch slip, gear changes,
wheel lock, the rev limiter and asymmetric road surfaces. The captured
drive peaked below the Balanced redline threshold.

| FH6 preset | Motor ticks | Matched 25-byte payloads | Matched ticks without output | LT selected | RT selected | Trigger column off |
|---|---:|---:|---:|---:|---:|---:|
| Balanced | 7,804 | 7,804 | 0 | 674 | 6,772 | 358 |
| Enhanced | 7,804 | 7,786 | 18 | 1,142 | 0 | 6,644 |

With `--include-menu`, the checker also replayed the 1,333 menu datagrams
following the drive. All 9,127 ticks per preset matched. Balanced sent
7,825 waveforms and had 1,302 quiet ticks. Enhanced sent 7,833 and had
1,294 quiet ticks.

Both synthesized trigger blocks matched for every report. Neither preset
selected both on this drive. Enhanced had a silent RT block throughout.
Pro firmware 9.0.8.6 routes that single column to both trigger paths
regardless of the selector. See [selector behavior](../protocol/waveforms.md).

A shift can interrupt wheel lock. The engine saves the phase and envelope
until the next lock request, even across a quiet interval. Grip synthesis
includes combustion engine idle, acceleration, shift transients, tire slip,
ABS, wheel lock and changing road texture. During the primary part of a grip
shift, the engine updates its amplitude and holds the carrier phase. In the
Balanced tail the carrier advances again, even when the engine bed is quiet.
Enhanced has only the primary phase. Switching between engine and road or
braking effects can blend over 32 samples. [Grip shift playback](horizon-grip-playback.md)

The six source waveforms total 800 bytes, including the 96-byte impact
waveform at RVA `316810`. The downloader verifies the installer, skips
padding between the waveform tables and verifies the assembled bank against
SHA-256 `df730648900f531a0773b82962be1e89b7e0f63093a20d15841a841cd56988fa`. The renderer reads the same data locally. Only the offline
reference checker runs Windows instructions.

The [UDP command](../development/xhaptics.md#preview-and-test-horizon-playback)
delivered 151 packets per preset to a mock Pro in a local test with a menu
pause, resume and telemetry timeout. Both runs restored the original motor
modes with zero dropped packets. A separate CLI smoke test opened both
installed presets for each of Horizon 4, 5 and 6. All six sessions delivered
31 reports to a mock Pro without drops. The [effect trace](#horizon-telemetry-effect-trace)
extends the comparison to electric vehicles, water, collisions and landings.

On December 11, 2026, the Fedora CLI ran FH6 Balanced for 60 seconds on an
Apex 6 Pro with firmware 9.0.8.6. It wrote 7,490 waveform reports to the
controller and dropped seven. Readback after exit matched the original
slot, mapping, lighting, 64-byte motor block and global settings.
The tester described the overall feedback as feeling OK. With both
triggers held, the buzz felt paired at times and separate at others.
Both trigger paths received the same Mode 3 waveform. The independently
driven grips may have contributed to the sensation of separation.

A second 60-second run used FH6 Enhanced on the same Pro. The CLI wrote
7,463 reports and dropped six. Of the delivered reports, 1,050 selected LT
and 6,413 disabled the trigger column. Both Linux gamepad axes reached 255
and returned to zero before and during playback. While the stream was active,
evdev reported 98 distinct LT values and 195 distinct RT values. It recorded
each trigger fully pressed with the other released, both fully pressed, and
both released. The active profile and global settings matched after exit.
The tester tentatively described Enhanced as softer overall and found the
two drives hard to compare.

### Horizon telemetry effect trace

The [effect checker](../../tools/trace-xhaptics-forza) exercises the released
Balanced and Enhanced presets with the linear and rotary grip capabilities.
It runs the pinned Windows engine locally. Both implementations receive the
same datagrams at the same times. The comparison checks packet acceptance,
mode commands, whether a waveform is sent, its enable mask and all 24
samples. A fake controller verifies the Python sender's HID report bytes,
order and checksums. The checker generates the reference data in a temporary
directory.

```sh
tools/trace-xhaptics-forza "$engine" "$fh4_zip"
tools/trace-xhaptics-forza "$engine" "$fh5_zip" --rotary-grips
tools/trace-xhaptics-forza "$engine" "$fh6_zip" --case curb --case 'slip+limiter'
```

The matrix covers Horizon 4 (`444`), 5 (`268`) and 6 (`3230`), archive
revision `2026082001`. Each combination of game, preset and grip capability
matched all 126 cases of 234 motor ticks, for 353,808 matching ticks.
The cases include electric and combustion vehicles, water, collision and
suspension events, simultaneous effects and interruptions, several receipts
per motor tick, menus, telemetry expiry and restart. The
[recorded FH6 drive](#horizon-data-out-replay) exercises a separate input.

#### Stock effect branch audit

The corrected mixer matches the Windows reference on all 923,680 motor ticks
in the stock FH4, FH5 and FH6 replay inventory. The [Horizon effect audit](horizon-effects.md)
describes the five output differences, including a held ABS pulse during
ordinary acceleration, and records the remaining coverage gaps.

#### Racing engine routines

RVAs refer to the 5.0.2.12 executable with SHA-256
`f98397ae3fdef32925335c64b5d6b446b9e67c498502f8b3233a4a77498ffb26`.

| Stage | Windows routines | Native implementation |
|---|---|---|
| Telemetry | `1f3330` decodes the dash layout. `1fc560` orders packets and supplies receipt-time data to the selectors. | [Decoder and stream](../../xhaptics/forza/telemetry.go) |
| Pedals | `210ac0` selects pedal effects, `1fbca0` renders RPM, `212640` computes wheel-lock strength and `2164b0` advances the sampled loops. | [Pedals](../../xhaptics/forza/pedals.go), [wheel lock](../../xhaptics/forza/lock.go), [sample playback](../../xhaptics/forza/samples.go) |
| Grip candidates | `202d20` evaluates collisions (`1ff620`), suspension (`200020`), wheel contacts (`200640`) and their holds (`1fed90`). | [Grip selector](../../xhaptics/forza/grips.go), [impact](../../xhaptics/forza/impact.go), [wheel contacts](../../xhaptics/forza/surface_effects.go) |
| Grip playback | `205e30` updates effect slots, `20eff0` selects the slot to render, `205700` advances the engine bed and `209490` synthesizes body effects. | [Engine bed](../../xhaptics/forza/bed.go), [road texture](../../xhaptics/forza/road.go) |
| Motor tick | `1fa2b0` advances the adapter. `1f7ed0` selects one trigger column, `1f7150` scales the grips and `1fd0c0` builds the waveform report. | [Mixer](../../xhaptics/forza/mixer.go), [packet builder](../../xhaptics/forza/output.go), [HID sender](../../flydigi/xhaptics_racing.py) |

The adapter advances eight 1 kHz samples per 8 ms motor tick. Wheelspin can
continue releasing after the selector requests the limiter. A shift can
suspend the wheel-lock phase and envelope until the next lock request.
When a pedal shift ends, the next motor tick can start a cached pedal effect
without another datagram. On the grips, an impact pauses the shift waveform
through the strike and quiet period. The shift resumes under the recovery
fade. The engine vibration waits for a new datagram after the quiet period.
Identical active trigger blocks select both sides. Otherwise the stronger
block wins, with RT winning ties. Generator activity can request a neutral
report even when neither trigger exceeds one count above or below 128.

| Tick condition | Controller traffic |
|---|---|
| First software output | Set target `02` to mode `03 06 40`. With linear grips also set target `12` to mode `02 40 00`. Send the `57` waveform in the same tick. |
| Nonzero depth on any wheel persists for 80 ms | Set target `02` to mode `00`, disable linear-grip streaming if present, then set target `12` to native mode `01 40`. Pedal clocks continue under water. |
| All four depths stay zero for 250 ms | Reset grip playback and return an empty tick. Software setup can resume on the following tick. |
| More than 500 ms since the last accepted datagram | Clear playback and setup state, preserving the last game timestamp for ordering. Expiry itself sends zero controller reports. |

The Windows output worker (`1ede90`) waits for each HID write before its next
motor decision. UDP receipt continues during the write. A delay of more than
two motor periods resets the schedule. In Balanced, a new datagram can end
the shift request at 185 ms. The motor guard expires at 218 ms. In the
175 ms stall replay, the trigger shift resumes from its saved sample when
output restarts. With no new telemetry, nine more reports carry the audible shift. On exit,
the Windows racing worker (`1f0ac0`) closes the transport. OpenFlydigi also
restores the controller's saved motor settings.

### FH6 desktop Manual and Auto on the Apex 6 Pro

On December 11, 2026 the tester confirmed desktop Manual playback with
Balanced. Diagnostics recorded 8,142 reports. The change in grip feel was
clearest on asphalt.

With FH6 already running and Manual stopped, starting the installed Fedora
game detector selected Balanced on the same Pro and bound UDP port 5300.
The tester felt vibration on asphalt without pressing Start. The pause menu
held the counter at 3,652 for 27 seconds. Resuming the drive advanced the
counter within the same Auto session.

Normal game exit left Diagnostics at **Stopped** after 95 seconds, with
4,641 waveform reports sent and 12 dropped. The port and controller were
free while detection was still running. The active profile and global
settings matched the pre-test readback.
