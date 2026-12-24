# Apex 6 desktop and DualSense implementation

OpenFlydigi uses GPA6 for the Apex 6 (SKU 149), Apex 6 Pro (150) and the
Pro editions Phantom Blade Zero (152) and Zenless Zone Zero (153).
The CLI and desktop app edit settings, button and Shift mappings, response
curves, zones, macros, gyro, motor feedback, trigger scenes and lighting.
The desktop also supports profile packages, an offline library and wired
screen uploads.

| Task | Reference |
|---|---|
| Choose a pad and edit settings | [Desktop routing](#desktop-routing) and [editor coverage](../../gui/README.md#apex-6-routing) |
| Back up or restore a profile | [Profile packages and library](#restorable-profile-packages-and-library) |
| Inspect active RAM without changing slots | [Diagnostic snapshots](#implemented-read-only-configuration-snapshots) |
| Decode packets or check firmware compatibility | [Configuration formats](../protocol/gpa6.md#configuration-format-reference) and [XMUL 1.10](../protocol/gpa6.md#xmul-110-on-pro-firmware-9086) |
| Configure motors or stream waveforms | [Vibration and scenes](#gpa6-vibration-and-trigger-scenes) and [motor packets](../protocol/waveforms.md) |
| Upload screen images or restore stock animations | [Upload checks and recovery](../protocol/screen.md#upload-checks-and-recovery) and [stock files](../protocol/screen.md#stock-lcd-animations) |
| Stream effects from a game | [USB DualSense integration](#implemented-usb-dualsense-integration) and [game results](game-detection.md#dualsense-mode) |
| Check the evidence | [Reference versions](../research/apex6.md#evidence-and-versions) and [Pro hardware tests](../research/apex6.md#apex-6-pro-hardware-findings-2026-11-07) |

**Hardware coverage.** Pro firmware 9.0.6.8 was tested over receiver and
direct USB. USB/IP game tests covered stereo grip audio, HID rumble, trigger
waveforms and gyro. Firmware 9.0.8.6 tests covered [XMUL 1.10](../protocol/gpa6.md#xmul-110-on-pro-firmware-9086),
[trigger isolation and analog recovery](../research/apex6.md#trigger-routing-on-pro-firmware-9086).
All Apex 6 editions use the same mapping and playback rules on matching
firmware. The controller reports its grip type separately.
Both Apex 6 models support the same relay trigger choices. Physical playback
on the base model remains unverified.

## Desktop routing

The [GPA6 job adapter](../../gui/jobs/gpa6_profile.py) connects the
[profile driver](../../flydigi/drivers/apex_profiles.py) to the desktop worker.
[Apex telemetry](../../gui/apex6.py) supplies background status on the selected
handle. Reconnect reads the running slot. A mismatch blocks saves and keeps
the original draft available for review. The desktop selection and the
Apex 5 game daemon preference are independent.

See [desktop controls](../guides/apex6.md#desktop-profiles-and-settings),
[shared GPA6 editors](gpa6-desktop.md) and [switching and recovery](desktop.md#switching-and-recovery).
The [desktop tests](../../tests/test_apex6_gui.py) cover stale replies and
failed writes. [Two-pad hardware checks](../research/apex6.md#two-pad-desktop-acceptance)
cover an Apex 5 and an Apex 6 Pro.

## Restorable profile packages and library

The [package codec](../../flydigi/storage/gpa6_packages.py) stores a name,
source metadata, a scope, hexadecimal RAM blocks and a SHA-256 digest of
the document body. The source includes the controller UUID, SKU, slot,
firmware, formats, feature bits, capture time and mock status. Keep files
private. The digest checks integrity. It cannot authenticate the source.

| Apex file | Schema and scope | Restore behavior |
|---|---|---|
| Portable profile | `openflydigi.gpa6.profile.v2`, `apex-profile` | Restores lighting (4), mapping (5) and motors (6) on a compatible active slot. Keeps global settings. |
| Full backup | `openflydigi.gpa6.backup.v2`, `apex-backup` | Also contains global settings (1). Restoring those settings requires the original controller, firmware, formats, capabilities and active slot. |

The reader accepts `openflydigi.apex6.profile.v1` with its per-block lengths
and digests. A re-export keeps v1 when the source lacks the mock flag. The
Vader reader uses [separate scopes](../research/vader5.md#guarded-configuration).
Screen assets, diagnostic snapshots, browser exports and legacy binary files
are outside these formats.

The [Apex library](../../flydigi/storage/apex6.py) stores named entries under
`$XDG_DATA_HOME/openflydigi/apex6/profiles` or
`~/.local/share/openflydigi/apex6/profiles`. Library commands operate on
portable profiles even when a recovery entry contains all four blocks.
Use [`restore PATH --full`](../reference/apex6-cli.md#back-up-and-restore)
with the original file to recover globals. The [recovery directory](../guides/controllers.md#gpa6-recovery-files)
depends on the operation.

Restore targets the active slot. Use `--from-slot 1..4` to check it. The
older Apex `--slot 0..3` spelling is zero-based. Portable profiles can move
between all Apex 6 editions. When grip technology differs, the destination
keeps its grip records. Other profile capabilities must match.
Format versions must match except for the verified upgrade from
`22/19/10` to `25/110/10`. When the destination
requires [XMUL 1.10](../protocol/gpa6.md#xmul-110-on-pro-firmware-9086),
the planner converts 1.9 before writing. There is no reverse conversion.

The [restore transaction](gpa6-session.md#profile-backups-and-restores) verifies a recovery copy before
writing. Changed trigger records must be reproducible with area 0 commands.
The plan leaves all motor bytes outside the two trigger records intact. RAM 6 never
uses A4. A transition that would erase unknown bytes is refused. Save (A7)
is outside rollback. A missing reply leaves persistence uncertain.

- [Backup tests](../../tests/test_apex6_backup.py) cover exact recapture,
  malformed inputs, interrupted writes, stale slots and lost replies.
  [Firmware tests](../../tests/test_apex6_firmware.py) cover format changes.
- On a Pro (SKU 150, 9.0.6.8) over its receiver, seven cases covered a
  library round trip, mapping, lighting, motor modes, Save and reselection,
  cross-slot reuse and CLI restore with automatic recovery. A UUID timeout
  left one combined edit on the pad until a guarded restore completed.
  All four slots, global settings and the active slot matched the baseline
  after recovery.

## GPA6 vibration and trigger scenes

The backend, CLI and desktop implement the controls in the captured
Space Station Basic and Pro feedback pages. The reference entry, vibration,
trigger and gyro bundles matched the 2026-11-07 captures.
Both vendor vibration pages use `VibrationSimpleWorkbench-B-YLTJMI.js`; scene selection
uses `button-CIH827rx.js` and `TickRange-DyOSfYwy.js`.

| Control | Vendor behavior implemented |
|---|---|
| Grip vibration | Shared enable and strength 1–5; both grips receive the selected preset |
| Trigger-bound grip feedback | Independent left/right enable and strength 1–5; pull the configured trigger to feel its feedback |
| Trigger scenes | Twelve vendor scenes. The desktop edits each side separately. The CLI defaults to both sides. |
| Scene travel | Levels 1–3, selecting start positions 50/80/178 |
| Scene frequency | Levels 1–3 for the four looping gun scenes only |
| Normal mode | If any selected trigger is in scene mode, disable all selected motor modes, reset their profile-wide response curves to linear and clear their Base-layer trigger zones. |
| Vibration test | While either trigger exceeds 20%, refresh a 150-ms ordinary rumble effect every 50 ms; release/exit stops it |

Grip strength edits use XMUL TLVs 8/9. Rotary presets have end amplitudes
51/102/153/204/255; `hapticGrip` presets use 128/166/204/230/255. The enable flag
is bit 0 of the prefix byte. The web exposes these five levels, not freeform
vibration curves. Unselected flags, reserved bytes and inactive curve slots
are preserved by our codec. Trigger strength uses TLVs 6/7 and the vendor's
normalization/scaling, including recovery of its two known zeroed curve shapes.
Changing strength alone preserves the trigger's current motor mode.

Persistent trigger settings use **command 0x53, area 0**: targets 0/1 for
left/right; mode 0 off, mode 1 with ten scene bytes, mode 2 with binding bytes
`00 40 06`. The tested firmware clears the unused bytes in the selected 11-byte
motor-RAM record. Editors reject selected records whose unknown mode or nonzero
unused data cannot be restored through the supported commands. Other motor
records and the rest of RAM 6 remain unchanged. This does not widen A4 writes
to RAM 6 and does not change area-1 streaming cleanup.

With unchanged mapping bytes, replacing a scene or adjusting travel or
frequency takes one area-0 write per changed trigger. Each command replaces
the whole record. If the mapping also changes, the planner disables the
affected trigger before uploading the mapping and then sets the new scene.

`codecs.gpa6.feedback.HapticConfig` composes the existing `codecs.gpa6.profile.MappingConfig`
with lossless motor data. `vibration`/`set_vibration` and
`trigger_scene`/`set_trigger_scene` provide reusable backend controls.
`drivers.feedback.read` and `edit` bind a fresh state to its UUID and slot. Changes
across mapping/motors have ordered writes, full read-back and reverse rollback
only when the exact candidate remains on the same device/profile. Selecting
a scene zeros conflicting trigger vibration curves first; enabling vibration
from a scene disables that scene before enabling its binding. Settings may
persist without explicit save. Unknown scene parameters remain readable;
unsupported travel/frequency combinations require selecting a known scene.

`VibrationTest` uses `evdev_rumble.RumbleOutput` and an input node resolved under
the selected HID USB root. It never uses the first arbitrary gamepad, enters
waveform mode or writes profiles. Its refreshed finite rumble effect is
stopped and erased on exit. It reads settings once at startup and monitors
the open descriptor passively, including between holds. Its native
`ff_effect` ABI matched a compiled Linux-header check (48 bytes, union offset 16
on this host), and a hardware zero-output upload/start/stop/erase passed.

Independent offline execution of the pinned web helpers plus the vendor XMUL
encoder produced **160 complete-profile vibration cases** (both 1.8/1.9) and
**60 scene parameter combinations**. The fixture generator never imports the
Python implementation. Focused tests also cover preserved bytes,
capabilities, invalid settings, conflicts, normal-mode resets, cross-domain
rollback, lost replies, stale configurations, CLI opt-in and test cleanup.
See `tests/test_apex6_haptics.py` and `tests/test_apex6_haptics_gui.py`.

[Hardware results for motor feedback](../research/apex6.md#motor-feedback)

## Waveform backend

`flydigi/gpa6.py` implements GPA6, `flydigi/waveform.py` handles stereo DSP,
pacing and cleanup, and `flydigi/mock/apex6.py` models the device.
`tools/flydigi-apex6` provides identity reads and opt-in tone/WAV playback.
The registry preserves the entire 16-byte UUID. Both the udev rules and
the experimental USB relay's SDL launch options include `37d7:2502`.

Descriptor parsing selects the vendor output report ID and byte count, accepts
32–64 byte outputs and rejects ambiguous or smaller layouts. Hidraw writes
include a report ID or zero placeholder; unnumbered reads do not. The command-7
versions are exposed for diagnostics; no version is interpreted as an Apex 5
profile format. Motor RAM layout 2 is validated when restoring the current
motor modes on exit, following the native engine.

Additional static anchors from the same pinned native executable:

| RVA | Recovered behavior |
|---|---|
| `21dfd0` | Enables both trigger VCMs with `01 02 03 00 40` when requested, or disables them with `01 02 00`. Only linear-grip models receive the subsequent grip command. |
| `21e27d` | Grip stream setup: command `53`, payload `01 12 02 40 00` |
| `21e410` | Stop disables both triggers, then any linear grips. The engine checks each write without waiting for an ACK. |
| `21e5b5` | Grip disable: command `53`, payload `01 12 00` |
| `222ee0` | Read RAM ID 6 using command `A3` (native chunk size 20; web default 16) |
| `22cd00`, `22c780` | Layout 2: triggers at offsets 1/12 (modes 0/1/2, parameter lengths 0/10/3); grips at 23/25 (modes 0/1, parameter lengths 0/1) |
| `223366` | Area-1 replay, targets `00`, `01`, `10`, `11`; checks write success only and stops on the first failed write |
| `223f70` | Separate general motor-setting API checks command-53 ACK payload status; not called by the restore loop |

The emulator models area-1 writes as volatile and RAM 6 as the persistent
motor mapping. It resets live modes when the profile changes and requires
realtime setup on each selected waveform target. The standalone grip CLI
disables trigger output during playback. The USB relay defaults to independent mode 4 presets.
Only the [shared Fusion option](#trigger-feedback) enables mode 3 for the pair.
Session cleanup uses native stop commands and replays the fresh motor
mapping without waiting for mode ACKs.

The DSP accepts 48 kHz stereo PCM or the two haptic channels from four-channel
DualSense PCM. It uses a 769-tap Blackman-windowed sinc low-pass at 350 Hz before
48:1 decimation, with 8 ms group delay. Packet pacing is nominally 8 ms. The
40 ms queue cap, stale-data discard and neutral underruns are tested using a
fake clock. During playback the open hidraw descriptor reports hangups and
errors without UUID or slot queries. An onboard profile change keeps
the same connection open. Sessions check identity on
open and before motor cleanup, then read the current motor map. Claims exclude this project's other
writers for the whole session. Hardware timing and third-party software that
does not honor advisory locks remain untested.

`tests/test_apex6.py` covers identity variants, descriptors, format versions,
legacy-write refusal, independent encoder fixtures, stereo isolation and
anti-alias filtering, chunk boundaries, pacing, underruns, bounded backlog,
transport failures, ignored mode ACKs, restoration-read failures, profile changes, UUID replacement,
reconnect, contention, and the command-line mock route. The tests run without
research files or vendor binaries.

`tests/fixtures/apex6-encoder.json` stores 71 native quantizer results and 48
native streaming packets with their input samples. `tools/gen-apex6-fixtures`
regenerates these by calling the pinned executable's routines under Unicorn
through the local research harness; it never imports the production encoder.
Regeneration requires the ignored research directory and its optional research
dependencies. Only input/output protocol facts, not vendor implementation or
assets, are stored in the fixture.

## Implemented USB DualSense integration

Both Apex 6 models use XInput for gamepad input and the GPA6 vendor interface
for motion and trigger output. The Pro also streams grip waveforms over GPA6.
The base model sends rotary grip levels through the XInput evdev node. The
USB/IP relay verifies the UUID and shared USB parent of the physical
interfaces and exposes a virtual DualSense gamepad and audio device per pad.
[Launch instructions](../guides/gaming.md#apex-6-and-apex-6-pro-virtual-dualsense)

### Motion input

The relay reads unsolicited `0xef` reports on a separate vendor handle
for either of two purposes. Independent Mode 4 uses raw trigger travel.
Motion forwarding uses gyro and acceleration when the pad advertises an IMU.
With `--no-motion`, Mode 4 keeps reading trigger travel and shared Fusion
skips the raw stream. Only forwarded samples count toward `motion`.

If the stream is idle, command `0x11` enables raw input for the session. On exit,
the relay releases the route it enabled. Each valid sample supplies six
signed words starting at byte 17 of the unwrapped report. The relay maps
gyro to `(Y, −X, −Z)` and acceleration to `(X, Z, −Y)`, then encodes
both using the calibration in the virtual DualSense’s feature report
`0x05`. [Decoder](../../flydigi/gpa6.py) · [Pro receiver report fixture](../../tests/test_ds5_apex6.py)

A brief wireless power cycle can leave the receiver enumerated and gamepad
input working while raw motion stops. The relay watches valid motion reports,
including stationary samples. After 500 ms of silence on an established stream
that it enabled, the relay checks the UUID and takeover status automatically.
The output worker sends the requests without waiting. The input handle reads
the broadcast replies. If the same pad is idle, the worker requests raw motion
again. Missing replies expire after 600 ms. The relay retries every three
seconds until motion reports resume or the device disconnects. No stick
movement or button press is needed.
Normal streaming sends no periodic queries. USB removal still uses the
ordinary disconnect and reconnect path.

On December 6, 2026, the Pro receiver on firmware `9.0.8.6` stayed enumerated
during a quick power cycle. Input returned but motion stayed silent for nine
seconds until a manual raw-motion request. A longer power cycle removed the
USB device and normal reconnect restored motion. To test automatic recovery,
we disabled the relay's own raw route after 40 samples, supplied no evdev
input and deliberately ignored the first recovery UUID reply. The relay
retried three seconds later. Motion returned 28 ms after that retry began.
The feedback session stayed open and the active profile matched its backup
after cleanup.

On November 30, 2026, a receiver-connected Apex 6 Pro (SKU 150, firmware
`9.0.6.8`) produced these peak gyro readings on the virtual DualSense.
The operator then confirmed gyro worked in-game.

| Movement from face-up | Dominant virtual axis | Outward peak (counts) | Return peak (counts) |
|---|---|---:|---:|
| Lift the trigger edge | X, pitch | +1,383 | −2,345 |
| Turn left with the pad level | Y, yaw | +1,484 | −2,330 |
| Lift the right grip | Z, roll | +1,779 | −2,650 |

Other Pro reports differ on axis order. `hotuns` tested six rotations and
posted before/after SDL captures. `wankey` said Flydigi planned a firmware
correction. `rudanok007` later reported that a different mapping fixed
their unit. The reports give no firmware version for selecting between the
mappings. [SDL #16596](https://github.com/libsdl-org/SDL/issues/16596) · [ApexSenseBridge #97](https://github.com/ReynArts/ApexSenseBridge/issues/97)

### Trigger feedback

Both Apex 6 models offer **independent presets** by default and **shared
Fusion** with `--fusion-triggers`. You can [switch renderers during a game](dualsense.md#live-feedback).
The last accepted choice survives reconnects and lost motion reports. Each flagged 11-byte
DualSense block updates one side. The relay retains the latest recognized
effect per side between output ticks. Unflagged sides and unknown IDs keep
their previous effect. A stop and reapplication between ticks can merge.

| DualSense effect | Independent presets (Mode 4) | Shared Fusion (Mode 3) |
|---|---|---|
| Feedback (`01`, `11`, `21`) | 85 Hz loop at the strongest requested level, starting at the first active position. | 85 Hz buzz that follows position and individual zone strengths. |
| Weapon (`02`, `12`, `25`) | One-shot at the break point. | Decaying 95 Hz kick on crossing the break point. Release below the start to rearm. |
| Vibration (`06`, `26`) | Loop at the requested frequency and peak level. | Tone at the requested frequency, gated by start position or individual zone levels. |
| Bow (`22`) | One-shot at the snap point. | Rising draw followed by a snap. |
| Galloping (`23`) and Machine (`27`) | Constant loop at the requested rate. | Timed pulses or amplitude changes within the travel interval. |
| Stop or Off (`00`, `05`), factory/debug (`fc`–`fe`) | Clear the addressed preset. | Silence the addressed side. |

**Independent presets.** The relay disables trigger streaming at setup.
It sends a [runtime command](../protocol/waveforms.md#independent-trigger-presets)
only when a side’s translated preset changes or needs a retry. The controller
handles activation and release locally. A single preset has one threshold
and strength, so it cannot reproduce gaps between zones or a changing envelope.
The relay sets a minimum threshold of 32/255 to leave room for release hysteresis.

The relay sends at most one preset change per 8 ms output tick. When both
sides need an update, the skipped side gets the next eligible exchange if
still due, using its latest preset. On a fresh tie a one-shot goes before
a loop because the controller must see a crossing after arming. Otherwise
LT goes first. The relay waits up to 16 ms for the reply, then allows 8 ms
before the next exchange. This wait can also delay grip output.
A missing reply schedules one retry after 125 ms.
A newer request on that side supersedes the retry. A second timeout or
explicit refusal of a preset is logged as unconfirmed. A failed clear is
retried once, then the relay attempts cleanup and reopens the feedback session
if the retry fails. Acknowledgements carry no side or effect identifier.

For each armed side the relay uses bytes 15 and 16 (LT and RT) of a valid
unwrapped `0xef` report while bit `0x08` of byte 30 is clear and the sample
is less than 50 ms old. Otherwise it uses the corresponding evdev axis.
Raw travel can bypass profile processing. The virtual L2/R2 button bits
follow the selected nonzero values. The Pro can report only 0 or 255 on
XInput during a preset. [Measurements and firmware evidence](../research/apex6.md#trigger-routing-on-pro-firmware-9086)

**Shared Fusion.** The relay enables the trigger pair with `0x53` payload
`01 02 03 00 40`. Every 8 ms it renders eight samples per side using XInput
travel. For weapon and bow effects it also tracks the lowest travel on
each side across complete evdev frames since the last packet. A release
below the start followed by a fresh crossing can produce another kick
even within one packet interval. Off stops the burst. Reapplying the same
break still requires a release to rearm.

A single active cue passes through. Identical encoded blocks play
once at their original level. For different active blocks, opposite signs
sum directly and same-sign magnitudes mix as `a + b − a × b`. This keeps
both cues within full scale. Both held triggers can reproduce that single
`0x57` column. The Pro’s two grip columns remain independent. The base pad
continues to use 60 Hz rotary grip output.

[Relay](../../flydigi/ds5_apex6.py) · [Effect decoder and mixer](../../flydigi/ds5_trigger_waveform.py) · [Effect tests](../../tests/test_ds5_trigger_waveform.py) · [DualSense effect fields](https://gist.github.com/Nielk1/6d54cc2c00d2201ccb8c2720ad7538db) · [PadForge carrier frequencies](https://padforge.org/docs/reference/flydigi-apex-internals/#apex-6-pro)

#### Deathloop trigger waveform capture

The [December Mode 4 tests](../research/apex6.md#trigger-routing-on-pro-firmware-9086)
reused the three blocks below. The waveform measurements in this section
predate the shared mixer.

On November 30, 2026, simultaneous USB captures on the Pro and its virtual
DualSense recorded these game-supplied blocks.

| Trigger | Effect | Raw 11-byte block |
|---|---|---|
| Left | Ten zones of feedback at strength 1/8 | `21 ff 03 00 00 00 00 00 00 00 00` |
| Right | Weapon spanning zones 2–3 at strength 1/8 | `25 0c 00 00 00 00 00 00 00 00 00` |
| Right | All ten zones vibrating at 23 Hz and amplitude 5/8 | `26 ff 03 24 49 92 24 00 00 17 00` |

Across 15 pulls from 21:51:34 to 21:51:51 local time, physical R2 rose and
returned to zero in 43–297 ms. The virtual reports showed exactly 15 presses
and releases. The R2 button bit agreed with analog travel in every sampled
report. The Pro received right-trigger waveform packets during 12 pulls.
The operator reported occasional double shots. The captures do not contain
round counts. Following this run, the trigger amplitude curve was raised to
`level + 0.4 × level × (1 − level)`. This raises the captured recoil from
62.5% to 71.875% of full scale and the aiming cue from 12.5% to 16.875%.
After restarting the Pro relay, four more physical R2 pulls returned to
zero. The USB capture measured peak recoil excursions of 91–92 sample
codes, up from 80 in the first run.

### Grip feedback

On the Pro, the relay filters and resamples the game's
stereo haptic channels for the linear grips. It adds HID rumble as 80 Hz
left and 160 Hz right tones at up to 45% peak amplitude per side, clipping at the
encoder. The Pro's audio tuning control is `--gain`.

On November 30, 2026, the USB audio callback on a physical Pro received four
one-second 80 Hz pulses at 20% PCM amplitude and the default gain of 1.5.
The first pair occupied the left haptic channel and the second pair occupied
the right. The operator felt the pairs in that order at similar strength.
The relay accepted all 1,150 submitted audio buffers. Of the waveform frames
written, 209 carried signal only on the left, 210 only on the right, and 565
were neutral. Trigger samples stayed neutral throughout. Output ended in
silence, and the motor RAM and profile fingerprints matched after cleanup.

In the first Deathloop run on the Pro, PipeWire showed a dedicated 48 kHz
four-channel VoidEngine stream routed to the virtual DualSense. The relay
measured signal on both grip channels (RMS 3,092 left and 3,002 right in
one ten-second window) and zero on the headphone and speaker channels. The
operator felt no grip feedback. The earlier callback pulse test supplied
status zero in its USB descriptors. Linux USB/IP submits audio packets with
initial status `-EXDEV` and actual length zero. The relay had treated this
initial status as a completed failure and replaced the audio with silence.
Playback now reads the submitted offsets and lengths on both grip types.
[Linux USB submission code](https://codebrowser.dev/linux/linux/drivers/usb/core/urb.c.html#486)

After the fix, a direct PipeWire test played the same 80 Hz left and right
pulse pairs through the virtual DualSense's four-channel audio sink. The
first submitted packets each had length 384, actual length zero and status
`-18`. The relay wrote 201 waveform frames containing signal to each grip.
HID rumble and trigger counts stayed zero, and the operator felt the pulses
and described them as somewhat weak at 20% input amplitude and gain 1.5.

The operator then felt the grip effects in Deathloop. PipeWire showed a
four-channel VoidEngine stream on the virtual DualSense alongside separate
stereo sound on the laptop speakers. After subtracting the direct-test
baseline, the relay wrote 11,117 game waveform frames with signal on the
left and 10,822 on the right. HID rumble stayed at zero. Each side received
8,009 trigger effect fields, all Off (`0x05`). The run ended before an
active trigger effect could be verified.

The attached Pro also advertised `FF_RUMBLE` and 16 effect slots on its
XInput gamepad node. This was a read-only check. The relay selects stereo
streaming from the Pro's GPA6 `haptic_grip` flag.

The base Apex 6 sends each rotary motor the stronger of its HID and
audio-derived levels using evdev `FF_RUMBLE`. A 40 ms gap clears the audio
contribution while preserving any active HID rumble. If the evdev node lacks
write permission or rumble support, the relay logs the problem and continues
serving trigger feedback. [Shared Apex 5 and base Apex 6 audio conversion](dualsense.md#haptic-audio-conversion)

For the Pro's linear grips, USB callbacks queue up to 40 ms of PCM. The
output worker discards stale blocks and resets the filter after overflow.
A disconnect releases virtual inputs and clears feedback on both Apex 6
models. On exit, the relay rereads motor RAM and attempts to replay both
trigger entries and, on the Pro, both grip entries. The firmware can reject
replay even after playback stops. [Motor restoration findings](../research/apex6.md#native-engine-restoration-investigation)

Pinned native-code fixtures cover motor setup, stop and matching cleanup.
The relay tests exercise USB output reports, trigger routing and release,
grip mixing, reconnect and shutdown with fake controllers. Base-model playback
and the feel of other trigger effects remain unverified. The separate [xHaptics renderer](xhaptics.md) synthesizes grip waveforms
from recordings or live game audio. The Apex 6 Pro passed the
[Fusion pulse test](../research/xhaptics.md#apex-6-pro-fusion-playback)
with silent audio and live rumble.
[Lifecycle fixtures](../../tests/fixtures/apex6-lifecycle.json) · [Relay tests](../../tests/test_ds5_apex6.py)

[Earlier mode-4 trigger experiments on the Pro](../research/apex6.md#earlier-mode-4-trigger-experiments-on-the-pro)

## Implemented read-only configuration snapshots

`tools/flydigi-apex6 snapshot FILE` captures global RAM and the currently active
slot's mapping, lighting and motor RAM. This is an active-state diagnostic
snapshot, including unsaved changes, not a backup of all stored profiles.
It requires a recognized Apex 6 SKU but does not require `hapticGrip`. It never
selects another slot or sends configuration/write/save commands.

Additional anchors in the pinned web bundles:

| Bundle/function | Recovered behavior |
|---|---|
| core `ee` | A3 QUERY_RAM request `[1, ramId]`; response `[1, status, ramId, activeSlot, len:u16le, crc32:u32le]` |
| core `_t`, `te` | A3 READ_CHUNK request `[0, ramId, index, 16]`; response `[0, status, ramId, activeSlot, total:u16le, index, count, data...]` |
| core `Zt`, `Je`, `Jt`, `Qe` | RAM IDs 1=global, 4=lighting, 5=mapping, 6=motors; corrected and confirmed on hardware |
| core `vt` | A1 active slot, four slot CRC16s and global CRC16 |
| core `Ct`, `qt`, `K` | Four-byte length/CRC16 envelope; CRC16-CCITT with initial FFFF; reflected IEEE CRC32 for RAM fingerprints |
| core `tn`, contract `ir` | Global RAM payload at bytes 2–81, including name/settings offsets |
| codec `Ne`, `be`, `ge`, `Te` | XMUL versions 8/9, slot header and runtime timing fields |
| codec `Mn`, `$n`, `wn` | LGHT v2 header/data sums and off/solid/breathing/gradient/streaming/default modes |

`Protocol.read_ram` validates every chunk's status and echoed fields, verifies
the assembled CRC32, and compares before/after RAM fingerprints. It accepts a
short or padded final chunk, trimming to the reported total length. Reads are
limited to 4096 bytes per block: a 16-byte chunk and one-byte index cannot
address more without wrapping. No unproven paging extension is used.

The [shared GPA6 reader](../../flydigi/drivers/gpa6_capture.py) holds an
advisory claim throughout capture. It rechecks all four fingerprints, the
A1 state, format versions and full UUID. A third-party writer can still
change the controller between checks.

Snapshots preserve each block's raw bytes and CRC32. Both GPA6 drivers
decode v22/v25 global settings, XMUL headers, supported mappings, macros,
response curves, motion controls, LGHT v2 settings and layout-2 grip and
trigger records. Loader and playback warnings use the selected build's
rules. An unsupported layout or failed inner-format check produces a
`decode_error` alongside the original bytes. A readable header remains
available even if the remaining mapping cannot be decoded. A successful
read alone grants no permission to restore or activate those bytes.
Files are published atomically after capture and never replace an existing path.

`tests/test_apex6_config.py` covers boundaries, numbered/compact replies,
short/padded chunks, malformed echoes, corrupt data with valid packet checksums,
timeouts, profile/UUID/configuration changes, contention and file publication.
`tests/fixtures/apex6-config.json` contains synthetic inputs and outputs from the
pinned vendor JavaScript: all six lighting modes, both vibration states,
v1.8/v1.9 mapping headers, envelope checksums and global settings offsets.
`node tools/gen-apex6-config-fixtures` regenerates it from SHA-256-checked raw
research bundles without importing the Python implementation. Ordinary tests
need neither Node nor the ignored vendor files.
