# xHaptics 5.0.2.12 and the Linux audio engine

The [Go renderer](#render-a-recording) converts 48 kHz stereo recordings
or a [live game stream](#preview-a-live-game) into 1 kHz left and right grip samples.
It reproduces optional [automatic gain](../research/xhaptics.md#automatic-gain), spectral analysis,
transient separation, reconstruction, three-band carrier synthesis, motor
timing, the default grip limiter and trigger-pressure routing. The Go library
also [synthesizes Fusion](../research/xhaptics.md#fusion-reference-checks) from supplied rumble
snapshots and stereo audio. [Offline trigger Fusion](../research/xhaptics.md#offline-trigger-fusion)
uses a separate mono preset and the same stereo Fusion samples.
The [Fusion preview](#preview-live-fusion)
accepts live Apex 6 rumble alongside PipeWire or paced silence.

[Reference comparisons](../research/xhaptics.md#reproduce-the-comparisons) exercise the signal
path against the pinned Windows executable. [Experimental playback](#play-live-fusion)
routes the mixed samples to haptic triggers and any linear grips. Two [Forza Horizon 6 runs](../research/xhaptics.md#forza-horizon-6-grip-playback)
verified grip-only playback on an Apex 6 Pro.
Two synthetic audio tests verified [trigger pressure and grip attenuation](../research/xhaptics.md#apex-6-pro-trigger-pressure-and-grip-attenuation).

See the [reference build and signal path](../research/xhaptics.md) for the source of the presets and measurements.

The RPM, DEB and AppImage include the voice-enabled renderer.
For the desktop, start at [Manual playback](#manual-playback). The command-line
examples below use checkout paths. On a native package run `xhaptics-render`
for `bin/xhaptics-render` and `openflydigi-fetch-configs` for `tools/fetch-configs`.
An AppImage accepts the same command names after its filename. For example,
`~/Applications/OpenFlydigi.AppImage xhaptics-render -list` lists audio streams.

## Build the renderer

For a source checkout, install Make and Go 1.24 or newer. From its root, run

```sh
make -C xhaptics
bin/xhaptics-render -help
```

Go downloads Gonum on the first build unless it is already cached.
`make -C xhaptics test` runs the Go tests and vet. Neither building nor
testing requires Flydigi files. `make -C xhaptics clean` removes only
`bin/xhaptics-render`. To use a Go installation outside your PATH, pass
`GO=/path/to/go` to Make.

For optional speech attenuation, use the [voice build](#voice-filtering).

If you already have a local Go toolchain and populated module cache in
the research directory, you can build offline with these settings.

```sh
research="$PWD/work/xhaptics-5.0.2.12"
export PATH="$research/go/bin:$PATH" GOPATH="$research/go-work" GOCACHE="$research/go-cache"
export GOTOOLCHAIN=local GOPROXY=off
make -C xhaptics
```

## Fetch renderer presets

In the desktop app, select the controller and choose **xHaptics → Downloads →
Download shared presets**. The first command below does the same from a source
checkout. Set `config` and `dsp` for the recording and live playback examples.

```sh
tools/fetch-configs --xhaptics
config="${XDG_DATA_HOME:-$HOME/.local/share}/openflydigi/xhaptics/5.0.2.12"
dsp="$config/dsp_profiles"
```

The tool downloads the [pinned 61 MB installer](../research/xhaptics.md#release-evidence)
from Flydigi, checks its SHA-256 and reads the compressed data in memory
with Python's `lzma` module. It never runs the installer. It verifies all
22 DSP profiles and the default game profile against the release manifest
before writing JSON files. It also checks and installs six racing
waveforms as `$config/racing/samples.bin` (800 bytes). Rerun the command
to upgrade a 704-byte bank with the grip impact waveform.
Keep custom presets elsewhere.

For an offline import, pass the installer path after `--xhaptics`.
Only the exact 5.0.2.12 build is supported. This command leaves the Apex 5
catalog and game rules alone. The shared presets are separate from
[game-specific downloads](game-detection.md#apex-6-xhaptics-catalog).

### Check for game-specific tuning

The shared default works with any playback stream. Game detection and
per-game downloads are optional. To refresh the separate xHaptics catalog
and check a game's published settings, run

```sh
tools/fetch-configs --xhaptics-list
tools/fetch-configs --xhaptics-game helldivers2
```

The list shows the game ID, title, process name, published revision and backend.
Use the ID for an ambiguous title. Each audio game check refreshes the catalog,
verifies the package SHA-256, checks the game ID and resolves the referenced
DSP presets. It prints the active preset IDs. The [December comparison](game-detection.md#apex-6-xhaptics-catalog)
found the same settings for all 39 audio games.

The launcher resolves `--profile 3216`, `--profile helldivers2` and other
catalog names offline after either command. It uses the shared default
until a checked package supplies different settings. The downloader keeps
those under `$config/packages/` and removes the managed override if a later
revision returns to the default. Keep your own edits in [user settings](#save-and-restore-settings).
Restart playback after changing which file a game resolves to. The watcher
follows the file selected at startup.

## Check Forza Horizon Data Out

Horizon 4, 5 and 6 have separate UDP packages. Use IDs `444`, `268` and
`3230` respectively. The normal Go build includes the read-only monitor.
No voice libraries, audio presets, PipeWire stream or controller are required.

1. In **HUD and Gameplay**, enable **Data Out**, set the IP address to
   `127.0.0.1` and the port to `5300`. Stop any other listener on that port,
   including the Apex 5 adapter.
2. Run `bin/xhaptics-render forza-monitor -duration 60s` and drive.
   Check that the accepted count increases and speed, RPM, gear and pedals
   follow the game. Menus can send valid packets with `race=false`.
   After 500 ms without fresh data the monitor returns to waiting.
3. For an optional local replay, add `-record work/fh6.bin` with a positive
   duration. Create the directory first. The monitor refuses to overwrite a
   file. Keep recordings out of Git.

### Preview and test Horizon playback

[Fetch the shared presets](#fetch-renderer-presets) for the racing samples,
then download the game package. For Horizon 6, run

```sh
tools/fetch-configs --xhaptics-game 3230
bin/xhaptics-render forza-monitor -profile "$config/racing/3230.json" -preset balanced -duration 60s
```

The downloader checks the archive digest, release, adapter and algorithm,
then replaces both presets together. The preview counts reports by trigger
selection and counts packets with active grips. It never opens a controller. Stop it before running playback.

To test a backed-up Apex 6 Pro, stop other playback on that pad, including
Auto and DualSense. Use the full controller UUID and start driving within
the test window.

```sh
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental forza-play \
  --game 3230 --preset balanced --duration 60s
```

Use `enhanced` for the other preset. On the [FH6 reference drive](../research/xhaptics.md#horizon-data-out-replay)
it sent braking effects with a silent RT block. In Mode 3, Pro firmware
9.0.8.6 routes the selected waveform to both trigger paths regardless
of the LT/RT selector. A released trigger can remain quiet. Check both pedals
individually and together. Check the grips during acceleration, shifts,
braking and rough surfaces. Menu packets allow active effects to decay.
After more than 500 ms without an accepted packet the adapter clears its
playback state. Sustained water switches the controller to native rumble.
Exit with Ctrl+C or let the timer finish to restore the controller settings, then
check trigger travel and both grip modes. Reconnect requires a new run.

The experimental CLI uses Data Out and the native Go renderer. Balanced
and Enhanced each ran for 60 seconds on a physical Pro. With Enhanced
active, Fedora reported full travel and release on each trigger. Both runs
restored the original profile and global settings. The [desktop](#manual-playback)
and Auto launch the same CLI for Horizon UDP. The [effect replay](../research/xhaptics.md#horizon-telemetry-effect-trace)
compares Balanced and Enhanced against Flydigi's motor reports.

## Load a game profile

After fetching presets, use the renderer's `-list` command
to find a playback serial. Set `serial` to that number. For a live test,
review the [playback and cleanup notes](#play-live-fusion) first.

```sh
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental fusion-play \
  --profile default --stream "$serial" --duration 30s
```

With `--stream`, the launcher defaults to `--profile default` and
`bin/xhaptics-render`. For single-pair playback, pass `--no-grips` or
`--no-triggers` to `fusion-play`. To preview stereo grip samples on stdout,
use `fusion-preview` with the same `--profile`, `--stream` and `--duration`.
Both commands read rumble reports from the pad. For an offline check without
a controller, run

```sh
ffmpeg -v error -i game.wav -ac 2 -ar 48000 -f s16le - |
  bin/xhaptics-render -game-profile "$config/game_profiles/default.json" > grips.f32le
```

The renderer reads a schema 2 or 3 game profile at startup.
An explicit selection works even when the top-level `enabled`
flag is false, as in the packaged default. Each requested pair needs at least
one enabled source. The profile supplies audio and Fusion presets, gains,
handover times, trigger weights, input gain, voice filtering and routing.
Matching Fusion references share one processor. Distinct references run
independently. Inline `dsp` overrides merge nested objects and replace arrays.

All 39 audio games in the December 10 catalog start with Balanced grip HPSS
and Punch trigger HPSS. Manual and Auto load the same per-game selections.
The five grip HPSS choices (Balanced, Full Texture, Rounded, Sensitive and
Sharp) can each pair with any of the three trigger choices (Punch, Sensitive
and Vehicle). All 15 pairs passed the [Windows reference replay](../research/xhaptics.md#single-config-game-playback).
Flydigi also ships two classic grip algorithms, `m1` and `layered`. Support
for either can be revisited if a published game profile selects it.

Pass `--profile /path/to/custom.json` to use a local copy. The launcher
uses the downloaded DSP presets for standalone files. Profiles inside
`game_profiles/` use the adjacent `dsp_profiles/` tree. When invoking
the renderer directly, use `-dsp-dir "$dsp"` for a standalone file.
The explicit per-module commands below remain available.

The [voice-enabled renderer](#voice-filtering) loads a profile's speech filter
automatically. Native packages with the optional runtime missing, and source
builds compiled without speech support, warn and continue without filtering. Use `--no-voice` on the launcher
or `-no-voice` on the renderer to skip it.

### Save and restore settings

Use [`tools/xhaptics-profiles`](../../tools/xhaptics-profiles) after fetching
the shared presets. These commands work offline and never open a controller.
Use `default` for global settings. For a specific game, use a catalog ID,
title, process name or a custom game name.

```sh
tools/xhaptics-profiles show default
tools/xhaptics-profiles set default voiceVad.enabled=false
tools/xhaptics-profiles add "My Game" --process MyGame.exe
tools/xhaptics-profiles set "My Game" grip.mix.grip.gain=0.5 trigger.mix.handoverMs=35
tools/xhaptics-profiles show "My Game" --overrides
tools/xhaptics-profiles save "My Game" evening
tools/xhaptics-profiles list
```

`show` prints the effective settings. Use the same keys separated by dots
with `set`. For example, `grip.mix.grip.profile=grip_dsp/hpss-sharp` changes
the grip audio preset. Use lowercase `true` or `false` for switches.
Multiple changes in one command are validated and saved together.

Playback starts with the published game configuration or the shared default.
Your global changes apply next, then the selected game's changes. Each scope
stores only values that differ from what it inherits when saved. A catalog
game uses its numeric ID even when selected by title. For a custom game,
supply its executable name to match its audio streams and enable per-game
Auto in the desktop app. Select it manually with `--profile "My Game"`.
An explicit JSON path skips these user settings.

```sh
tools/xhaptics-profiles reset "My Game" grip.mix.grip.gain
tools/xhaptics-profiles reset "My Game"
tools/xhaptics-profiles restore "My Game" evening
tools/xhaptics-profiles reset default voiceVad.enabled
```

Resetting one key resumes inheritance for that key. Resetting a whole game
keeps its registration. A saved profile captures the effective settings,
including inherited values. Saving the same name replaces that snapshot.
Restore can apply it to a different game or to `default`. The destination
keeps its identity and stores the differences from its current baseline.

User files live under `$XDG_CONFIG_HOME/flydigi/xhaptics` (normally
`~/.config/flydigi/xhaptics`). The global file is `global.json`, with
separate `games/`, `custom/` and `saved/` directories. Refreshing downloaded
presets leaves this directory alone. Direct renderer calls can pass
`-settings FILE` repeatedly in order, global first and game last.

### Reload settings during playback

Add `--watch` to `fusion-play` or `fusion-preview` to tune a local profile
while the game runs. For a named profile, the renderer also watches its
global and game settings files, including the first time you create them.
Run `set`, `reset` or `restore` in another terminal. Saving a snapshot
alone leaves playback unchanged.

For direct JSON editing, start with a copy outside the download directory.

```sh
cp -n "$config/game_profiles/default.json" ./custom.json
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental fusion-play \
  --profile ./custom.json --stream "$serial" --watch
```

Edit and save `custom.json` while playback runs. The renderer checks the
file and all presets in use every 250 ms. It prepares the new settings in
the background. A missing required preset or invalid edit leaves the previous settings
active and prints a warning. Fix the file and save again to retry.

The renderer switches at the next 32 ms boundary, where three audio blocks
end on a complete motor packet. The new mix starts with fresh filter and
routing state, so you may feel a brief change as the filters settle.
Capture, controller input and rumble reporting continue. The voice detector
is reused if already loaded. Restart to change the stream, selected motor
pairs or command-line overrides.

When running the renderer directly, use `-watch` with `-game-profile` and
`-stream`. Without the watch flag, edits take effect on the next launch.

## Voice filtering

For an RPM or DEB, run `xhaptics-render -check-voice`. With an AppImage, run
`~/Applications/OpenFlydigi.AppImage xhaptics-render -check-voice`. In the
desktop app, **xHaptics → Audio** shows the speech filtering status. Leap and
the AppImage include ONNX Runtime. For other native packages, see the
[distribution-specific runtime names](../guides/setup.md#optional-packages).

For a source checkout, run `make -C xhaptics voice` to write
`bin/xhaptics-render` with Silero VAD. Both builds use the same output
path. The voice build requires a C compiler for cgo, curl and sha256sum.
It fetches the [pinned public model](../research/xhaptics.md#voice-activity-detection),
verifies it and embeds it. A verified copy under `xhaptics/models/`
can be reused offline. Include the [third-party notices](../../NOTICE)
when redistributing the binary.

For this source build, install the Linux CPU shared library from [ONNX Runtime](https://github.com/microsoft/onnxruntime/releases)
1.22 or newer. The renderer loads `libonnxruntime.so.1` when a game profile or
`-voice` requests filtering. If it is outside the loader search path, set `ONNXRUNTIME_LIB`
to the absolute path of the library. Alternatively, place or link the library
as `bin/libonnxruntime.so.1` beside the renderer. The explicit variable takes
precedence, followed by the adjacent library and the system loader. The host
helper installer copies the adjacent library with the renderer.
Run `bin/xhaptics-render -check-voice` to test initialization and
`make -C xhaptics test-voice`
to check the model, runtime and Go code together.

After [fetching the presets](#fetch-renderer-presets), use the same
`dsp` variable for a recording or live session. For example, run

```sh
ffmpeg -v error -i game.wav -ac 2 -ar 48000 -f s16le - |
  bin/xhaptics-render -profile "$dsp/grip_dsp/hpss-balanced.json" \
    -voice "$dsp/voice_vad/strict.json" > grips-voice.f32le
```

Use `balanced.json` or `relaxed.json` for lighter filtering. With explicit module flags, omit
`-voice` to disable detection. For live Fusion, add the same flag after
the renderer path. To filter only one motor pair, copy the JSON outside
the download directory and set the other pair's `enabled` field to
`false`. Voice filtering reduces the audio contribution, including
effects mixed with dialogue. The rumble-driven Fusion signal bypasses it.

The [filter](../../xhaptics/voice.go) submits raw mono audio every 32 ms
and applies the previous window's score at the next boundary. Offline
rendering waits for that result. Live rendering skips a window if the
worker is late and restores full gain while restarting detection. Stream
gaps clear the context, recurrent state and both gates. The live summary
reports submitted windows, missed deadlines and attenuated hops per path.

## Render a recording

[Fetch the presets](#fetch-renderer-presets) first. The recording examples also need FFmpeg.

From the repository root, render a recording with the extracted balanced grip
preset. FFmpeg decodes the recording into interleaved stereo signed 16-bit
little-endian PCM. The renderer writes headerless stereo float32
little-endian samples, left grip first, at 1,000 frames per second.

```sh
preset="$dsp/grip_dsp/hpss-balanced.json"
ffmpeg -v error -i game.wav -ac 2 -ar 48000 -f s16le - |
  bin/xhaptics-render -profile "$preset" > grips.f32le
```

The renderer preserves the 512-frame reconstruction delay and flushes the
final hop, trimming ticks that belong only to padding. A one-second input
produces 1,010 stereo motor frames, including 10 silent startup frames.
The HPSS mixer gain stays at unity through the default limiter. By default
the input passes through unchanged. To use the template's Responsive preset,
add `-auto-gain "$gain"` to either recording or live commands. Choose
`default.json` or `stable.json` in the same directory for slower recovery.

```sh
gain="$dsp/auto_gain/responsive.json"
```

[Renderer](../../xhaptics/cmd/xhaptics-render/main.go)

To preview a held right trigger, supply the game's runtime settings and a
pressure from 0 to 255. Use `-lt` for left trigger pressure. The preview
simulates a continuously active controller with both pairs enabled. It
writes only the two grip channels. At `-rt 26` the default profile retains
80% of the grip level.

```sh
policy="$config/game_profiles/default.json"
ffmpeg -v error -i game.wav -ac 2 -ar 48000 -f s16le - |
  bin/xhaptics-render -profile "$preset" \
    -routing-profile "$policy" -rt 26 > grips-held.f32le
```

## Preview a live game

Use the built renderer and `preset` from [Render a recording](#render-a-recording)
on the host with the game's PipeWire session. Live mode needs `pw-dump` and
`pw-record`. Start the game and list playback streams.

```sh
bin/xhaptics-render -list
```

The columns give the object serial, application, node and media name.
Choose the game's serial from the first column. Refresh the list after a
game restart. PipeWire node IDs from `wpctl status` can differ from serials.

```sh
serial=1234  # replace with the game's serial
bin/xhaptics-render -profile "$preset" \
  -auto-gain "$gain" -stream "$serial" -duration 15s > /dev/null
```

Omit `-duration` to run until Ctrl+C. Redirect stdout to a file to keep the
1 kHz stereo f32le grip samples. The preview makes no controller writes.
Each complete 512-frame input hop produces 10 or 11 motor frames. The first
block is silent. It discards the partial tail and skips the offline flush.
The same pressure preview options work in both modes. For a live
`-routing-profile`, use `-pressure-stdin` in place of fixed pressures to
read successive unsigned byte pairs (LT, RT). Each hop uses the latest
complete pair. Without a trigger preset this controls grip ducking only.

The [capture worker](../../xhaptics/cmd/xhaptics-render/live.go) checks for a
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

## Render trigger Fusion offline

Create a [FusionTrigger](../../xhaptics/trigger.go) with the trigger HPSS
and mapper preset and the game profile’s linear gains, weights and handover
time. For each 512-frame hop, call `Fusion.ProcessMotor` once. Pass its
stereo block and activity flag to `FusionTrigger.ProcessMotor` with the
same sequence and PCM. Use the stereo block before grip mixing or limiting.
Apply any input gain to the PCM before both calls.

The returned 1 kHz samples have already passed through the trigger limiter.
Feed them to `MotorRouter.Route` alongside limited grip samples for pressure
routing. Reset both processors and the router when changing sources.
The [reference check](../research/xhaptics.md#reproduce-the-comparisons)
runs this synthesis offline with `--trigger`. For live output see [trigger playback](#play-live-triggers).

## Preview live Fusion

The Python launcher claims the selected pad,
checks its UUID and waveform capabilities, opens a second read-only hidraw
descriptor and verifies the reporting status replies. It passes that
descriptor to the worker with `-rumble-fd`. On exit it checks the UUID
again before disabling reporting. This temporarily enables reporting
only. The tested pad still plays ordinary game rumble.
The synthesized waveform goes to stdout.

From the checkout root, with `config` and `dsp` set as in [Fetch renderer presets](#fetch-renderer-presets),
run this ten-second preview. Trigger rumble from a game or test tool
during the preview. The reader gets the requests directly from the pad.

```sh
tools/flydigi-apex6 --experimental fusion-preview bin/xhaptics-render \
  -stream silence -duration 10s -profile "$dsp/grip_dsp/hpss-balanced.json" \
  -fusion "$dsp/fusion_dsp/texture-high.json" -auto-gain "$dsp/auto_gain/responsive.json" \
  -routing-profile "$config/game_profiles/default.json" > grips-fusion.f32le
```

Select a particular pad with `--device` before `fusion-preview` if necessary.
Replace `silence` with a PipeWire playback serial for game audio. Silence
requires a positive duration. This explicit command uses the pinned default mix
of 0.3 HPSS gain, 0.8 Fusion gain and 70 ms grip handover. The optional
routing profile supplies runtime pressure and activity settings only.
Use [a game profile](#load-a-game-profile) to load both mixes together.

The [reader](../../xhaptics/cmd/xhaptics-render/rumble.go) timestamps recognized
reports on receipt. Each complete audio hop retains the latest report
available when queued. The worker checks its age again before synthesis.
A bad checksum replaces the previous levels, and reports older than 250 ms
release the rumble window. Status replies leave the snapshot unchanged.
A reader failure cancels capture. The limiter and optional router process
the mixed block, including the Fusion activity flag.

In a hardware-free replay of the two [HID captures](../research/xhaptics.md#apex-6-pro-rumble-reporting),
both sets of five reported pulses yielded five separate stereo bursts over
silence with no dropped hops or resets. This verifies the reader and renderer
with recorded input. The separate
[Fusion pulse test](../research/xhaptics.md#apex-6-pro-fusion-playback)
used live requests on an Apex 6 Pro.

## Play live Fusion

Use the renderer and preset paths from [Preview live Fusion](#preview-live-fusion).
Stop any active relay before starting playback. All `fusion-play` modes need
read access to the selected pad’s gamepad input node. The player enables
the waveform actuators the controller reports. Both models support trigger playback. Only pads with
linear grips receive grip waveforms. The [native motor selection checks](../research/xhaptics.md#motor-selection-on-the-base-apex-6)
cover the rotary-grip case offline. Actual base-model rumble is unverified.

Put output options before the renderer path. Use `--no-grips` for triggers
alone or `--no-triggers` to reproduce the grip-only Pro tests. Disabling a
linear motor pair selects mode 0 during the session. With `--no-grips`,
the [Pro tester felt feedback close to ordinary grip rumble](../research/xhaptics.md#apex-6-pro-trigger-only-fusion-strength)
while holding RT. The following grip-only command requires
linear grips and suppresses ordinary game rumble on the tested Pro.

```sh
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental fusion-play --no-triggers \
  bin/xhaptics-render -stream silence -duration 10s \
  -profile "$dsp/grip_dsp/hpss-balanced.json" \
  -fusion "$dsp/fusion_dsp/texture-high.json" -auto-gain "$dsp/auto_gain/responsive.json" \
  -routing-profile "$config/game_profiles/default.json"
```

Use a playback serial instead of `silence` to include game audio.
Grip-only and combined playback use the same eight-tick packets. The
[Python session](../../flydigi/xhaptics.py) starts streaming on the first
complete packet. The 10/11/11-tick hop cycle spans four packets. The
sender uses a monotonic clock and queue depth.

**Grip auto sleep.** If the pad starts at rest, press a button to wake
audio-driven grips. Holding a control keeps them awake. After release,
the default profile waits 15 minutes and Enhance waits 60 seconds before
fading the grips over about 0.8 seconds. Active grip Fusion overrides
the fade. Trigger playback follows travel independently. These rules also
apply with `--no-triggers`, which disables trigger output and grip ducking.
Standalone audio previews continue to assume activity.

- Native producer `f4610` discards the oldest samples above 200 queued pairs.
- At `fb068` the sender waits for 24 pairs before the first packet. Once
  primed, it needs only eight. It retains a short tail, counts an underrun
  once per starvation episode and retries after about 1 ms (`fbf30`).
- Above 80 pairs it drops whole groups of eight to leave 32–39 pairs before
  sending. At `fbdf4` a successful send advances the deadline by 8 ms.
  If the next deadline has passed, the clock restarts from completion.

The [reference check](../research/xhaptics.md#reproduce-the-comparisons)
with `--fusion` compares 54 queue states against
the pinned producer and sender branches up to the packet read. It checks
the queue sizes, flags and counters. It does not emulate Windows thread
scheduling or USB latency. These queue rules apply only to `fusion-play`.

Replaying the two recorded rumble sequences through the Go worker and a
mock Apex 6 produced five distinct bursts each, with neutral trigger bytes.
One run used paced silence and the other a simulated PipeWire recorder.
A recorder that drifted behind the audio clock caused five underruns in
four seconds. Both runs at the intended rate completed without underruns,
drops or resyncs. On a physical Apex 6 Pro, three live rumble requests
produced three distinct bursts on both grips with silent audio. Ordinary
rumble resumed after both normal exit and Ctrl+C. [Measurements and limits](../research/xhaptics.md#apex-6-pro-fusion-playback)

On a clean renderer exit Python finishes complete packets from a primed
queue. It discards incomplete tails. Worker errors interrupt playback.
The session stops streaming, replays current motor settings and disables
reporting with UUID checks. Ctrl-C also runs cleanup. A disconnected pad
cannot receive cleanup. See [grip lifecycle limitations](../reference/apex6-cli.md#grip-audio).

### Play live triggers

By default the worker resolves the trigger preset from `trigger.mix.trigger.profile` in
the routing profile. If omitted, the routing profile defaults to
`game_profiles/default.json` in the extracted Fusion preset tree.
Use `--triggers PRESET` before the renderer path to override the preset.
On a rotary-grip controller or with `--no-grips`, the worker skips grip
synthesis and ignores `-profile`. You can omit it in these cases.

Use the game’s PipeWire serial from `-list`. For rumble alone, replace
`"$serial"` with `silence` and supply a duration and a rumble source.

```sh
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental fusion-play \
  bin/xhaptics-render -stream "$serial" -duration 15s \
  -profile "$dsp/grip_dsp/hpss-balanced.json" \
  -fusion "$dsp/fusion_dsp/texture-high.json" -auto-gain "$dsp/auto_gain/responsive.json" \
  -routing-profile "$config/game_profiles/default.json"
```

Python matches the input node to the opened controller’s USB parent.
Leave out `-lt`, `-rt`, `-pressure-stdin` and `-controls-stdin`. The launcher
uses LT/RT byte pairs for trigger-only playback. With linear grips it
adds a third byte for idle (0), held (1) or released (2). The worker
times the hold from release on its monotonic clock. See the
[activity thresholds](../research/xhaptics.md#trigger-pressure-and-grip-activity).
In this explicit command the renderer reads trigger mix gains, weights
and handover from the routing profile. Both trigger sources must be enabled for trigger playback.
Both mixes share the selected Fusion preset and input gain. Grip gains
still use the pinned defaults.

With `-trigger-profile` or `-controls-stdin` the [worker](../../xhaptics/cmd/xhaptics-render/trigger.go)
writes 101-byte records. Each starts with ASCII `XH01` and a mask byte
(bits 0–3 select LT, RT, left grip and right grip), followed by eight
little-endian float32 triples in trigger, left grip, right grip order.
The session derives the trigger selector from the mask. Disabled columns
send neutral bytes. When all channels are off, Python consumes the record
without a HID write and increments the idle counter. After at least 50 ms
without a write, the next active packet first reapplies the configured
motor modes. An audio discontinuity discards the partial record and
restarts the router. A clean exit drops any final group shorter than eight ticks.

A mock run using paced silence and simulated rumble and travel sent 58
packets with no drops, underruns or resyncs. The selector followed release,
LT, RT, both and release. On Pro firmware 9.0.8.6 the [waveform handler](../research/apex6.md#waveform-routing)
routes the trigger column to both sides even with a single-side selector.
The standalone audio player uses this shared path. The [DualSense relay](apex6.md#trigger-feedback)
also offers independent presets for game-supplied effects. The Pro passed both synthetic audio tests of
[trigger pressure and grip attenuation](../research/xhaptics.md#apex-6-pro-trigger-pressure-and-grip-attenuation).
[FH6 with live audio and rumble](../research/xhaptics.md#fh6-combined-trigger-and-grip-playback) also passed on the Pro.

## Experimental grip delivery

A temporary Python harness fed the renderer’s 1 kHz pairs directly to
[`GripSession.feed_motor`](../../flydigi/waveform.py) on an Apex 6 Pro over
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

## Linux reimplementation design

The [feature checklist](#xhaptics-feature-checklist) tracks the renderer,
live playback and desktop integration.

Use **Go for the game-audio DSP worker and Python for profiles, supervision
and the existing HID session**. Go's real and complex number types keep the
signal path readable, and the measured stereo grip path fits the hop budget.
Run one long-lived Go process per active audio session. Pass a configuration
on session start or change. Every `fusion-play` configuration uses the same
101-byte [eight-tick records](#play-live-triggers). The channel mask identifies
the active outputs. `fusion-preview` writes raw stereo grip samples to stdout.
The Python owner paces reports independently. This gives the desktop and
daemon their existing Python entry points with a single optional Go binary.
Monitor capture latency and missed voice windows during sustained playback.

### Renderer listing and control records

Set `OPENFLYDIGI_XHAPTICS_EVENTS=1` in the renderer's environment to
request version 1. With `-list`, stdout contains one JSON object. The
`streams` array is empty when there are no playback nodes.

```json
{
  "version": 1,
  "streams": [{
    "object.serial": 42,
    "media.class": "Stream/Output/Audio",
    "application.name": "Game",
    "node.name": "play",
    "media.name": "audio"
  }]
}
```

During playback, read stderr in complete lines. Each control record starts
with `XH_EVENT ` followed by a JSON object with `version` and `event`.
Ignore empty lines and keep ordinary messages for the human log.

| Event | Additional fields | Meaning |
|---|---|---|
| `startup` | None | The renderer has started. Capture and output are still pending. |
| `capture_ready` | `serial` | The selected PipeWire stream delivered its first complete 512-frame hop. A silent hop counts. |
| `waiting` | None | The Horizon listener has bound its port and finished setup. |
| `levels` | `input`, `gripPeak`, `triggerPeak`, `voice` | Peak amplitudes over a reporting window and whether speech filtering is enabled. |
| `failure` | `code`, `message` | `capture_ended` means an established capture closed unexpectedly. Other errors use `renderer`. |
| `exit` | `status` | Intended process exit code. Check the actual process status too. |

The [Python reader](../../flydigi/runtime/playback.py) decides whether an
established Auto capture ended because the game exited. A missing executable
or a truncated first hop cannot establish capture. The [meter writer](../../xhaptics/cmd/xhaptics-render/meters.go)
formats records off the audio loop. It can drop a level report when its
queue is full. The binary channels keep their separate timing contracts.
Fusion uses 101-byte records with one mask per eight 1 ms ticks. Horizon
sends 25-byte records and waits for one acknowledgement per record in
`-motor-ack` mode, including a mode change followed by a waveform.

Without the new environment variable, `-list` still writes tab-separated
rows and `OPENFLYDIGI_XHAPTICS_STATS=1` still requests `XH_STATS` lines.
[The decoder](../../flydigi/codecs/renderer.py) accepts those formats
from an older renderer as well.

## Desktop handoff

The [xHaptics page](../../gui/qml/pages/XHapticsPage.qml) appears for Apex 6
controllers reporting haptic triggers or linear grips. The two capabilities
are independent. Native Vibration and Triggers still edit controller settings.
The Apex 5 Games page keeps its own IDs, preferences and routes.

### Manual playback

1. With an RPM, DEB or AppImage, open **xHaptics → Downloads**. If running
   from a checkout, [build the renderer](#build-the-renderer) first. In Downloads,
   choose **Download shared presets** (61 MB) and **Update game list**.
   For a selected audio game, **Check for game tuning** verifies its package
   and installs any differences from the shared mix. User edits stay separate.
2. Select a game, or choose **Add game** for a custom title. Supply its
   executable name for stream matching and Auto. Without one, the page tries
   the custom name for manual stream matching.
3. Choose how to play.

   - **Horizon UDP (4, 5 or 6).** Choose **Downloads → Download racing presets**,
     enable [Data Out](#check-forza-horizon-data-out), and select **Balanced (UDP)**
     or **Enhanced (UDP)**. Press **Start** and drive. The listener uses port
     5300 and selects the haptic triggers on both models and the linear grips
     on the Pro. Press **Stop** before switching presets.
   - **Audio and rumble.** Start audio in the game. With a game selected, the
     page checks for matching streams every two seconds while stopped, including
     Proton streams. **Global defaults** lists all streams. Choose the stream
     and outputs, then press **Start**. Tune **Audio**, **Grips**, **Triggers**
     and **Routing** during playback. [Watch mode](#reload-settings-during-playback)
     applies valid edits at packet boundaries. **Refresh** reloads local settings.
     Each setting shows its inherited value and has a reset control.
     **Saved mixes** stores named snapshots of the effective settings.
     Restoring or resetting a mix preserves the game's Auto preference.
     [Profile storage](#save-and-restore-settings)

Manual playback continues when you visit another page. Stop it before changing
the game, stream or outputs, or configuring the controller. Changing devices or
quitting stops playback. The launcher and DualSense share an exclusive
per-controller session lock. [Desktop model](../../gui/models/xhaptics.py)

### Diagnostics

**Diagnostics** shows the controller's latest manual or Auto session when it
matches the selected game and playback preset. **Global defaults** shows the
latest session for the controller across games. Starting manual playback
clears the previous summary while the new session opens.
The tab refreshes once a second. Audio shows the peak across both input channels.
Each enabled motor pair shows its largest routed sample before transport. These
levels describe the signal sent to the output queue, not physical measurements.
The speech filter indicator follows the running renderer. Packet counts include
successful writes, with idle intervals, discarded 1 ms ticks, underrun events and
resyncs counted separately.

UDP diagnostics show the preset, waiting or driving state, delivered waveform
reports and dropped reports. Menu packets let active waveforms decay. After a
telemetry timeout, the listener waits for the next drive and retains controller ownership.

**Copy log** copies up to 100 recent events from the current or last session.
**Open log folder** opens `$XDG_STATE_HOME/openflydigi/xhaptics/` (default
`~/.local/state/openflydigi/xhaptics/`). Each controller UUID has a latest JSON
snapshot and a 1 MiB text log with three rotated backups. Logs include the game,
stream, controller, profile reloads, errors and final counters. No audio is saved.
Recording starts when the launcher claims the controller. Direct CLI playback
can opt in with `fusion-play --diagnostics Manual`.

### Automatic playback

**Auto on this controller** starts off for every game and pad. It stores the
catalog ID or custom name under the full pad UUID in
`$XDG_CONFIG_HOME/flydigi/xhaptics/auto.json`. Enable game detection in
**Setup** to run [the Apex 6 engine](game-detection.md#automatic-daemon).
A native package supplies the helper and renderer together. With an AppImage,
choose **Setup → Host helper → Install** on first use and **Reinstall** after
replacing the image. From a checkout, build the renderer before installing the
helper and reinstall the helper after rebuilding. [Host helper setup](../guides/setup.md#host-helper)
Installed-game discovery is deferred.

The Horizon playback choice is stored per controller UUID and game in
`racing.json` beside `auto.json`. New selections default to Balanced.
Previously enabled Horizon Auto entries keep their audio route until you
select a racing preset. UDP Auto listens when the game executable appears,
including while the game is silent, and releases the port when the game exits.

### Verification

The following checks use synthetic input, a simulated controller and a
[shared set of motor records](../../xhaptics/cmd/xhaptics-render/testdata/playback.json).
The Python test uses a simulated clock at the packet deadlines and injects
a 104 ms pause. The optional Go measurement paces 300 hops at 48 kHz. It
counts packets delivered at least 8 ms after the producing
hop was due, including host scheduling delay. Repeat on the same host to
compare changes.

```sh
python3 tests/test_playback_workload.py
(
  cd xhaptics
  XHAPTICS_TEST_PACED=1 OPENFLYDIGI_XHAPTICS_EVENTS=1 OPENFLYDIGI_XHAPTICS_STATS=1 \
    go test -count=1 -v -run 'TestPlaybackGolden|TestPacedPlayback' ./cmd/xhaptics-render
)
```

Run `python3 tests/test_apex6_xhaptics_gui.py` for the offscreen editor and
launcher lifecycle, `python3 tests/test_auto_apex6.py` for simulated detection
and ownership, and the [Qt suites](../../gui/README.md#tests) on the desktop.
A private PipeWire graph with two synthetic players selected the audible
stream and stopped a dummy launcher when that stream closed. Manual startup
with Onimusha on the Apex 6 Pro produced feedback in both grips and triggers.
[Physical Auto testing](../research/xhaptics.md#onimusha-auto-playback-on-the-apex-6-pro)
confirmed feedback, reconnect and exclusive ownership on the Pro. With the
[shutdown grace period](game-detection.md#automatic-daemon), normal Onimusha
exit released the pad and left **Stopped** in Diagnostics.
See the [profile replay results](../research/xhaptics.md#profile-and-live-reload-checks)
for earlier renderer evidence.

On Fedora, a loopback test sent synthetic Horizon telemetry to the native
renderer with a mock Pro. The Manual Balanced and Auto Enhanced launchers
each delivered 450 reports with zero drops. Both paused and resumed across
menu packets and telemetry loss, then released ownership on stop.
The [physical FH6 desktop test](../research/xhaptics.md#fh6-desktop-manual-and-auto-on-the-apex-6-pro)
confirmed Balanced feedback in Manual and Auto, pause and resume in the
same Auto session, and release of the controller and UDP port on game exit.

### Physical Auto test

Use an Apex 6 Pro and Onimusha for comparison with the manual test. Run on
the host. Record the initial game detection and per-game Auto settings so
they can be restored afterwards.

1. Stop manual playback. Check the [host helper for the installation under test](../guides/setup.md#host-helper).
   For a native package, run `xhaptics-render -check-voice` to check speech filtering.
   For an AppImage or a voice-enabled checkout, check the helper's installed copy
   with `~/.local/lib/openflydigi/current/bin/xhaptics-render -check-voice`.
2. Enable **Auto on this controller** for Onimusha and **Setup → Game detection**.
   Leave the login preference unchanged. Play unrelated audio before starting
   the game and check that the controller remains available.
3. Launch the game without pressing **Start**. Once game audio plays, check
   **Diagnostics** for Auto, the correct controller and stream, advancing
   counters and grip and trigger activity. Confirm feedback on the pad.
4. Disconnect and reconnect the same pad while the game is audible. Check
   that playback resumes on that UUID. Exit the game and verify that playback
   stops, the final log shows **Stopped** and controller settings are available.
5. Check manual playback and DualSense separately. Start each before the game
   becomes audible and verify that Auto leaves the occupied controller alone.
   Restore the original preferences. For detection failures before a session
   starts, inspect `journalctl --user -u flydigid.service -b`.

## xHaptics feature checklist

This tracks the Linux implementation against [Flydigi 5.0.2.12](../research/xhaptics.md).
A check covers only the work named on that line. The combined FH6 tests compared
ordinary rumble alone with live game audio and rumble together. Forza Data Out uses a separate telemetry engine.

### Grip playback

- [x] Implement stereo HPSS grip synthesis, automatic gain and the default grip limiter.
- [x] Capture a [manually selected PipeWire stream](#preview-a-live-game) and live controller rumble.
- [x] Mix grip Fusion with audio and implement source handover using the default gains and timing.
- [x] Verify [normal exit and Ctrl+C recovery](../research/xhaptics.md#apex-6-pro-fusion-playback) on the Pro.
- [x] Verify [live grip Fusion in FH6](../research/xhaptics.md#forza-horizon-6-grip-playback) on the Pro in two 60-second runs.
- [x] Compare [grip handover timing and onset delay](../research/xhaptics.md#synthetic-grip-handover-timing) through both engines with the same synthetic audio and rumble sequence.
- [x] Measure the delay from synthetic rumble reports to corresponding [waveform writes on the Pro](../research/xhaptics.md#apex-6-pro-waveform-writes).

### Trigger Fusion and voice filtering

- [x] Synthesize the trigger waveform from game audio and mix in Fusion using the profile’s left and right rumble weights.
- [x] Match trigger shaping, limiting and handover against native reference fixtures.
- [x] Carry the trigger waveform, selector and channel enables alongside both grips in the live player.
- [x] Verify LT pressure response with both grips playing and vibration stopping on normal exit on the Pro.
- [x] Verify RT pressure response with LT released and both grips playing on the Pro.
- [x] Verify that [Ctrl+C stops combined trigger and grip playback](../research/xhaptics.md#apex-6-pro-combined-playback-interruption) on the Pro and leaves readable settings unchanged.
- [x] Verify [FH6 rumble-only Fusion](../research/xhaptics.md#fh6-rumble-only-fusion) with triggers and grips enabled on the Pro.
- [x] Verify [combined trigger and grip playback with live FH6 audio and rumble](../research/xhaptics.md#fh6-combined-trigger-and-grip-playback) on the Pro.
- [x] Implement [voice activity detection](#voice-filtering) and independent grip and trigger attenuation.
- [x] Check [synthesized speech and effects](../research/xhaptics.md#linux-voice-filter-checks) offline and replay speech through the live renderer.
- [x] Compare [synthetic speech, clicks and rumble](../research/xhaptics.md#synthetic-speech-effects-and-rumble) with filtering off and Strict on the Pro. Speech felt softer and rumble pulses stayed clear.
- Game dialogue alone and over effects is **probably fine** based on the synthetic Pro test above. A game dialogue scene has yet to be compared with filtering off and on.

### Live routing and hardware

- [x] Verify pressure curves, grip attenuation and inactivity logic against [reference inputs](../research/xhaptics.md#trigger-pressure-and-grip-activity).
- [x] Feed trigger travel from the selected pad into live trigger playback.
- [x] Track controller activity in combined and grip-only playback. Verify sleep and wake with simulated input.
- [x] Verify [grip sleep and wake on the Pro](../research/xhaptics.md#apex-6-pro-grip-sleep-and-wake) with a three-second hold.
- [x] Verify grip attenuation and recovery during separate LT and RT pulls on the Pro.
- [x] Select supported outputs by default and allow independent trigger and grip overrides.
- [x] Compare palm feedback during trigger-only Fusion with ordinary rumble before and after streaming on the Pro.
- [x] Verify that [RT binding stops during grip-only Fusion and resumes after normal exit](../research/xhaptics.md#rt-binding-during-grip-only-fusion) on the Pro.
- [x] Verify [grip recovery after an induced underrun](../research/xhaptics.md#apex-6-pro-grip-recovery-after-an-underrun) on the Pro with RT held.
- [x] Measure [long-session pacing and late packets on the Pro](../research/xhaptics.md#apex-6-pro-sustained-fusion-pacing) over 15 minutes with synthetic inputs.
- [x] Verify [Mode 0 restoration and replay replies](../research/apex6.md#native-engine-restoration-investigation) for the tested Pro 9.0.8.6 profile.
- [x] Compare base Apex 6 trigger-only setup, stop and replay selection with the native engine. Preserve DualSense rotary output.
- [ ] Confirm base Apex 6 trigger playback and rotary rumble if hardware becomes available.

### Game profiles and settings

- [x] [Check versioned game packages](#check-for-game-specific-tuning) and resolve single-config module references.
- [x] Verify that the 5.0.2.12 engine uses the [single-config audio packages](game-detection.md#apex-6-xhaptics-catalog). Resolve all 39 published game configs in Manual and Auto.
- [x] Replay all 15 HPSS grip/trigger pairs against Windows with identical inputs, including the +3 dB grip audio gain and the per-hop trigger gain. Check independent per-game overrides in Manual and Auto. [Offline results](../research/xhaptics.md#single-config-game-playback)
- [x] Load [independent grip and trigger presets, mix gains and handover times](#load-a-game-profile) at startup.
- [x] [Apply configuration changes between audio blocks](#reload-settings-during-playback) and keep the last valid mix after an invalid edit.
- [x] Support [global defaults, per-game overrides, custom games and saved profiles](#save-and-restore-settings). Test persistence, reset and recovery.

### Capture, automation and desktop

- [x] Build the [Apex 6 xHaptics page](#desktop-handoff) with manual playback, live tuning, profile management and per-game Auto preferences.
- [x] Match the running game to its audio streams. Handle multiple streams, silent streams and stream recreation.
- [ ] Use a native [PipeWire stream](https://docs.pipewire.org/page_streams.html) for graph timestamps and discontinuity flags. Keep the bounded queue and 512-frame hops. Keep locks, inference, HID access and logging off the real-time callback.
- [x] Register Apex 6 with the [daemon](../../flydigi/runtime/engines.py) to detect games, load profiles and start or stop playback.
- [x] Coordinate device ownership with the DualSense relay and recover sessions after disconnects.
- [x] Start manual desktop playback on an Apex 6 Pro and confirm grip and trigger feedback in Onimusha.
- [x] Retest the corrected Balanced grip and Punch trigger mix in Onimusha on the Pro. Verify packet delivery and settings restoration. [Three-minute Manual retest](../research/xhaptics.md#onimusha-audio-preset-retest-on-the-apex-6-pro)
- [x] Verify [automatic playback, ownership and reconnect](../research/xhaptics.md#onimusha-auto-playback-on-the-apex-6-pro) on the Apex 6 Pro.
- [x] Check for game exit after an established Auto stream disappears.
- [x] Recheck **Stopped** on normal Onimusha exit with the updated helper.
- [ ] Discover installed catalog games for the desktop game picker.
- [ ] Add live waveform monitoring to the desktop app.
