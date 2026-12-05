# xHaptics 5.0.2.12 and the Linux audio engine

The [Go renderer](#render-a-recording) converts 48 kHz stereo recordings
or a [live game stream](#preview-a-live-game) into 1 kHz left and right grip samples.
It reproduces optional [automatic gain](#automatic-gain), spectral analysis,
transient separation, reconstruction, three-band carrier synthesis, motor
timing, the default grip limiter and trigger-pressure routing. The Go library
also [synthesizes Fusion](#fusion-reference-checks) from supplied rumble
snapshots and stereo audio. The [Fusion preview](#preview-live-fusion)
accepts live Apex 6 rumble alongside PipeWire or paced silence.

[Reference comparisons](#reproduce-the-comparisons) exercise the signal
path against the pinned Windows executable. [Experimental playback](#play-live-fusion)
routes the mixed samples to the linear grips. The integrated path has
been checked on a mock pad only.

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
grip/trigger mixes and a 70 ms handover. Treat these as template values.
Flydigi's bundled config guide says that a game's delivered profile selection
takes precedence. In particular a preset-v1 grip style disables Fusion,
while a fusion-v2 style supplies its own Fusion and grip parameters. The
game catalog and the controller's stored motor profiles are separate inputs.
[Game catalog findings](findings-games.md#apex-6-xhaptics-catalog) · [Earlier engine evidence](findings-apex6.md#evidence-and-versions)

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
settings. Numeric comparisons cover the HPSS grip output and the routing of
already-generated HPSS and Fusion samples. The packet builder has separate fixtures.

### Fusion reference checks

`--fusion` compares [Go Fusion](../xhaptics/fusion.go) with the pinned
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

The [comparison](../xhaptics/fusion_test.go) checks five presets over
68 hops each, including delay-buffer wraparound. Constant trigger and grip
signals expose the exact mute boundaries with 20 ms trigger and 70 ms grip
handover settings. A second mix uses Balanced HPSS from the same PCM with
0.8 Fusion gain and 0.3 HPSS gain. Both comparisons end at the grip mixer.
The separate `--auto-gain` and `--routing` checks cover the upstream gain
ramp and downstream processing.

Across 348,160 individual channel samples, Go matched every native rumble
envelope exactly. Maximum absolute carrier error was **0.000000477**.
Across 3,625 stereo ticks, maximum absolute mixed sample error was
**0.000000358** with constant audio contributions and **0.00000138** with
Balanced HPSS. Trigger handover matched exactly. The Python check also
compares the native envelope to a separate double-precision calculation.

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
The test did not play synthesized Fusion or exercise a game.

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

Recent controller activity sets the underlying grip gain to one. Once the
activity hold expires, the gain drops by 0.01 per eight ticks. Active grip
Fusion overrides this fade, with a release timer decremented in 8 ms steps.
Trigger attenuation applies after this activity gain. The mixer and router
can therefore be tested using synthetic source waveforms, timestamps and
pressure snapshots. [Go mixer and router](../xhaptics/routing.go)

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

The [Go implementation](../xhaptics/autogain.go) applies the first gain
immediately and interpolates subsequent changes in dB over 512 samples.
A sequence gap clears signal filters while preserving the estimate. An
explicit stream reset also clears the history, hold and previous gain.

## Offline comparison and timing

The Go implementation keeps one FFT plan and overlap history per channel.
Gonum supplies the forward and inverse real FFT. The project code handles
windowing, reconstruction and sequence gaps. The comparison tool emulates
the pinned executable's numeric routines, including its math functions. It
provides a backed stack and a small allocator for the HPSS lookup tables.
[Go implementation](../xhaptics/stft.go) · [Gonum FFT](https://pkg.go.dev/gonum.org/v1/gonum@v0.17.0/dsp/fourier#FFT) · [Comparison tool](../tools/check-xhaptics-stft)

The HPSS separator builds a rolling history of local spectral peaks. For
each bin it compares a percentile of that history against the median of
nearby frequencies in the current hop. The balanced profile retains 29
hops and uses up to seven bins for the median. Broadband attacks can increase
the gain when enough logarithmically spaced bands respond and their magnitudes
rise together. An onset lockout and exponential decay control the boost.
[Separator](../xhaptics/hpss.go)

The mapper filters each reconstructed channel into three audio bands, each
with four biquad sections. A peak follower and attack/release envelope drive
a sine wave at the band's carrier frequency. In the stereo grip branch the
left source drives the unshifted output, and the right source drives the
phase-shifted output. The raw sums can exceed 1 before downstream processing.
The Go mapper uses single precision for filter state, envelopes and oscillator
phase to reproduce the engine's behavior across hops.
[Carrier mapper](../xhaptics/mapper.go) · [Stereo grip entry point](../xhaptics/grip.go)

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
its input level. [Default grip limiter](../xhaptics/limiter.go) · [Recovery test](../xhaptics/limiter_test.go)

### Render a recording

Use Go 1.24 or newer. The [standalone tests](../README.md#tests) require
the Go module dependencies. The examples below also need FFmpeg and the
extracted 5.0.2.12 presets, which are excluded from Git. Run the commands
from the checkout root in the same shell.

```sh
research="$PWD/work/xhaptics-5.0.2.12"
```

If you already have a local Go toolchain and populated module cache in
that directory, you can optionally work offline.

```sh
export PATH="$research/go/bin:$PATH" GOPATH="$research/go-work" GOCACHE="$research/go-cache"
export GOTOOLCHAIN=local GOPROXY=off
```

From the repository root, render a recording with the extracted balanced grip
preset. FFmpeg decodes the recording into interleaved stereo signed 16-bit
little-endian PCM. The Go command writes headerless stereo float32
little-endian samples, left grip first, at 1,000 frames per second.

```sh
preset="$research/unpacked/{app}/config/x-haptics/dsp_profiles/grip_dsp/hpss-balanced.json"
ffmpeg -v error -i game.wav -ac 2 -ar 48000 -f s16le - |
  go -C xhaptics run ./cmd/xhaptics-render -profile "$preset" > grips.f32le
```

The renderer preserves the 512-frame reconstruction delay and flushes the
final hop, trimming ticks that belong only to padding. A one-second input
produces 1,010 stereo motor frames, including 10 silent startup frames.
The HPSS mixer gain stays at unity through the default limiter. By default
the input passes through unchanged. To use the template's Responsive preset,
add `-auto-gain "$gain"` to either recording or live commands. Choose
`default.json` or `stable.json` in the same directory for slower recovery.

```sh
gain="$research/unpacked/{app}/config/x-haptics/dsp_profiles/auto_gain/responsive.json"
```

[Renderer](../xhaptics/cmd/xhaptics-render/main.go)

To preview a held right trigger, supply the game's runtime settings and a
pressure from 0 to 255. Use `-lt` for left trigger pressure. The preview
simulates a continuously active controller with both pairs enabled. It
writes only the two grip channels. At `-rt 26` the default profile retains
80% of the grip level.

```sh
policy="$research/unpacked/{app}/config/x-haptics/game_profiles/default.json"
ffmpeg -v error -i game.wav -ac 2 -ar 48000 -f s16le - |
  go -C xhaptics run ./cmd/xhaptics-render -profile "$preset" \
    -routing-profile "$policy" -rt 26 > grips-held.f32le
```

### Preview a live game

Use the Go environment and `preset` from [Render a recording](#render-a-recording)
on the host with the game's PipeWire session. Live mode needs `pw-dump` and
`pw-record`. Start the game and list playback streams.

```sh
go -C xhaptics run ./cmd/xhaptics-render -list
```

The columns give the object serial, application, node and media name.
Choose the game's serial from the first column. Refresh the list after a
game restart. PipeWire node IDs from `wpctl status` can differ from serials.

```sh
serial=1234  # replace with the game's serial
go -C xhaptics run ./cmd/xhaptics-render -profile "$preset" \
  -auto-gain "$gain" -stream "$serial" -duration 15s > /dev/null
```

Omit `-duration` to run until Ctrl+C. Redirect stdout to a file to keep the
1 kHz stereo f32le grip samples. The preview makes no controller writes.
Each complete 512-frame input hop produces 10 or 11 motor frames. The first
block is silent. It discards the partial tail and skips the offline flush.
The same pressure preview options work in both modes. For a live
`-routing-profile`, use `-pressure-stdin` in place of fixed pressures to
read successive unsigned byte pairs (LT, RT). Each hop uses the latest
complete pair. This controls grip ducking only. The trigger waveform is
still silent.

The [capture worker](../xhaptics/cmd/xhaptics-render/live.go) checks for a
playback stream and asks PipeWire to disable fallback and reconnection.
It requests 48 kHz stereo float PCM with 256 frames of latency. A reader
assembles complete hops and timestamps them on receipt. A four-hop queue
evicts the oldest hop on overflow. Sequence gaps and pauses over 100 ms
reset the DSP, limiter and pressure router. On exit, stderr reports hop and
motor counts, queue drops, resets, DSP time, queue delay and absolute peaks.
With automatic gain enabled it also reports minimum, maximum and final gain in dB.
An audible input can still produce zero grip output below the preset thresholds.

These timestamps measure arrival at the Go process. The raw pipe omits graph
timestamps and xrun flags, so the counters cover only observed gaps and local
queue drops. They cannot establish end-to-end latency or lossless capture.

For a ten-second test during active gameplay, compare live output with an
offline replay of the same PCM held in memory. The test compares every
emitted byte. If the input is audible but the grips stay quiet, it reports
a skip after comparison. Use `-f32` to render a separate
48 kHz stereo f32le recording from stdin.

```sh
XHAPTICS_TEST_SERIAL="$serial" XHAPTICS_TEST_PROFILE="$preset" \
  go -C xhaptics test -count=1 -v -run '^TestPipeWireReplay$' ./cmd/xhaptics-render
```

During a Final Fantasy XIV session, a 15-second balanced preview produced
14,976 stereo motor frames with no observed queue drops or resets. Quieter
background music also produced stretches of zero output with the balanced
and sensitive presets. For a diagnostic replay, lowering all three balanced
mapper thresholds to −65 dB produced nonzero output on both sides. A second
replay with the original balanced preset also produced nonzero output on
both sides. Each run matched the offline replay byte for byte across 9,973
stereo motor frames. The balanced run averaged 405 µs per 512-frame hop
with a maximum of 832 µs and no observed queue drops or resets. These
comparisons check the Linux streaming path. The shipped presets remain unchanged.

### Preview live Fusion

Build the renderer first. The Python launcher claims the selected pad,
checks its UUID and linear grip support, opens a second read-only hidraw
descriptor and verifies the reporting status replies. It passes that
descriptor to the worker with `-rumble-fd`. On exit it checks the UUID
again before disabling reporting. This temporarily enables reporting
only. The tested pad still plays ordinary game rumble.
The synthesized waveform goes to stdout.

From the checkout root, with `research` set as in [Render a recording](#render-a-recording),
run this ten-second preview. Trigger rumble from a game or test tool
during the preview. The reader gets the requests directly from the pad.

```sh
config="$research/unpacked/{app}/config/x-haptics"
dsp="$config/dsp_profiles"
go -C xhaptics build -o "$research/xhaptics-render" ./cmd/xhaptics-render
tools/flydigi-apex6 --experimental fusion-preview "$research/xhaptics-render" \
  -stream silence -duration 10s -profile "$dsp/grip_dsp/hpss-balanced.json" \
  -fusion "$dsp/fusion_dsp/texture-high.json" -auto-gain "$dsp/auto_gain/responsive.json" \
  -routing-profile "$config/game_profiles/default.json" > grips-fusion.f32le
```

Select a particular pad with `--device` before `fusion-preview` if necessary.
Replace `silence` with a PipeWire playback serial for game audio. Silence
requires a positive duration. The preview uses the pinned default mix
of 0.3 HPSS gain, 0.8 Fusion gain and 70 ms grip handover. The optional
routing profile supplies runtime pressure and activity settings only.
The renderer does not resolve per-game styles.

The [reader](../xhaptics/cmd/xhaptics-render/rumble.go) timestamps recognized
reports on receipt. Each complete audio hop retains the latest report
available when queued. The worker checks its age again before synthesis.
A bad checksum replaces the previous levels, and reports older than 250 ms
release the rumble window. Status replies leave the snapshot unchanged.
A reader failure cancels capture. The limiter and optional router process
the mixed block, including the Fusion activity flag.

In a hardware-free replay of the two [HID captures](#apex-6-pro-rumble-reporting),
both sets of five reported pulses yielded five separate stereo bursts over
silence with no dropped hops or resets. This verifies the reader and renderer
with recorded input. Playback of the synthesized bursts on a pad remains
untested.

### Play live Fusion

Use the build and preset paths from [Preview live Fusion](#preview-live-fusion).
Stop any active relay and select an Apex 6 with linear grips. This command
turns on rumble reporting and grip streaming. The tested Pro suppresses
ordinary game rumble during streaming. Trigger waveform output is disabled.

```sh
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental fusion-play \
  "$research/xhaptics-render" -stream silence -duration 10s \
  -profile "$dsp/grip_dsp/hpss-balanced.json" \
  -fusion "$dsp/fusion_dsp/texture-high.json" -auto-gain "$dsp/auto_gain/responsive.json" \
  -routing-profile "$config/game_profiles/default.json"
```

Use a playback serial instead of `silence` to include game audio. The
[Python session](../flydigi/xhaptics.py) reads the same stereo f32le pipe
as the preview and calls `GripSession.feed_motor`. It starts streaming on
the first complete stereo pair. The 10/11/11-pair hop cycle spans four
eight-pair packets. The sender uses a monotonic clock and queue depth.
No per-sample timestamps cross this pipe.

- Native producer `f4610` discards the oldest samples above 200 queued pairs.
- At `fb068` the sender waits for 24 pairs before the first packet. Once
  primed, it needs only eight. It retains a short tail, counts an underrun
  once per starvation episode and retries after about 1 ms (`fbf30`).
- Above 80 pairs it drops whole groups of eight to leave 32–39 pairs before
  sending. At `fbdf4` a successful send advances the deadline by 8 ms.
  If the next deadline has passed, the clock restarts from completion.

`tools/check-xhaptics-stft --fusion` compares 54 queue states against
the pinned producer and sender branches up to the packet read. It checks
the queue sizes, flags and counters. It does not emulate Windows thread
scheduling or USB latency. These queue rules apply only to `fusion-play`.

Replaying the two recorded rumble sequences through the Go worker and a
mock Apex 6 produced five distinct bursts each, with neutral trigger bytes.
One run used paced silence and the other a simulated PipeWire recorder.
A recorder that drifted behind the audio clock caused five underruns in
four seconds. Both runs at the intended rate completed without underruns,
drops or resyncs. Physical Fusion playback still needs verification.

On a clean renderer exit Python finishes complete packets from a primed
queue. It discards incomplete tails. Worker errors interrupt playback.
The session stops streaming, replays current motor settings and disables
reporting with UUID checks. Ctrl-C also runs cleanup. A disconnected pad
cannot receive cleanup. See [grip lifecycle limitations](apex6-cli.md#grip-audio).

### Experimental grip delivery

A temporary Python harness fed the renderer’s 1 kHz pairs directly to
[`GripSession.feed_motor`](../flydigi/waveform.py) on an Apex 6 Pro over
the dongle. It read both trigger axes from the same physical USB device.
During a 45-second Final Fantasy XIV flight with the balanced preset, both
triggers were held above the default mixing threshold for about 34 seconds.
The highest absolute grip level was 0.0174. Only 29 of 45,076 received
stereo pairs exceeded 0.004 on either side.

The renderer reported no dropped hops. The HID session sent 4,861 reports,
dropped 7,361 sample pairs and filled 1,200 missing pairs with neutral
output. Investigate packet pacing separately from signal strength before
integrating live delivery. Motor RAM matched the pre-test snapshot after
shutdown. That check cannot confirm the firmware’s runtime mode or which
samples were felt. The tester could not confirm distinct vibration.
The preview CLI itself still writes only to stdout.

Twelve read-only checks on the same dongle outside playback measured a
median of 5.94 ms for the UUID and 35.58 ms for the active slot. The pair
took 41.94 ms at the median, longer than five 8 ms packet intervals.
Replaying that fixed delay on the mock session clock for 45 seconds gave
4,865 reports versus 5,625 without delay. The observed 4,861 reports are
consistent with blocking checks dominating the timing loss.

The current session verifies identity and slot on open. During playback it
checks the open descriptor for hangups and handles failed writes. It verifies
the UUID before cleanup and reads fresh motor settings. The 45-second mock
test now sends all 5,625 reports with no status commands.

A follow-up 28-second Diablo IV combat test used the physical dongle,
Balanced grip separation and Responsive automatic gain. In-game vibration
was disabled. The harness sent 3,501 reports with 14 dropped stereo pairs
and no underruns. The renderer reported no dropped hops or resets. Gain
ranged from −2.66 to +13 dB and ended at +1.61 dB. Both grips reached
full scale, and 20,556 of 28,043 pairs exceeded 0.004 on either side.
The tester felt vibration. Motor RAM matched the pre-test snapshot after
shutdown. This short run did not test sustained pacing or Fusion.

### Reproduce the comparisons

The first command runs standalone tests and stereo benchmarks. The second
also requires the extracted engine and its presets, plus Python with
`pefile` and `unicorn`.
Omit the `PYTHONPATH` prefix when using system packages.

```sh
go -C xhaptics test -bench BenchmarkStereo -benchmem ./...
PYTHONPATH=work/apex6-research/python-tools tools/check-xhaptics-stft --auto-gain --profiles --fusion --routing --packets \
  'work/xhaptics-5.0.2.12/unpacked/{app}/xHaptics Engine.exe'
```

All 15 transform-only hops matched within tolerance, including silence, an impulse, a
bin-centred tone, DC, Nyquist, seeded noise, a skipped hop, a repeated
sequence and a rewind. Each hop compares all 513 complex bins and all 512
reconstructed samples, alternating an identity mask and one that removes
every third bin. Maximum absolute complex-bin error was **0.0004851** and
maximum normalized PCM error was **0.00000500**. The quantizer
matched all 71 fixtures and the packet builder matched
all 48 private frames byte-for-byte, stopping before HID I/O.
[Signal tests](../xhaptics/stft_test.go) · [Packet fixtures](../tests/fixtures/apex6-encoder.json)

The [automatic gain comparison](../xhaptics/autogain_test.go) covered 2,649
hops across all three presets. It varied bass independently of broadband
hits, filled and wrapped each history, and included silence and a sequence
gap. Maximum absolute error was below 0.000002 dB at the stereo ramp
endpoints and below 0.0000002 in normalized stereo PCM.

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
[Profile comparison](../xhaptics/hpss_test.go) · [Stereo routing and carrier frequency tests](../xhaptics/grip_test.go)

The routing comparison exercises the native mixer and full output routine
with 306 synthetic stereo block pairs, including empty and unequal inputs.
It uses the default grip limiter and a unity trigger shaper to isolate the
pressure ramp. All 3,053 routed ticks matched exactly on this build,
including the trigger sample, both grip samples and all four channel bits.
Cases cover independent triggers, non-linear pressure curves, full ducking,
controller inactivity, Fusion release, invalid blocks and resets. A separate
sweep of all 256 pressure values matched the native linear, square-root and
power-2.5 curves within 0.0000001.
[Routing comparison](../xhaptics/routing_test.go)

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

## Linux reimplementation design

The live preview covers capture and grip rendering. The following plan
describes integration with the desktop and controller session.

Use **Go for the game-audio DSP worker and Python for profiles, supervision
and the existing HID session**. Go's real and complex number types keep the
signal path readable, and the measured stereo grip path fits the hop budget.
Run one long-lived Go process per active audio session. Pass a configuration
on session start or change. The current stereo pipe carries grip samples.
Future trigger support will need channel enables and a trigger selector.
The Python owner paces reports independently. This gives the desktop and
daemon their existing Python entry points with a single optional Go binary.
Measure the mixer, capture latency and voice inference as they come online.

1. **Capture timing.** For graph timestamps and explicit discontinuity
   flags, replace the raw pipe with a native [PipeWire stream](https://docs.pipewire.org/page_streams.html).
   Keep the bounded queue and 512-frame hop assembly. Keep locks, inference,
   HID access and logging off the real-time callback.
2. **Game-specific effects.** Repeat the [pulse test](#apex-6-pro-rumble-reporting) with [live Fusion](#preview-live-fusion)
   playing back on the grips. The default trigger shaper, trigger Fusion mix
   and VAD also need dedicated fixtures.
3. **Motor delivery.** Measure the [Fusion sender](#play-live-fusion) on
   hardware, including underrun recovery and cleanup. Keep the existing
   rotary output policy on applicable pads and arbitrate with an active
   DualSense relay before acquiring the pad from the desktop.
4. **Profiles and rollout.** Resolve the selected game's style and revision
   in Python, validate the module references, and pass immutable parameters
   to the worker at a hop boundary. Feed Fusion only after its native rumble
   input, timing and routing have been verified on Linux. For live acceptance,
   compare the same recorded clip through both engines, measure late packets
   and onset delay, then verify motor routing and cleanup on a selected pad.
   The existing daemon can supervise the resulting foreground engine once
   live playback is ready. [Engine registry](../flydigi/auto_engines.py) · [Motor restoration findings](findings-apex6.md#native-engine-restoration-investigation)
