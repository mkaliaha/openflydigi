# Apex 6 evidence and hardware tests

[Configuration packets](../protocol/gpa6.md) · [Screen uploads](../protocol/screen.md) · [Motor waveforms](../protocol/waveforms.md) · [Linux implementation](../development/apex6.md) · [Current validation](../../PROGRESS.md#apex-6-validation)

## Physical checks on Apex 6 Pro

[Configuration and persistence](#apex-6-pro-hardware-findings-2026-11-07) ·
[Action zones](#action-zones) · [Macros](#macro-playback) · [Response curves](#response-curves) ·
[Two controllers](#two-pad-desktop-acceptance) · [Motor feedback](#motor-feedback) ·
[Trigger routing on 9.0.8.6](#trigger-routing-on-pro-firmware-9086) ·
[Earlier mode-4 experiments](#earlier-mode-4-trigger-experiments-on-the-pro)

## Evidence and versions

| Component inspected | Version | What it establishes |
|---|---|---|
| Updated installed Space Station | 4.2.2.3 | Old .NET SDK, architecture probe, desktop compatibility boundaries |
| Official web Space Station | V5.0.1.1 | Model/capability handling, new configuration codec, xHaptics UI |
| Separate Flydigi xHaptics Engine | 5.0.1.4 | Native C++ HID output, motor sample rate, stereo DSP and lifecycle |
| Flydigi xHaptics Engine update | 5.0.2.12 | Offline comparisons of spectral analysis, transient separation, carrier synthesis and packet encoding. [Release evidence and Go implementation](../development/xhaptics.md) |

The desktop update completed, including replacement of `hidapi.dll`. Its ASAR
package metadata reports 4.2.2.3; the installation's plain `version` file is
the Electron version. Desktop assemblies were decompiled. The separate engine
was downloaded and **unpacked without installing or starting it**; selected
native routines were disassembled and emulated offline. All 119 files in the
5.0.1.4 release manifest matched their SHA-256 hashes. Its generation date is
2026-09-21.

The Space Station 4.2.2.3 renderer requests `/pc/adapter_trigger/list` with
`version=0`. Its HTTP client sets `appVersion` from the app version and
sends the interface language. The separate 5.0.2.12 Engine builds a
versioned request with `appVersion` and `language`. On December 18, 2026,
requests with desktop versions 4.2.2.3 and 4.2.3.1 returned the same games.
The [catalog comparison](../development/game-detection.md#catalog-downloads)
records how the Engine response differed.

First-party inputs:

- [Web Space Station](https://space_station.flydigi.com/).
- [Device/core protocol](https://space_station.flydigi.com/assets/vendor-gpa6-core-D5jdJfEw.js).
- [Configuration codec](https://space_station.flydigi.com/assets/vendor-gpa6-codec-C4fNnifj.js).
- [xHaptics page](https://space_station.flydigi.com/assets/XHapticsPage-BwKsY_vv.js).
- [Engine installer](https://tencent-api.cdn.flydigi.com/app/Flydigi-Engine-5.0.1.4-x64-setup.exe), from
  `POST /api/Update/software` on the web host with
  `{"version":"5.0.0","app_class_type":22}`. The PC update API returned the same release.

Local evidence is under ignored `work/apex6-research/`. Vendor code/binaries are
not distributed with these notes. `evidence-manifest.json` pins the raw inputs:

| File | SHA-256 |
|---|---|
| Desktop `SpaceStationService.exe` | `9116d63a340268f24eb20f64207e8fd1cf47213e917a91d26b4a5742a5f7cf76` |
| Desktop `app.asar` | `0d7eeb0b87598cfc33be64e36b62a594075c205c1ed563bb9ade11bb32a7c494` |
| Engine installer | `5c8f450113a96ef1715a4fb11ae79995702e832b6996b4308774a55c73e81d42` |
| Extracted `xHaptics Engine.exe` | `176f4ee36ba66d818d2c785cc7688ff7608d2a3e50b5d87ce20d1cbd49c444a6` |

## What the new haptics expose

The web table names device IDs **149 = Apex 6**, **150 = Apex 6 Pro**, and
**152 = Apex 6 Pro Phantom Blade Zero**, all family `k6`. Its HID filter is VID
`37d7`, PID `2502`, usage page `ffa0`. These are software references, not a
measured descriptor or complete list of connection modes.

[A later Space Station listing](https://github.com/mkaliaha/openflydigi/issues/21)
identifies **Apex 6 Pro Zenless Zone Zero** (DeviceType **153**) as `k6`.
On December 16, 2026 the [firmware catalog](https://space_station.flydigi.com/api/Update/firmware)
returned identical responses for DeviceTypes 150, 152 and 153. With app
5.0.0 and main firmware 9.0.4.1, all three offered the same main (9.0.8.6),
receiver (0.5.0.9), RF (1.0.6.3) and SI (0.1.1.3) images.

On December 26, 2026, [web Space Station V5.0.3.12](https://space_station.flydigi.com/assets/index-DLutIhwW.js)
listed Phainon (154), Endfield Camille (155), [Endfield Arcane (156)](https://github.com/mkaliaha/openflydigi/issues/43)
and Pro EVA Ayanami Rei (157) as `k6`. The 4.2.3.1 desktop SDK's
`K6SkuClassifier` groups 154–156 with 149. The [web HID filters](https://space_station.flydigi.com/assets/vendor-gpa6-core-BPfCX4IE.js)
and [product mapping](https://space_station.flydigi.com/assets/vendor-gpa6-contract-zgp8mXE5.js)
select `k6` for `37d7:2502` on usage page `ffa0`. Using the same app
and main versions as above, the catalog offered the same 9.0.8.6 main
image URL for 149, 150 and 154–157. These checks used no controller UUID.

The driver applies the same mapping rules to all Apex 6 editions on
matching firmware and preserves the reported DeviceType in backups. The 9.0.8.6
[firmware replay](../../tools/firmware_acceptance/apex.py) uses simulated
base flags for 149 and 154–156 and Pro flags for 150, 152, 153 and 157. A [wired PBZ on 9.0.4.1](https://github.com/mkaliaha/openflydigi/issues/2)
reported feature byte `0x9f` and format versions `22/19/10`. The equivalent
[ZZZ hardware readings](https://github.com/mkaliaha/openflydigi/issues/21)
are pending. PBZ and ZZZ each have a distinct
[stock LCD animation](../protocol/screen.md#stock-lcd-animations).

The `k6` profile calls both trigger actuators `vcm`. Grips default to `rotor`,
then change to `vcm` when the device reports `hapticGrip`. Diagnostics call that
capability “LRA grip.” The driver must read capabilities instead of assigning
identical motors to every `k6` SKU. This evidence does not prove the flag values
returned by every physical SKU/firmware combination.

New command-1 device information has a feature byte at payload offset 24:

| Bit | Decoder field |
|---:|---|
| 0 | `featureImu` |
| 1 | `featureLed` |
| 2 | `featureSwitch` |
| 3 | `featureScreen` |
| 4 | `featureTriggerHaptic` |
| 5 | `featureTriggerVibrate` |
| 6 | `featureAudio` |
| 7 | `featureHaptic` → runtime `hapticGrip` |

That decoder has seven firmware-version fields. Command 4 returns a 16-byte
UUID. The Apex 5 UID is 13 bytes.

The UI and engine support game-audio conversion, separate trigger/grip gains
and enable switches, grip attenuation while triggers are pressed, inactivity
sleep/resume, adaptive-trigger configurations, and racing telemetry effects.
The browser delegates to a local engine using HTTP port 18757, WebSocket port
18758, and launch URI `flydigi-xhaptics://start`.

The packaged grip presets select a stereo `hpss-mapper-v2` algorithm. Their
parameters separate harmonic/percussive content and map band envelopes to
low-frequency carriers; one balanced preset uses 60, 80 and 120 Hz carriers.
There are attack/release, phase and resonance-limit controls. These are
synthesized waveforms, not just two RMS levels. The engine requires 48 kHz PCM
input and reports a **1,000 Hz motor sample rate**.

The USB/IP relay filters and resamples the game's dedicated DualSense
haptic channels. The [xHaptics renderer](../development/xhaptics.md)
synthesizes grip samples from a stereo recording or a live PipeWire game
stream. The opt-in [`fusion-play` command](../development/xhaptics.md#play-live-fusion)
sends mixed samples to haptic triggers and any [linear grips](xhaptics.md#motor-selection-on-the-base-apex-6). The [Apex 6 Pro pulse test](xhaptics.md#apex-6-pro-fusion-playback)
confirmed playback with silent audio and ordinary rumble after both normal
exit and Ctrl+C.
[Forza Horizon 6](xhaptics.md#forza-horizon-6-grip-playback)
passed two 60-second grip tests with live audio and rumble.

## Offline verification

RVA anchors in the pinned executable (image base `0x140000000`):

| RVA | Observed function |
|---|---|
| `224370` | Streaming control byte and eight-sample payload builder |
| `22d160` | Float-to-byte conversion |
| `22cbf0` | Private-frame padding, length and checksum |
| `2268d0` | Zero HID placeholder + private frame → Windows `WriteFile` |
| `19f0a0`, `19eea0` | Racing reference-report builder and checksum |
| `19dbad`, `19dcbb` | Forza real-time trigger setup and waveform call sites |
| `19f250`, `19f290`, `226640` | Forza trigger setup builder, racing report validation and 33-byte write |
| `223ac0` | Generic 0x53 configuration + ACK path |
| `0e573e`, `0ef6a8` | 1000 Hz values in status/DSP diagnostics |

`work/apex6-research/verify_engine_packets.py` uses Unicorn to exercise the
actual streaming builder and quantizer. Allocation, diagnostic copies, locks,
device-open and HID calls are replaced by in-memory stubs. **71 quantizer cases
and 48 streaming cases passed**, covering clipping, neutral, short/long buffers,
channel enables, and selectors 0–2. Results are in
`engine-packet-verification.json`. This is verification of encoding, not a full
pad emulator, firmware acceptance test, or test of physical motor response.

## Why desktop 4.2.2.3 is not enough

All 18 compared `K6*.cs`/`ControllerSdk.cs` files are byte-for-byte unchanged
from the local 4.2.1.5 decompilation. No `K6Trigger*`/`K6Realtime*` call sites were
found in the decompiled desktop service or adaptive-trigger service.

The old SDK mode command has two mode bytes, whereas the current engine uses
area/target/mode. Its real-time packet uses length 28 and checksum at old-buffer
offset 30 over different bytes. The engine uses length 27 and the [retail waveform format](../protocol/waveforms.md#recovered-real-time-packet).
The [older SDK transcription](../../PROTOCOL.md#3b-k6trigger--low-level--waveform-gated-to-k6-in-the-sdk)
is historical evidence rather than the shipping implementation reference.

`ControllerCommunicationThread.ProbeNewArchitecture` probes command 7. On
success it accepts PID `2401` into the new-architecture branch and reports
other PIDs unsupported. `ControllerRepository` skips old profile initialization
in that branch. Updating the desktop alone therefore does not expose the whole
current Apex 6 implementation.

GPA6 command 7 reads format versions, 0xA3 reads RAM blocks and 0xA4
stages and commits chunks with length and CRC32 checks. XMUL 1.8–1.10
profiles contain layers, activators, macros, zones and optional TLV blocks.
LGHT stores lighting separately. Legacy Apex 5 profile writes are refused
even when waveform streaming is enabled.

## Local reproduction

Desktop sources: `work/apex6-research/4.2.2.3/decompiled/`. Formatted web bundles:
`work/apex6-research/web/pretty/`; anchors `Tn` (info), `rn` (0x53), `On.k6`
(defaults), router `ut` (runtime grip override). Engine presets:
`engine-unpacked/{app}/config/profile-packages/global/realtime-audio/`.

The engine installer uses Inno Setup 7.0.0.3. Maintainer-distributed `innounp`
2.71.1 extracted it under Wine with `-x -b -q -y -dengine-unpacked`; the old
installed `innoextract` could not parse it. Offline verification dependencies
were installed only under ignored `work/apex6-research/python-tools/`.

To reproduce the vendor launch, use a preconfigured Wine prefix inside the
local `wine-arch` box. This environment is specific to vendor research. See [GUI setup](../../gui/README.md#runtime) for OpenFlydigi.

```bash
distrobox enter wine-arch -- bash -lc '
  export WINEPREFIX=$HOME/.local/share/wineprefixes/flydigi
  export WINEDEBUG=-all
  cd "$WINEPREFIX/drive_c/Program Files/Flydigi Space Station"
  setsid nohup wine "Flydigi Space Station.exe" >/tmp/ss-launch.log 2>&1 </dev/null &
' </dev/null
```

The detached run established the UI/backend socket. The cause of failures
with attached launches is unknown.

## Apex 6 Pro hardware findings, 2026-11-07

GPA6 connection mode 1 identifies the receiver and mode 0 identifies
direct USB. Both transports report the same UUID and configuration
blocks. Other mode values remain unverified.

The tested device reports SKU 150, USB `37d7:2502`, firmware `9.0.6.8`, format
versions `(22, 19, 10)` and feature bits `0x9f`. Its vendor collection uses
unnumbered 32-byte input/output reports: hidraw writes need a leading zero;
reads do not. Battery level is on a 0–10 scale, unlike Apex 5's 0–5 scale.
The device list uses the scale for each model.

Captured descriptor, identity replies and initial RAM blocks are in
`tests/fixtures/apex6-hardware.json`. Local traces and before/after snapshots
are in ignored `work/apex6-hardware-20261107/` and
`work/apex6-acceptance-20261107/`.

RAM 4 contains LGHT lighting and RAM 5 contains XMUL mapping. Identical
control requests at intervals of 0, 5, 20 and 50 ms time out in the
receiver test. Intervals of 100 and 200 ms succeed. The transport applies
a 100 ms minimum interval only to consecutive identical GPA6 control
requests. Legacy packets and the 8 ms waveform stream are exempt.

| Hardware check | Result |
|---|---|
| A0 sleep-time change and restore | All other global bytes unchanged |
| 600 ms long press | Retained across A2 selection. A slot change alone cannot establish flash persistence. |
| [A4 mapping transfer](../protocol/gpa6.md#transport-and-configuration-commands) | One observed chunk timeout. A repeated offset replaces the same bytes. Six successful mapping edit and restore round trips. |
| M1 → B | Upper-right rear paddle produces Linux `BTN_EAST` (305) press and release events. |
| Solid lighting and timing | Lighting readback matches the edit and restore. All four blocks match their initial values after timing restoration, Save and slot reselection. |

A timed-out, offset-addressed chunk allows up to three attempts.
The editor never retries Begin or Commit.

`flydigi/codecs/gpa6/profile.py` edits XMUL v1.8/v1.9 mappings without rebuilding unrelated
sections: other layers, macros, trigger/stick zones, curves, metadata and
reserved bytes are preserved. `map` replaces one source's activators with one
simple gamepad target, or removes the override with `default`. Timing changes
touch only the two u16 fields and enclosing checksum. The fixture generator
also executes the independent vendor encoder on complex two-layer profiles
with macros and zones; tests compare complete edited bytes for both versions.

A0 writes global fields. A4 writes RAM 4/5. Saved trigger scenes use
area-0 motor commands, separate from A4. UUID/model/format checks,
slot fingerprints and advisory claims prevent common targeting mistakes.
After an ambiguous single edit, reload before writing again. During a
multi-step operation, rollback requires the exact intermediate bytes on
the same controller and slot.

**A4 edits can persist without A7.** The Pro 9.0.6.8 hardware check
confirms retention of an A → B mapping across a controller and receiver
restart. Exact flash timing is unknown. A missing A7 reply leaves
persistence unconfirmed. Disconnects and concurrent writes can prevent
restoration.

The generic Apex mock models persistence at A4 commit. The 9.0.8.6 mock
models the [queued switch and save tasks](#profile-and-motor-state-in-pro-9086-replay).

All eight implemented global fields passed temporary write/read-back/restoration
on hardware, including all supported report rates and stick resolutions. FN+B
selected profile 2 with quick switching enabled and stayed on profile 1 when
disabled, confirmed both by A1 and the built-in screen. With XInput Home off,
two Logo/Home taps produced no guide events; with it on, two `BTN_MODE` (316)
press/release pairs arrived over direct USB. A one-minute sleep timer put the
wireless controller to sleep: the user observed its disappearance from the
system while the receiver remained plugged in, and USB inventory showed no
Flydigi device at that point. Waking it restored the same UUID; the original
15-minute timer and every active configuration block were then restored.
Center auto-adjust was checked by write, read-back and restoration.
[Local mapping](#turbo-button-shortcuts-on-pro-firmware-9086) was later
tested physically on 9.0.8.6. See [third-party takeover](#third-party-takeover-permission),
[stick and trigger response](../protocol/gpa6.md#stick-and-trigger-response-editor) and
[native feedback](../development/apex6.md#gpa6-vibration-and-trigger-scenes) for separate checks.
Diagnostic snapshots cannot be imported. Use [profile packages](../development/apex6.md#restorable-profile-packages-and-library)
for restores.

### Third-party takeover permission

A receiver-connected test on the same firmware exercised the cooperative
request used by SDL and the older SDK: GPA6 command `0x1c`, a one-byte
acquire/release flag followed by a 20-byte ASCII owner tag. The new descriptor's
framing and checksum were used. Command `0x10` status has active at payload byte
0 and permission at byte 4, matching the web client's decoder. These bytes must
not be interpreted as the legacy Apex 5 transport flags.

| Operation | Observed result |
|---|---|
| Acquire with permission off | Grant byte 0; status inactive |
| Enable permission, then acquire | Grant byte 1; status active |
| Release while permission stays on | Grant byte 1; status inactive |
| Acquire again, then disable permission | Status immediately inactive with permission off |

Acquisition also started unsolicited `0xef` input reports; release/revocation
stopped them apart from a pending report during release. Their input/motion
layout was not decoded by this check. The owner name was not echoed in status.
Only one requesting client was exercised: owner arbitration and timeout expiry
remain untested. The official browser UI's response was not exercised, although
its inspected code uses the same active/allowed status bits.

The original permission was restored to off. All configuration blocks and the
active slot matched the pre-test snapshot, and final takeover status was inactive.
`tests/fixtures/apex6-takeover.json` holds captured request/reply bytes and status
payloads. The fake pad models the measured permission/grant/release/revocation
sequence; it does not model competing owners, expiry or raw input streaming.

### Remaining acceptance observations

The one-second left-grip test at 80 Hz/amplitude 0.12 was felt by the user;
the controller was quiet afterward. Neutral/disable succeeded, but restoring
mode 1 on targets `0x10`/`0x11` returned error 1 with both tested parameter
lengths. Motor RAM stayed unchanged. A later direct-USB sequence separately
confirmed left-only, right-only and both grips, with quiet pauses and a quiet
ending. Both mode-1 restore requests still returned error 1. Ordinary Linux
`FF_RUMBLE` pulses were felt and stopped before and after that sequence, so the
restore errors did not prevent ordinary rumble in this test. Exact live motor
mode restoration remains unresolved on 9.0.6.8. The generic synthetic pad
accepts restoration. The [firmware-specific mock](../../flydigi/mock/apex6.py)
reproduces the observed refusals when configured for the corresponding
SKU and version. Tests check unacknowledged trigger/grip disable and replay,
claim release and the absence of profile writes or selections.

#### Native engine restoration investigation

##### Pro firmware 9.0.8.6 and xHaptics 5.0.2.12

On December 10, 2026, the Pro (SKU 150) returned success for both runtime
stop commands and error 1 for **each** of the four subsequent replay
commands. The receiver skipped three replies in the first pass. Fresh
connections with separate 650 ms reply windows resolved all three. The
active slot, mapping, lighting, motor block and global settings were unchanged.

| Area-1 payload | Pro reply | Effect in firmware emulation |
|---|---|---|
| `01 02 00` | Success | Clear both trigger overrides and reload the saved Mode 2 bindings |
| `01 12 00` | Success | Clear both grip overrides and reload the saved Mode 1 settings |
| `01 00 02 00 40 06`, `01 01 02 00 40 06` | Error 1 each | Reject Mode 2 as a runtime trigger override |
| `01 10 01 40`, `01 11 01 40` | Error 1 each | Reject Mode 1 as a runtime grip override |

With the captured RAM 6 data, the firmware runtime handler at `0x08012848`
cleared the override flags on Mode 0. The trigger and grip loaders at
`0x08012624` and `0x080125dc` passed the saved entries to `0x080121a8`.
Each replay returned −2 before applying a motor change. The command handler
at `0x08018fb8` maps nonzero results to error 1. This explains why
[RT binding returned](xhaptics.md#rt-binding-during-grip-only-fusion)
despite replay errors.

Flydigi’s 5.0.2.12 session requests restoration after a successful backend
stop for a connected target (RVA `250658`). Offline execution of its stop
and restore routines (`283920`, `288770`) with the captured motor data and
simulated HID I/O matched all 11 OpenFlydigi GPA6 frames byte for byte.
Both send two stops, read the slot once, read four RAM 6 chunks and replay
LT, RT, left grip and right grip in order. Only the five reads wait for
replies, each with a 1,500 ms timeout. OpenFlydigi also verifies the UUID
before cleanup. The comparison covers motor commands and reply waits.
It does not measure Windows USB timing.

##### Earlier 5.0.1.4 and Pro 9.0.6.8 investigation

On 2026-11-07, the native engine and browser paths were compared with the real
controller replies. The native executable is the pinned **xHaptics Engine
5.0.1.4**, SHA-256
`176f4ee36ba66d818d2c785cc7688ff7608d2a3e50b5d87ce20d1cbd49c444a6`.
This investigation did not run an official Windows engine session or establish
that this is the latest downloadable engine.

The engine does attempt restoration after a successful session stop. The stop
path calls the device-manager wrapper at RVA `1f9650` from `1f0267`, which reaches
the driver routine at `222dc0`. The driver reads the active slot and RAM 6,
decodes the motor entries, and replays trigger entries first, then grip entries
when its include-grips flag is set. For the captured baseline the command-53
payloads are:

| Entry | Payload |
|---|---|
| Left trigger | `01 00 02 00 40 06` |
| Right trigger | `01 01 02 00 40 06` |
| Left grip | `01 10 01 40` |
| Right grip | `01 11 01 40` |

All four replay reports match the native reports **byte for byte**, including
framing and checksum. The motor decoder at `22cd00` and post-read replay loop
at `223343` were executed offline with Unicorn, using the captured RAM bytes
and a stubbed HID writer. With successful writes the native routine reports
success without calling either reply-wait helper (`221c00` or `222ca0`). With a
failed write it takes the failure branch at `22356f`. Its writer at `2268d0`
checks Windows `WriteFile` and the byte count, not firmware acceptance. The
separate general motor-setting method at `223ac0` does wait for a reply; that
must not be mistaken for the cleanup implementation. Native stop/disable at
`21e410` likewise uses write results rather than firmware ACKs.

The browser xHaptics page in the 2026-11-07 capture
(`XHapticsPage-C0QVWt0G.js`) delegates runtime control/configuration to the local
engine through `/api/v1/xhaptics`; it contains no separate motor-restore loop.
The browser's direct motor-setting helper (`an`, exported as `T`, in
`vendor-gpa6-core-BPfCX4IE.js`) sends the same area/target/mode format and *does*
reject packet-level errors through its shared command helper. Its ordinary
configuration path is distinct from engine session cleanup. The captured simple
vibration editor uses area 0 for persistent trigger-bound-grip settings, rather
than the engine's area-1 replay. This is not a reason to substitute persistent
configuration writes for runtime cleanup.

A bounded host-access probe on the Apex 6 Pro, firmware 9.0.6.8 over the receiver,
then tested the known replay commands without playing a waveform:

- Both grip mode-1 commands returned packet-level error 1 even without starting
  a stream. The rejection is therefore not specific to exiting our waveform
  session.
- After acknowledged grip disable, the full native trigger-then-grip replay
  returned error 1 for each of the four commands when replies were collected
  individually. Replaying trigger entries first did not fix grip restoration.
- Sending all four replay reports without ACK waits still produced an error-1
  reply. Only one reply was captured for that burst; it cannot establish the
  individual outcome of all four writes or be correlated to a particular target.
- Final grip disable succeeded. The active slot and all four configuration RAM
  blocks were unchanged byte for byte. No profile write, save, or selection was
  used, and the device claim/handle were released.

An independent report, [GitHub issue #2](https://github.com/mkaliaha/openflydigi/issues/2),
records working tone output followed by the same two `0x53 error 1` cleanup
failures on an **Apex 6 Pro Phantom Blade Zero (SKU 152), firmware 9.0.4.1, wired**.
Together with our SKU-150/9.0.6.8 observations, this supports a shared
protocol/firmware compatibility issue rather than a defect unique to one unit;
it does not establish behavior on every Apex 6 variant or firmware.

The engine's unchecked writes explain how its cleanup can report success while
the corresponding firmware commands are refused. No alternative successful
restoration command was recovered. A plausible explanation is that the saved
configuration modes cannot be reapplied through this runtime area on these
firmwares. That remains an inference: error 1's precise meaning, whether any
rejected command has side effects, and whether disable alone restores every
profile-specific motor behavior are unproven. Earlier working ordinary rumble
after cleanup establishes that useful native output survives, not full live-mode
equivalence. Waveform packets already use no ACK waits; suppressing a one-off
cleanup rejection would not establish restoration.

Reproduction evidence is local and ignored under
`work/apex6-grip-restoration-20261107/`: `verify_restore.py`,
`native-restore-verification.json`, `check_native_order.py`,
`hardware-native-order.json`, before/after snapshots, and the issue/comments.
The standalone grip CLI follows the native engine's **grip-only motor lifecycle**.

1. Setup (`21dfd0`) sends command 53 with `01 02 00` (triggers disabled), then
   `01 12 02 40 00` (grip streaming enabled).
2. Stop (`21e410`) sends `01 02 00`, then `01 12 00`. Both setup and stop attempt
   both writes even when the first fails. Neither consumes mode ACKs or sends
   extra neutral/off waveform packets.
3. After successful stop writes, restore (`222dc0`) reads A1 once, then RAM 6
   using A3 requests `00 06 <index> 14` until 64 bytes arrive. Both reads use
   1500 ms timeouts. It validates the slot, RAM ID, total length, chunk index
   and nonempty data. It uses no cached map, read retries or final A1 query.
4. The layout-2 decoder validates all four motor entries before replay. Replay
   writes left trigger, right trigger, left grip, right grip through area 1,
   without ACK waits, stopping at the first failed HID write. A stop-write,
   restore-read or decode failure prevents replay.

`Protocol.grip_stream()` and `restore_motors()` implement this sequence.
The base model skips the linear grip commands during setup, stop and RAM
replay. DualSense sessions select trigger mode 3 during setup and stream
trigger updates in the same 8 ms packet format on both models. Device selection,
exclusive claims, passive disconnect detection and identity checks at
session boundaries belong to the Linux routing layer. The separate explicit `Protocol.mode()` API still checks ACKs
by default, like the native general motor-settings API.

`tests/fixtures/apex6-lifecycle.json` records independent native execution of
10 setup/stop cases, 23 motor decodes and 18 complete restore cases. The restore
routine runs from entry through return with mocked HID writes/reply waits;
its packet builders, RAM decoder, motor decoder and control flow execute from
the pinned binary. Cases include failure at every write/read and shorter RAM
chunks. Tests compare complete frames, order, read timeouts and failure results.
The session regression additionally changes all four motor entries within the
same slot to verify fresh restoration, and checks that stop adds no waveform
packets or identity queries.
`tools/gen-apex6-lifecycle-fixtures` regenerates these facts using the same
optional research harness as the waveform generator, without production codecs
or hardware access. Normal tests require only the committed JSON fixtures.

For game trigger commands, `tools/gen-apex6-game-trigger-fixtures` executes the
pinned engine's `TriggerUpdate` normalizer (RVA 229890), trigger controller
methods (1fd0e0 and 1fd1d0) and motor driver (223ac0). The 36 cases in
`tests/fixtures/apex6-game-triggers.json` cover both sides and the native
500 ms ACK wait. For input bytes `p0…p3`, legacy mode 2 produces mode 4 with
`00 p2 p3 p0`. Legacy mode 3 produces mode 4 with `01 p2 n n`, where
`n = max(1, p1)`. Legacy modes 0, 1, 4 and 5 clear the addressed trigger.
The wire prefix is `53`, runtime area 1, and target 0 (left) or 1 (right).
A both-sides update issues two reports in left-to-right order.

Cleanup reports success once the stop and replay writes finish. It checks for
read and transport failures, and sends lifecycle mode writes without waiting
for ACKs. The 9.0.8.6 findings above explain the replay errors on that build.
Cleanup uses the current motor mapping without changing the profile.

The shorter cleanup also exposed a repeat-read timing edge on the receiver.
During immediate same-handle restart, the two identity requests were about
102 ms apart, but the first reply arrived about 13 ms after its write. The
second request, only about 89 ms after that reply, went unanswered. The existing
100 ms duplicate-command pacing now measures from a matching reply when one was
received, or from the write for commands sent without waiting. Waveforms and
legacy commands retain their previous timing. A regression injects receiver
reply latency to check this boundary.

After the complete lifecycle change, a silent real-controller CLI tone run
exited 0, and two consecutive sessions on the same handle started and stopped
successfully over the receiver. Captured setup mode reports and the complete
stop/read/replay sequence matched the native fixtures byte for byte, with the
same ACK-wait policy and read timeouts. All four configuration RAM blocks and
the active slot matched the fresh baseline; claims and handles were released.
These checks used neutral output and do not add a physical rumble or
profile-haptics acceptance claim. Results and snapshots are in
`work/apex6-grip-restoration-20261107/native-lifecycle/`; earlier diagnostics
remain alongside them. Regression logs are under
`work/apex6-grip-restoration-20261107/native-lifecycle-regression/`.

#### Other acceptance observations

During guided acceptance testing, two reads went unanswered around profile
changes. General configuration RAM queries/chunks retry unanswered A3 requests
up to three attempts (the native motor-restore reader above does not retry),
while retaining echo, fingerprint and CRC checks. Profile selection retries
only its A1 verification read, never A2. Malformed or refused replies are not
retried. Fake-pad tests cover recovery and bounded failure.

Physical input checks confirmed A-to-B on both receiver and direct USB, then
A-to-X after an explicit A7 save and profile switches, and A-to-A after removing
the override and saving. All three presses and releases in each phase arrived
with the expected Linux button code. Original mapping and timing bytes were
restored. Direct-USB stick sweeps produced 255 distinct values per axis and
256-unit steps at 8-bit precision, versus thousands of values at 12 bits.
All supported report-rate values were accepted and read back correctly. This
satisfies the agreed acceptance criterion for exposing the setting; it is not
a blocker for settings support. The 125 Hz setting did not change the observed
approximately 1 ms evdev intervals in that run. What the firmware controls with
this field remains undetermined: radio-link cadence and battery savings are
unverified hypotheses. Separate power-cycle persistence of a changed report
rate was not tested.

All six lighting modes were checked visually: solid red/green/blue, off, blue
breathing, red/blue gradient, streaming rainbow and default (visually the same
rainbow as streaming). Brightness 5 to 70 visibly increased intensity. Holding
breathing speed 5 produced an approximately 8–10 second rise from dark to bright;
speed 95 took about one second. With vibration response off, ordinary rumble left
solid blue steady. With it on, the user saw a brief brightness increase, without
the motor-dependent spatial response or dimming they recalled from Apex 5.
This establishes a visible response, not the complete lighting algorithm.

The final audit compared mapping, lighting and motor blocks in all four profiles
with their pre-test backups, then returned to profile 1. All matched. The active
profile and global block also matched the original snapshot byte for byte.

Regression tests check that GPA6 editors refuse Apex 5 and that legacy
transport pacing is unchanged.
An Apex 5 was not physically attached during this session; its preservation
claim is based on the existing software regressions, not a new hardware run.

## Action zones

[Zone layout](../protocol/gpa6.md#trigger-and-stick-action-zone-editor)

Seven bounded cases on SKU 150 / firmware 9.0.6.8 passed exact write/read-back:
four-zone left/right triggers, eight-direction left stick, 4-way right stick,
overlapping 4-way left stick, an eight-to-one stick-zone shrink retaining unused
slots, and trigger/stick zones in layer 1 with M1 as its hold binding. Each case
restored all four original RAM blocks and the original profile. No physical
zone-effect claim follows from this storage test alone. Evidence and verified
restoration snapshots: `work/apex6-zones-20261107/readback/`.

### Guided physical zone acceptance

The subsequent guided round used held configurations, full-UUID-bound HID and
evdev discovery, a fresh baseline and byte-exact restoration after every phase.
The controller was SKU 150 / firmware 9.0.6.8 on the receiver. Native gamepad
targets were exercised; normal analog axes continued reporting alongside them.

| Check | Observed result |
|---|---|
| Both trigger travel ranges | Three sweeps each: left B→X→B, right A→Y→A, then no action near rest. Both analog triggers still produced all 256 values. |
| Left stick 4-way | Cardinal up/down/left/right produced A/B/X/Y; diagonal movement selected one cardinal action at a time. |
| Left stick overlapping 4-way | Upper-right A+Y, lower-right B+Y, lower-left B+X, upper-left A+X; each pair pressed/released together. |
| Left stick 8-way | Stable cardinal and diagonal positions matched all eight assigned directions. Two brief mixed-action frames appeared during movement between directions, so this is not a strict mutual-exclusion guarantee during transitions. |
| Right stick radius ranges | Three rightward sweeps through 64–159 and 160–255 produced B→X→B and then no action near centre. Analog stick output remained active. |
| Isolated Shift-zone controls | Separate trigger and stick follow-ups produced no action before Shift, B or X during Shift, and no action after Shift. |
| Combined Shift release inside zones | B and X released together when M1 was released while LT remained 255 and RX remained 32767. A subsequent unshifted movement produced neither action. |

Configured trigger boundaries were 64/159 and 160/255. Captured transitions
occurred around analog values 69 and 165 while squeezing, and 153–154 and 58
while releasing. This is consistent with firmware hysteresis, but does not
establish an exact rule or calibrated physical cutoffs. The editor keeps the
native encoded endpoints; no compensation or response-curve adjustment was added.

The first combined Shift phase contained an unexpected late X event. The user
later noted that they may have misunderstood that step's instructions; this is
a possible explanation, not an established cause. It did not recur in either
isolated follow-up or the final controlled combined check, including release of
M1 while both controls remained
inside their zones. Retain the original capture rather than labelling that first
phase an unqualified pass. The follow-ups added a simple-Y action to M1 in layer
0 as an observation aid; it pulsed for about 1 ms on layer entry and did not
continuously indicate the physical M1 hold. No firmware workaround was added.

All nine captured phases across three sessions restored the original profile 1
and all four RAM blocks byte for byte. Each session exited 0 and released its
HID claim and evdev reader. The physical scope is selected ranges, direction
modes and layer-1 activation using gamepad targets; other target effects, exact
angular boundaries, arbitrary overlaps and all layer combinations remain outside
this round. Raw logs, snapshots and computed checks are under
`work/apex6-zones-20261107/physical/`, `physical-shift-followup/` and
`physical-combined-followup/`; the combined result is `physical-results.json`.

## Profile and motor state in Pro 9.0.8.6 replay

[Firmware replay](../../tools/firmware_acceptance/gpa6_profiles.py) uses
captured active RAM, synthetic inactive profiles and simulated board
and storage services for SKU 150.

| Operation | Firmware behavior |
|---|---|
| Select a slot with A2 | A2 echoes the destination. A1 and A3 report the outgoing slot until task `0x0801c7c8` flushes that slot and activates the destination. The [queued A1 status](../protocol/gpa6.md#profile-selection-and-storage) names the active slot. |
| Begin A4 in slot 0 and commit in slot 1 | Commit writes slot 1 and identifies it in the reply. |
| Send A7 for slot 0 while slot 1 is active | The command succeeds. Save task `0x0801d600` stores slot 1. |
| Edit mapping, lighting or globals without A2 or A7 | Storage after 10,000 calls to `0x0801c7c8`. Globals have a separate record. |
| Edit a persistent trigger record without A2 or A7 | Storage after 30,000 calls to the same task. |
| Request A7 with pending changes | The next save task pass stores the same bytes as the delayed write. A7 after the countdown generates no additional storage calls. |

Task counts measure emulated iterations. Physical flash latency is unknown.

The [mock](../../flydigi/mock/apex6.py) normally advances queued work after
dispatch. Set `auto_advance=False` to inspect the gap before `run_tasks()`.
In this mode A4 edits stay in RAM until a switch or Save runs. The mock
does not simulate elapsed time.

During area-1 streaming, A3 returned the profile's motor records in RAM 6
bytes 0–31 and the live overrides in bytes 32–63. Switching profiles changed
the first half and preserved the overrides. Mode 0 cleared only the addressed
overrides. This measures controller state, independent of actuator output.

## Turbo button shortcuts on Pro firmware 9.0.8.6

The [Pro manual, page 7](https://device.report/m/9af0916447f54754447a2d679c3cc96052ce52c50e51d398bcb6a2aaf696d3b6.pdf#page=7)
lists rapid fire. [Web Space Station](https://space_station.flydigi.com/)
also describes assigning one button or stick direction to an extra button.
We checked B and M1 over the receiver with an XMUL 1.9 profile, no overrides
and no macros. The pad advertised mapping protocol 110.

With local mapping off, Turbo + B left all four RAM blocks unchanged.
Enabling A0 field 23 changed only byte 42 of global RAM. Each shortcut below
produced a single `simple` action on the affected button in the base layer.

| Shortcut | Stored target | Physical result |
|---|---|---|
| Turbo + B | `turbo_gamepad`, B, interval 5 | 32 presses during the hold, median 50 ms down and 50 ms up, 9.99 Hz |
| Turbo + B again | `btn_gamepad`, B | One press lasting 2051 ms |
| Hold M1 first, add Turbo then A and hold all three | `btn_gamepad`, A | Holding M1 sent one A press lasting 1950 ms |
| Hold M1 + Turbo alone | `btn_gamepad`, M1 | Cleared the A assignment on read-back |

An earlier three-button attempt after other shortcuts produced a
`turbo_gamepad` target for A instead. Both M1 taps sent two A pulses each.
The clean-profile test began with M1 held first. The effect of press order
versus the previous mapping remains unresolved.

Two A–B attempts left M1 mapped to itself and the macro count at zero.
One kept M1 and Turbo down through the inputs. The other started from the
original profile, released both buttons after the vibration, tapped A then B
and pressed Turbo to finish. Only the manual A and B events reached evdev.
The final mapping matched the M1 clear operation byte for byte.
Use the [app recorder](../guides/apex6.md#macros) for sequences.

All observed actions remained editable after reload. Each restoration
matched the original slot, global settings, mapping, lighting, motors and
checksums. Evidence is under ignored `work/issue10-apex6pro-20261212/`.
The base Apex 6 and stick direction shortcuts remain untested.

## Macro playback

[Macro format](../protocol/gpa6.md#macro-editor)

Eight storage cases passed on Apex 6 Pro SKU 150, firmware 9.0.6.8:
all four playback modes with an M4 binding, step/name edits, a layer containing
ten definitions with one 32-step body, deletion with binding/zone cleanup, and
typed target bodies. Every case verified the full candidate and then restored
the original slot and all four RAM blocks exactly. Evidence is in ignored
`work/apex6-macros-20261108/readback/`. Storage verification is distinct from
the subsequent guided playback checks below.

### Guided macro playback acceptance

Six held-state phases completed on the same Pro 9.0.6.8. The user performed
the requested presses while a reader captured evdev events from the gamepad
under the selected HID USB root. Each configuration remained active until the
user reported completion. No host synthesized the tested input events.

| Phase | Recorded behavior |
|---|---|
| Press once | A 100-ms press, a 400-ms gap and B 100-ms press, once per M4 press. A tap and a roughly two-second hold each produced one sequence. |
| Immediate-stop loop | Three complete A/B cycles at approximately 900-ms start intervals (600-ms sequence plus 300-ms repeat interval). A subsequent quick tap produced A but cancelled the later B step on release. |
| Finish-current-sequence loop | Repeated A/B cycles at approximately 900 ms. The subsequent quick tap still completed the whole A/B sequence after release. |
| Press hold | X followed by Y about 5 ms later; both stayed down until M4 release. Two holds ended with simultaneous releases and no stuck keys. |
| Shift-layer analog macro | M4 alone produced B before/after the Shift test. With M1 holding layer 1, M4 produced LT 255 for 250 ms, then right-stick X 32512 for 250 ms, returning to zero. The user left sticks/triggers untouched. |
| Delete with another action retained | Removing the macro left M4's unrelated simple Y action. Two taps produced only Y press/release events, with no A macro output. |

Every phase restored the same original active slot and all four RAM blocks
exactly. Both sessions' fresh baselines and final cleanup snapshots also match.
The first recorder exited after detecting an **idle** SYN_DROPPED following
the third phase's completed restoration; all three captured phases and cleanup
were already verified. The local harness now drains/resynchronizes idle events
after slow configuration operations, while still treating an active-phase
overrun as invalid evidence. Only the remaining three phases were run in the
second session, which exited 0. No production input-reader change was needed.

Raw events, applied/restored snapshots and user confirmations are under
`work/apex6-macros-20261108/physical/` and `physical-2/`; the aggregate is
`physical-results.json`. These checks establish selected gamepad playback on
this unit, not exhaustive keyboard/mouse/consumer behavior, every binding or
firmware variant. No process, held output or temporary setting remains active.

## Response curves

[Response format](../protocol/gpa6.md#stick-and-trigger-response-editor)

On 2026-11-07, four cases passed write/read-back on the connected Apex 6 Pro
(UUID `1420c56eaa1e00000000043401000000`, firmware 9.0.6.8):

| Case | Requested response |
|---|---|
| Left stick | 20% center, 10% edge, circular output, invert Y |
| Right stick | Start (13,7), end (231,247), midpoints (63,88)/(171,199), rectangular output, invert X |
| Left trigger | Linear travel window 30–200 |
| Right trigger | Start (5,0), end (220,255), midpoints (50,180)/(140,220) |

Every candidate matched its exact bytes read back from RAM. After each case,
the original mapping bytes were rewritten with explicit save, and a complete
snapshot verified all four RAM blocks and the active slot against the fresh
backup. No profile switching was used as restoration. Those checks establish
configuration acceptance; subsequent physical checks are recorded below.
Ignored evidence is in `work/apex6-response-20261107/`, including
`initial.json`, per-case snapshots and restoration snapshots, `final.json`,
`results.json` and the bounded test script. Initial discovery in the restricted
environment hid `/dev/hidraw*`; host discovery correctly found the awake pad.

### Guided physical response acceptance

Later on 2026-11-07, the user exercised the same Pro while input was recorded
from its evdev gamepad, resolved under the selected UUID's HID USB root. The
device reported connection mode 1 (`dongle`); the input node was named
`Generic X-Box pad`, demonstrating why the input name alone is not a transport
label. Each phase remained active until the user confirmed completion. All
changes targeted the left side, with the right side retained as a reference.

The unchanged baseline reached -32768..32767 on both stick axes and 0..255 on
both triggers. Maximum diagonal radii were 1.145 left and 1.147 right, with
rectangular output configured. Seven changed-state checks passed:

| Check | Observed physical input |
|---|---|
| Invert X and Y | Both sticks were pushed upper-right. All substantial left-stick diagonal samples were negative-X/positive-Y (2,571); all right-stick samples were positive-X/negative-Y (1,827). |
| Output endpoint capped at 128 | Left stick peaks fell to roughly ±16,384; left trigger maximum was 128. Right stick retained ±32,768 and right trigger 255. |
| Custom midpoints (127,0), (128,255) | Left trigger reported only 0 and 255, against 253 distinct right-trigger values. Left stick had 1,704 near-full-output samples out of 1,728 above the 2% noise floor, with only 24 samples in the intervening range during slow center-to-edge sweeps. |
| Circular output | Left maximum diagonal radius fell to 1.001 while right remained 1.141. Both sticks still reached full horizontal/vertical output. |
| 90% inner deadzone | Left output was silent for 2,657 frames while the reference stick moved between 10% and 70% output during the instructed partial sweeps; left output reached full at the edge. |
| 90% outer deadzone | Left output exceeded 95% in 3,667 frames where the reference was between 10% and 50% during short physical movements. |
| Trigger window 0–16 | Left trigger produced 17 distinct values through slow full sweeps, against all 256 on the right; both reached 255. |

These establish physical effects for the tested configurations. They do not
calibrate an exact percentage of physical travel, exhaust all curve shapes,
or establish the firmware's interpolation formula. Right-side edits had already
passed separate byte-exact write/read-back checks; these physical tests used
the right side as the control.

After every phase, the original mapping bytes were restored with explicit save
where an edit had been applied. Complete snapshots matched all four RAM blocks
and active profile 1 against the fresh backup. The session exited successfully,
released its claim and closed the input reader; final cleanup independently
verified the same state. No changed configuration was left active.

Ignored evidence is in `work/apex6-response-physical-20261107/`: `session.py`,
`input.json`, `initial.json`, per-phase applied/restored snapshots, raw input
frame logs and summaries, `results.json`, `final.json` and `last-cleanup.json`.

## Two-pad desktop acceptance

[Desktop routing](../development/apex6.md#desktop-routing)

On 2026-11-30, the production QML window at `1c2e40e` drove an Apex 5
(SKU 128, firmware 7.0.4.5) and an Apex 6 Pro (SKU 150, firmware 9.0.6.8).
Both started on receivers with Profile 1 active. The Pro also ran over direct USB.

- **Selection and relaunch.** The Devices page switched both ways. With the Apex 5 saved in the test preferences, a fresh window opened its verified UUID in either enumeration order. When the Apex 5 took the Pro's old HID node, selecting the Pro opened its new node.
- **Reconnect and Reload.** Unplugging the selected Pro's receiver released the handle and left the Apex 5 unselected. The Pro returned over direct USB with the same UUID. Its unsent Buttons edit survived. Reload discarded the draft and returned the original mapping, lighting and motor bytes.
- **Lighting Apply and Save.** Applying zero brightness on the Lighting page visibly darkened only the selected controller in each direction. Read-back confirmed the edits and the other pad's original settings. Both original brightness values were restored (Apex 5 at 20, Pro at 25). The Pro acknowledged explicit Save on the restored profile. Both passed a clean Reload.
- **Physical slot change during refresh.** The test held the worker after the status read reported Profile 1. The operator selected Profile 2 in the Pro's onboard menu. The first queued profile read loaded Profile 2 and its bytes matched the pad. The Controller page returned the Pro to Profile 1. Its global, lighting, mapping and motor bytes and all four slot checksums matched the baseline.

This session covers the desktop actions above on the measured pair. The base
Apex 6, physical writes through the other Pro editors and multi-pad daemon
routing still have separate validation requirements.

## Motor feedback

[Vibration and scenes](../development/apex6.md#gpa6-vibration-and-trigger-scenes)

Hardware on Pro SKU 150 / firmware 9.0.6.8 verified **14 vibration cases** and
**17 scene/transition cases**, including all twelve presets, both sides,
travel/frequency adjustment, normal mode and scene-to-vibration switching.
Every case restored the original active profile and all four RAM blocks.
After the third vibration strength case, a read-only command-1 status query
timed out during the final snapshot after restoration. A separate fresh
snapshot confirmed exact restoration; only the remaining cases were resumed,
with bounded read-only retries. Evidence is under
`work/apex6-haptics-20261107/`. Storage checks are distinct from the subsequent
guided physical acceptance below. The desktop Vibration and Triggers pages
now expose the feedback and scene settings.

### Guided feedback acceptance

The held-state checks on the same Pro completed with these observations:

| Check | Physical observation |
|---|---|
| Grip vibration | Low output worked; maximum output with the final test loop was steady and stopped on release |
| Left trigger binding | Worked when the left trigger was pulled; also passed after switching from Pistol |
| Right trigger binding, independent A gate | Feedback started with right-trigger movement and faded after right release while A kept requesting rumble |
| Pistol travel 1 versus 3 | Brief early kick versus a clearly later kick; other motors quiet |
| Rifle frequency 1 versus 3 | Repeated while held, level 3 clearly faster, stopped on release; other motors quiet |
| Sword on both triggers | Both worked separately and together |
| Sword to Normal | Both triggers quiet; no scene feedback remained |
| Pistol to vibration binding | Vibration worked without the Pistol kick, stopped on A release; other motors quiet |

The maximum grip setting read back as level 5 with endpoint 255 on both sides
and full ordinary-rumble magnitude. The user found it milder than expected.
No calibrated force comparison with rotary motors, clear perceptual low/high
delta, exact trigger thresholds or physical check of every scene is claimed.
All twelve scene presets have the separate storage coverage described above.

Two test-path problems were fixed during acceptance. First, periodic HID status
reads disturbed active rumble. A long effect without those reads was steady;
the same effect with polling reintroduced rearming. The original fix moved
status queries between holds. A separate 50-ms input/output
worker refreshes the vendor's 150-ms effect without blocking release on HID
reads. The final maximum-grip run was steady over 191 refreshes, maximum gap
50.23 ms, with zero HID queries during output. The current test also omits
idle queries. Restart it after changing settings or profiles.

Second, traces caught nine evdev `SYN_DROPPED` events. The reader now discards
invalid queued events and refreshes axes/buttons from kernel state, following
the [Linux input protocol](https://docs.kernel.org/input/event-codes.html).
EOF reports device loss instead of retaining held values. Regression tests
cover recovery, idle-only status checks, right-only refresh, either/both-trigger
transitions, release and worker errors.
A later trace captured successful resyncs and matched every start with a stop.
The initial reported release issue is retained in the raw evidence; event loss
was confirmed, but was not conclusively established as that symptom's cause.

**Feedback depends on movement of the bound trigger.** Pressing the right
trigger produced ordinary rumble but left the untouched left trigger quiet.
Pressing the left trigger activated its feedback. Continuous refresh gave
the same result. A diagnostic test used A to keep rumble active independently
of trigger movement. With only the right trigger bound,
feedback started on the right pull and faded after its release while A stayed
held. The trace recorded 98 full-strength requests, maximum gap 50.27 ms, both
pulled/released right positions under the A hold, and no active-output HID reads.
This supports native movement-dependent feedback; it does not establish exact
pressure/position sensing, decay timing or a power-saving motivation. No firmware
workaround or extra saved configuration control was introduced. A is only the
diagnostic harness gate; the production test retains the web's trigger gate.

All 22 phases across 11 physical sessions restored the original profile and
all four RAM blocks byte for byte. The diagnostics stopped all output on exit.
Evidence is in `work/apex6-haptics-20261107/physical-results.json`, with full
traces and per-phase snapshots under `physical-button-gate/` and the earlier
`physical*` directories. Keep failed/ambiguous observations as recorded instead
of treating every diagnostic phase as a pass.

## Trigger routing on Pro firmware 9.0.8.6

On December 10, 2026, tests on an Apex 6 Pro distinguished two runtime
paths. Mode 3 shares waveform samples across held triggers. Mode 4 arms
separate presets, but changes the trigger values reported through XInput.
Both options are available on the base Apex 6. Only the Pro was tested
physically. [Relay settings](../guides/gaming.md#apex-6-and-apex-6-pro-virtual-dualsense) · [Packet reference](../protocol/waveforms.md#independent-trigger-presets)

### Waveform routing

With both triggers held, the operator felt equally strong vibration on LT
and RT during a steady left-only tone. Explicitly clearing RT and using
the engine’s `00 40` setup gave the same result. An earlier light-hold
test had suggested isolation. Testing both triggers under load exposed the
shared output.

Offline execution of the Pro’s `0x57` handler at `0x08018e58` explained the
result. With trigger samples enabled, selectors 0, 1 and 2 all reached the
renderer as 2, with both trigger paths enabled. This held for trigger-only
and combined grip packets. The renderer still gates output by travel.
The two grip columns retained separate values. A shared stream therefore
does not establish that the trigger motors are physically tied together.

### Independent effects and analog travel

The [Deathloop blocks](../development/apex6.md#deathloop-trigger-waveform-capture)
produced the following four-byte parameters in the independent relay.
During three test pulls the operator could still feel the light LT cue
while RT played its stronger effect.

| Game cue | Mode 4 parameters | Relay interpretation |
|---|---|---|
| LT aim | `00 20 55 20` | Loop at 85 Hz, strength 32, threshold 32 |
| RT break | `01 0c 01 4d` | One-shot, strength 12, threshold 77 |
| RT recoil | `00 78 17 20` | Loop at 23 Hz, strength 120, threshold 32 |

The trigger conversion at `0x08015b94` can turn partial travel into a
full press. The operator-report builder at `0x08017bec` can read travel
before that conversion. In a checksummed, unwrapped `0xef` frame, byte 15
is LT and byte 16 is RT. When byte 30 has bit `0x08` set, the report uses
mapped values and cannot supply independent raw travel.

A separate slow squeeze and release of each trigger with both presets armed
produced 1,293 valid unmapped reports. XInput returned only 0 and 255 on
each side. The vendor stream spanned 0–255 with 193 distinct LT values and
197 RT values. The longest observed gap was 23.1 ms. The test restored the
motion route and verified the original motor RAM and configuration.
Offline playback of those samples through the virtual DualSense encoder
preserved all recorded values and the corresponding L2/R2 button states.

### Command timing and live results

In xHaptics Engine 5.0.2.12 the UDP handler (RVA `2918a0`) keeps the last
action for each side in a batch. The listener (`26db50`) dispatches that
batch to `26d390`, which calls the controller setter (`25e0c0`) for each
active side. Version 5.0.1.4 follows the same pattern at `20cb60` and
`1fd0e0`. No comparison with the previous batch was found in that dispatch
path. This is the game-mod route. The [Forza telemetry path](../protocol/waveforms.md#recovered-real-time-packet)
uses Mode 3. The relay additionally suppresses unchanged translated presets.

The standalone test allowed at least 125 ms between acknowledged writes.
The Pro firmware handler at `0x08018fb8` produced valid success replies
for eight consecutive commands in emulation. That test omitted USB and
receiver timing. It cannot establish the minimum safe interval on hardware.

During a masked Deathloop session with independent mode fixed for the run,
the first RT arm and clear each needed a retry. At the observed checkpoint,
all six retries had received replies, no writes remained unconfirmed, raw
travel was available and the pad had stayed connected. The operator reported
improved feedback. The relay also counted 23,040 dropped PCM bytes, so this
was not a lossless grip-audio run.

A later Cyberpunk 2077 USB capture on the Pro showed 55 replies to 77
runtime preset writes including retries. All 22 missing replies followed
a different preset command by 15.4–31.9 ms. Receiver firmware 0.5.0.9
compares the 32-byte reply at `0x5080` and skips USB queuing at `0x0bba`
for a match. Its timer at `0x4e68` expires the comparison after 100 ticks
(about 100 ms at 1 kHz). Both sides return the same success report.
The pad radio (1.0.6.3) separately filters identical requests at `0x5a68`
for 30 ticks.

Offline replay through the receiver, radio and 9.0.8.6 main firmware
reproduced all 55 replies and 22 omissions. The main firmware applied all
77 requests in the simulated lossless link. USB alone cannot confirm
individual radio deliveries during play.

The relay now skips ACK waits and retries for independent presets and
clears. In a follow-up Cyberpunk 2077 test on the Pro, the player reported
that independent feedback felt fine, including with the Copperhead.
[Trigger timing](../development/apex6.md#trigger-feedback) · [Status counters](../development/dualsense.md#reconnection-behavior-and-status-counters)

## Earlier mode-4 trigger experiments on the Pro

[Current trigger routing](../development/apex6.md#trigger-feedback)

The previous relay joined the desktop Apex 5 decoder to the xHaptics
game-mod `TriggerUpdate` handler. It sent
legacy modes 2 and 3 as volatile mode-4 commands and cleared resistance.
Fixture execution verified the target, parameters and ACK timeout.
The physical Deathloop and isolated-release measurements below concern
that earlier path. [Conversion](../../flydigi/ds5_trigger.py) · [Game-trigger fixtures](../../tests/fixtures/apex6-game-triggers.json)

On November 30, 2026 the feature probe identified an
Apex 6 Pro (SKU 150). Trying the stored scene-table format in runtime area 1,
mode 1 returned device error 1 twice. The experiment made no profile writes.
The first mode-4 samples used arbitrary parameters to check the wire format.
The operator felt a weak left kick with `00 59 7b 25` and felt nothing on the
right with `01 59 3f 3f`.

The 15-second USB output callback test used the Fallout 4 F4SE mod's
`Automatic` right-trigger preset. Its legacy mode 2 parameters
`[0, 1, 255, 10]` convert to `00 ff 0a 00`. A DualSense simple vibration
report (`0x06`) producing those same four bytes was applied to each side.
The second back-to-back command missed its ACK. With 100 ms between commands,
both starts and both clears received ACKs, and the operator felt both triggers.
Both travel readings stayed at 255 throughout the test, so the activation
threshold remains unmeasured. Motor RAM and configuration fingerprints matched
before and after.

During a Deathloop run with the mode-4 relay, the game sent active trigger effects.
The operator reported continued firing after releasing R2 following an
in-game weapon jam and reload. A follow-up trace recorded 13 physical R2
releases. On all 13, the virtual DualSense reported both zero analog travel
and a released R2 button within approximately 4 ms of the observed physical
release. The trace did not measure the game's firing state, so the cause
of the continued firing remains unconfirmed.

On Proton Hotfix, a light Apex R2 input peaked at 92/255 and returned to
zero in 56 ms in a separate Windows HID reader in the game's Wine session.
During the reported recurrence the physical Apex input jumped directly to
255 and stayed there for 3.10 s. L2 returned to zero 2.27 s before R2.
Both the virtual USB reports and the Windows reader followed the physical
R2 hold. Pausing and resuming stopped firing until the next R2 touch.

A physical wired DualSense on a separate USB port fired exactly one shot
in the same game. During slow squeezes its L2 and R2 button bits each
turned on at 1/255 and cleared at zero. The relay previously set those bits
at 31/255. It now derives each bit from its corresponding analog report byte.
The digital threshold difference cannot account for a physical reading
held at 255. The cause of that Apex reading remains open.

A repeat capture on the Pro traced the physical USB XInput endpoint,
the vendor command and reply endpoints, and the virtual DualSense. The
operator estimated a tap of at most half a second. The first full R2
report arrived 1.070 s after the relay sent right-trigger mode 4 with
parameters `01 0c 01 01`. The relay sent the next mode-4 effect,
`00 78 17 00`, 39 ms *after* that first full report. Across 1.831 s,
255 physical input packets reported R2 at 255. The controller continued
reporting full R2 while the Pause button went down and up. The first
zero arrived 8.3 ms after the relay sent the right-trigger clear and
2.0 ms after its ACK. All four motor commands received successful replies
within 5.8–8.1 ms. These timings establish the order of events. The
capture does not measure the physical trigger position or establish which
effect, if either, prolonged the full-scale reporting.

Offline execution of the pinned xHaptics routines reproduced both
captured mode-4 packets and their checksums. Flydigi's game-effect
driver also waits for a `0x53` response, with a 500 ms deadline.
Space Station 4.2.2.3 marks Apex 5 and Apex 6 as force-trigger capable.
Its DS-mode input handler takes analog travel and separate button bits
from Flydigi's vendor origin report. The relay used XInput travel during
that capture. The [later raw travel test](#independent-effects-and-analog-travel)
used revised thresholds and measured both input paths together.

The same Deathloop comparison on the Apex 5 (firmware 7.0.4.5) fired
normally. Its physical USB capture recorded the right-trigger legacy mode 3
parameters `46 00 0c 00 00`, mode 2 parameters `00 01 78 17 00`, and a
clear. Feeding those recorded commands into the pinned xHaptics executable
offline reproduced all three full Apex 6 Pro packets, including checksums.
During the Apex 5 firing effect, physical R2 fell through 250, 220, 183,
147, 101, 53, 1 and 0. Release preceded the next right-trigger command by
24 ms. On the Pro, 61 physical packets still reported zero after arming
the first effect. The first full-scale reading came 1.064 s after its ACK.

In a separate test, the Pro received each of those right-trigger mode-4
commands by itself. USB capture verified the full command and successful
ACK. The operator tapped R2, took their finger off and clicked the left
stick to mark release. For both commands, physical XInput R2 was 255 at
the marker and stayed at 255 for the next two seconds until the test
cleared the effect. R2 returned to zero 6.6 ms after the clear for
`01 0c 01 01` and 7.6 ms after the clear for `00 78 17 00`. The operator
felt no effect in the first trial. After the final clear, two pulls
produced 122 and 178 distinct nonzero R2 values and returned to zero
without another motor command. This establishes the behavior for the two
Deathloop effects tested on this Pro.
