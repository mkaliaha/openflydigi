# xHaptics 5.0.2.12 and the Linux audio engine

Flydigi's web Space Station offered **5.0.2.12** to a client reporting
**5.0.1.4** on December 2, 2026. The release is dated November 26. The Linux
prototype converts 48 kHz stereo game audio into raw grip carrier waveforms
offline. It reproduces spectral analysis, transient separation, reconstruction
and three-band carrier synthesis. Live capture and controller output are pending. [Web Space Station](https://space_station.flydigi.com/) · [Official installer](https://tencent-api.cdn.flydigi.com/app/Flydigi-Engine-5.0.2.12-x64-setup.exe)

## Release evidence

The web app's update request is reproducible with

```sh
curl -fsS -H 'Content-Type: application/json' \
  --data '{"version":"5.0.1.4","app_class_type":22}' \
  https://space_station.flydigi.com/api/Update/software
```

The response supplied the installer URL and `force=false`. The response,
installer, and extracted files are under ignored `work/xhaptics-5.0.2.12/`.
The archive uses Inno Setup 6.7.0. We unpacked it with the existing innounp
2.71.1 under Wine. The release manifest identifies build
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
| Stereo grip setup and processing | `1aee90`, `1af410` | Configures separate STFT, HPSS and mapper state on each side. The stereo branch calls analysis, masking, inverse transform and then the mapper on each channel. |
| Window and analysis | `1d7dd0`, `1d75b0` | Symmetric 1,024-point Hann window with denominator 1,023. Each transform combines the preceding hop with the current one and returns 513 unscaled complex bins spaced 46.875 Hz apart. Startup and sequence gaps clear the preceding hop. |
| HPSS mask | `1d3760`, `1d3c10` | Estimates harmonics across prior hops and percussion across adjacent frequencies. Clips isolated peaks, weights occupied bands and boosts qualifying onsets. Feeds a complex spectrum to the inverse transform. |
| Reconstruction | `1d7f70` | Rebuilds the conjugate half, runs the inverse FFT, applies the window and divides the overlap sum by the accumulated squared-window weights. The first result after reset is silent. Subsequent results reconstruct the preceding hop with an identity mask. |
| Grip mapper | `1d60b0`, `1d6e20` | Initializes at 48 kHz and takes 512 reconstructed samples at a time. The bundled balanced grip profile maps 1–3, 3–6 and 6–12 kHz to 60, 90 and 170 Hz carriers with a 180° right phase offset. |
| Output clocks | `103a3d`, `103ab8` | Diagnostics specify 125 packets/s and 1,000 algorithm samples/s. The PCM hop is 10⅔ ms and the packet period is 8 ms. |
| Private HID frame | `28ac80`, `2942f0`, `293d80` | Selects eight samples from each input, emits trigger, left grip and right grip in that order, uses 128 for disabled columns, then frames command `0x57`. |

The packaged trigger “punch” profile uses 60, 80 and 130 Hz carriers. Fusion
has its own carrier bank, native-rumble window, handover and mix gains. The
fixed Composer stage shapes the mixed signal before grip ducking by trigger
pressure. The packaged Composer default enables trigger shaping with 8 dB
drive and a 0.8 ceiling. The voice detector has per-path attenuation and hold
settings. These values and stage ordering come from the packaged profiles
and config guide. Numeric comparisons cover the transform pair, HPSS mask, raw carrier
waveforms and private frame builder. The carrier and packet comparisons have
separate inputs. The intervening mix and rate conversion still need tracing.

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

Run from the checkout using Go 1.24 or newer. To use the compiler and
dependency cache already present in this workspace, set the following in
the current shell.

```sh
research="$PWD/work/xhaptics-5.0.2.12"
export PATH="$research/go/bin:$PATH" GOPATH="$research/go-work" GOCACHE="$research/go-cache"
export GOTOOLCHAIN=local GOPROXY=off
```

The first command runs standalone tests and stereo benchmarks. The second
also requires the extracted engine and its presets, plus Python with
`pefile` and `unicorn`.

```sh
go -C xhaptics test -bench BenchmarkStereo -benchmem ./...
PYTHONPATH=work/apex6-research/python-tools tools/check-xhaptics-stft --profiles --packets \
  'work/xhaptics-5.0.2.12/unpacked/{app}/xHaptics Engine.exe'
```

All 15 transform-only hops matched within tolerance, including silence, an impulse, a
bin-centred tone, DC, Nyquist, seeded noise, a skipped hop, a repeated
sequence and a rewind. Each hop compares all 513 complex bins and all 512
reconstructed samples, alternating an identity mask and one that removes
every third bin. Maximum absolute complex-bin error was **0.0004851** and
maximum normalized PCM error was **0.00000500**. Independently, the new
quantizer matched all 71 existing fixtures and the new packet builder matched
all 48 private frames byte-for-byte, stopping before HID I/O.
[Signal tests](../xhaptics/stft_test.go) · [Packet fixtures](../tests/fixtures/apex6-encoder.json)

The profile comparison feeds the same 84 synthetic hops through all five grip
and three trigger presets, 672 preset–hop comparisons in total. Inputs cover
sustained tones, low-level noise, broadband bursts, silence, warm-up, lockout
and a sequence gap. At the gap the harness explicitly resets both reference
stages to exercise the Linux source-discontinuity policy. Onset decisions
matched on every hop. Across presets the largest absolute errors were
**0.000184** in a masked complex bin, **0.00000587** in reconstructed PCM
and **0.0000139** in a raw carrier sample (rounded up). Separate stereo tests
cover left-only, identical and opposite-polarity inputs.
[Profile comparison](../xhaptics/hpss_test.go) · [Stereo routing and carrier frequency tests](../xhaptics/grip_test.go)

On an Intel Core Ultra 9 185H with Go 1.27.4 on Linux/amd64, three runs of
`BenchmarkStereoSTFT` averaged **30.4, 31.7 and 31.6 µs per stereo hop**,
including forward and inverse transforms on both channels. All three measured
**0 B/op and 0 allocs/op** after setup. That uses about 0.3% of the 10,667 µs
hop budget. With the balanced preset, analysis, separation and reconstruction
together took **322–327 µs per stereo hop**. Adding the carrier mapper brought
the stereo path to **411–413 µs**, about **3.9% of the hop budget**, also at
**0 B/op and 0 allocs/op** in all three runs. These are warmed Go benchmarks.
Full-engine CPU, scheduler jitter, capture-to-motor latency and
physical response remain unmeasured.

## Linux reimplementation design

Use **Go for the game-audio DSP worker and Python for profiles, supervision
and the existing HID session**. Go's real and complex number types keep the
signal path readable, and the measured stereo grip path fits the hop budget.
Run one long-lived Go process per active audio session. Pass a configuration
on session start or change. Return binary blocks containing the source
sequence, timestamp, channel enables, trigger selector and motor samples.
The Python owner paces reports independently. This gives the desktop and
daemon their existing Python entry points with a single optional Go binary.
Measure the mixer, rate conversion and voice inference as they come online.

1. **Capture and analysis.** Select the game's PipeWire playback stream by
   node identity, negotiate 48 kHz stereo float PCM, and copy timestamped
   buffers into a bounded ring. Let a worker assemble 512-frame hops across
   variable callback sizes. Keep locks, inference, HID access and logging off
   the real-time callback. Reset overlap, HPSS history and carrier phase on a
   source change or dropped audio. [PipeWire stream API](https://docs.pipewire.org/page_streams.html)
2. **First playable effect.** The offline stereo grip path now produces
   independently synthesized left and right carrier samples. Next trace the
   48 kHz to 1 kHz conversion and its position relative to mixing, limiting and
   Composer. Compare the resulting motor-rate samples with the Windows engine
   across hop boundaries. Trigger presets already exercise the shared separator
   and mapper. The trigger routing, Fusion and VAD stages need their own fixtures.
3. **Motor delivery.** Pass timestamped 1 kHz samples from the DSP worker to a
   single session owner. Keep a fractional sample clock across hops. Three
   input hops span 32 motor samples, exactly four eight-sample reports. Use
   the existing packet encoder and session pacing, with a motor-rate input
   method that bypasses the DualSense PCM resampler. Preserve UUID claims,
   feature gating, neutral underruns, bounded backlog and cleanup. Select
   linear grip streaming via `haptic_grip`; use the existing rotary output
   policy on applicable pads. Arbitrate with an active DualSense relay before
   acquiring the pad. [Encoder](../flydigi/gpa6.py) · [Session and pacing](../flydigi/waveform.py) · [Model-specific output](../flydigi/ds5_apex6.py)
4. **Profiles and rollout.** Resolve the selected game's style and revision
   in Python, validate the module references, and pass immutable parameters
   to the worker at a hop boundary. Feed Fusion only after its native rumble
   input, timing and routing have been verified on Linux. For live acceptance,
   compare the same recorded clip through both engines, measure late packets
   and onset delay, then verify motor routing and cleanup on a selected pad.
   The existing daemon can supervise the resulting foreground engine once
   live playback is ready. [Engine registry](../flydigi/auto_engines.py) · [Motor restoration findings](findings-apex6.md#native-engine-restoration-investigation)
