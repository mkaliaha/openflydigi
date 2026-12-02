# Apex 6 / Apex 6 Pro and xHaptics

Initial research: 2026-09-22. **Hardware update: 2026-11-07, Apex 6 Pro over receiver
and direct USB, firmware 9.0.6.8.** Identity, snapshots, global setting writes,
lighting, physical button remapping, quick profile switching, stick precision
and XInput Home are verified on that unit.
The CLI and desktop app edit settings and profiles. Desktop editors cover
button and Shift mappings, response curves and zones, macros, gyro, grip and
trigger feedback, scenes and lighting. The desktop also supports profile backups, the offline library and wired screen uploads. [Desktop editor coverage](../gui/README.md#apex-6-routing)
Left/right/stereo grip output stopped correctly, but mode-1 restoration was
refused. Ordinary game rumble still worked afterward. On this Pro the USB/IP relay
delivered grip audio, HID grip rumble, trigger waveforms and gyro in-game.
Physical playback on the base Apex 6 remains open.
[Game results by model](findings-games.md#dualsense-mode)

The experimental USB DualSense relay renders effects into the trigger
waveform channel on both models. The Pro's linear grips receive
stereo waveforms. The base model's rotary grips use Linux force feedback.
[USB DualSense integration](#implemented-usb-dualsense-integration)

## Desktop foundation (2026-11-08)

`gui/apex6.py` adapts the native backend to the existing worker/model graph.
It reuses global-field verification, complete profile packages and guarded
lighting edits; it introduces no new wire protocol. `identity.SUPPORTED` remains
`k5`/`f5`, and legacy worker operations reject a GPA6 handle before sending any
legacy command. Native mutations are not replayed by the legacy reconnect loop.

The existing Controller page selects the four resident slots and explicitly
saves an unchanged, freshly checked profile package. It does not pretend that
package names are on-device profile names. Rename, reset, Switch copy and
file/library actions remain hidden until their native workflows are implemented.
The Device page exposes sleep, quick-switch, stick centre auto-adjust, local
mapping/Turbo, 8–12-bit resolution, 125/250/500/1000 Hz stored report rate,
XInput Home and third-party permission. Legacy-only debounce/sensitivity/display
controls are hidden. Settings use verified native read-back, with failed writes
restoring the model's optimistic controls.

Lighting reuses the page, sliders and colour list with native Off, Solid,
Breathing, Gradient, Streaming and Default modes, 0–100 brightness/speed,
up to eight colours where supported, and the vibration-response flag. Loads
retain exact original bytes until an edit. Writes carry the full UUID, slot and
previous blob; a changed slot, UUID or lighting block refuses the write. A late
acknowledgement confirms only the submitted bytes, preserving newer edits.
Applying may persist without A7, which both native footers explain.

Reconnect reads follow the actual active slot without reselecting a cached one.
Unsent lighting edits are retained; an active-slot mismatch disables Apply.
Explicit Reload discards those edits. Selecting another device clears caches,
settings and pending profile reads; returning to Apex 5 restores its pages and
protocol. Native selection does not redirect the legacy daemon preference.

`tests/test_apex6_gui.py` covers these flows and failure cases against the native
fake controller. The shell suite checks sidebar gating and protocol switching;
`tests/qml/tst_apex6.qml` exercises all three pages and fails on QML warnings.
Later suites cover the native profile editors. [Desktop test inventory](../gui/README.md#tests)

### Two-pad desktop acceptance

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

## Restorable profile packages and library

`flydigi/gpa6_backup.py` carries mapping RAM 5, lighting RAM 4 and motor RAM 6 in
one lossless `ProfileConfig`. It reuses `MappingConfig`, `MotorConfig`, the
snapshot consistency checks, atomic no-overwrite JSON publication and the
existing A4/area-0 write paths. `pack_config`/`unpack_config`, `read_config`/
`write_config`, `cfg_id` and `copy()` follow the existing profile interface
conventions. It does not extend the legacy configuration allowlist or change
Apex 5/Vader wire paths. GUI wiring remains separate.

The versioned `openflydigi.apex6.profile.v1` JSON package includes a local name,
source SKU/UUID/slot, firmware/format/capability metadata, and exact raw bytes
with per-block lengths and SHA-256 checksums. Import validates the complete
bounded file, rejects duplicate JSON keys, checks the XMUL/LGHT structures and
motor layout, and preserves unknown mapping sections and reserved bytes. These
checks detect corruption; they are not a signature or a firmware compatibility
guarantee. The format is OpenFlydigi-specific. Vendor browser JSON exports,
legacy binary backups and diagnostic `snapshot.v1` files are not accepted.

The inspected vendor local-profile workflow stores mapping/lighting in named
local entries, supports import/export, captures a destination backup and
compensates failed writes. Its source is retained in the pinned web router
captures. Our packages additionally retain motor RAM so saved trigger scenes
and bindings are not silently omitted. No new wire codec is introduced here.
Global settings, all-slot flash images, screen assets and the browser's separate
remembered gyro curves are outside this profile package.

`Library` provides list/get/add/import/export/remove with opaque random entry
IDs and immutable named files. Invalid entries are listed with an error without
hiding the others. The default directory is
`$XDG_DATA_HOME/openflydigi/apex6/profiles`, falling back to `~/.local/share`.
CLI `backup FILE`, `restore FILE` and `library` expose the backend. Offline
operations need no device. Exports never replace an existing file. Every CLI
restore that changes a profile publishes a fresh recovery entry before the
first hardware mutation; failed publication prevents the write. The path is
printed immediately, including on a later failure. Backend callers can provide
the same persistence through the `before_write` callback.

Restore uses the current active slot, optionally guarded by `--slot 0..3`, and
never implicitly selects the package's source slot. The source UUID is
provenance rather than a restriction on sharing compatible profiles. SKU,
format versions and profile-related capability bits must agree. Every changed
trigger record must be reproducible by the supported area-0 command. Motor
bytes outside the two trigger records must already match the destination:
RAM 6 is never sent through A4, and no unsupported persistent grip command is
invented. Noncanonical unused trigger bytes are refused when a transition would
erase them. An unchanged opaque record can still be archived and restored as a
no-op.

All transitions are planned before the first write. Mapping changes temporarily
disable active trigger modes; mapping and lighting are written before the saved
trigger modes are reinstated. UUID, slot, formats and all four RAM blocks,
including the unchanged globals, are checked between steps. Reverse rollback
requires the full state to match the attempted operation's exact before/after
state, preventing a partial cross-domain rollback over another writer's edit.
Lost commit/motor acknowledgments are handled by fresh read-back rather than
blind replay. Unanswered read-only capture/consistency queries get at most three
attempts; malformed responses and firmware refusals are not retried. Mutating
operations retain their existing retry rules. There is no device-wide atomic transaction. Explicit A7 save is
outside rollback: a lost save ACK reports uncertainty. Writes may already persist
without explicit save, as previously measured.

Thirty focused tests include 395 complete mapping profiles generated by
the independent pinned vendor encoders from the gyro, macro, zone and vibration
fixtures. Each is packaged, restored to a fake pad and recaptured byte for byte.
Other cases cover malformed/corrupt input, legacy refusal, opaque preservation,
compatibility, no-op behavior, recovery publication failure, every write step
failing before/after application, lost real protocol ACKs, interruption,
UUID/slot/format changes, concurrent edits in every domain, save uncertainty,
library operations and CLI opt-in/recovery behavior. Read-timeout cases cover
recovery, bounded exhaustion, rollback after an applied step and identity changes
during a retry. All 30 backend scripts passed (the local-socket suite needed
host access), as did 772 GUI model checks and REUSE lint. The backup suite was
rerun after adding the read-timeout handling; no GUI code changed.

Seven hardware cases passed on the same Pro SKU 150, firmware 9.0.6.8, over its
receiver: no-op library round trip, rich mapping (including macro/gyro/layer/zone
data), lighting, motor modes, a combined package with explicit save and slot
reselection, cross-slot reuse, and real CLI restore with automatic recovery
files. Each changed profile was restored exactly. Initial and final snapshots
of all four slots match, including their global block views; the original
active slot was restored. The final session exited 0 and its cleanup snapshot
matches the baseline. These are storage/library acceptance results; previously
completed physical mapping/macro/gyro/haptics tests were not repeated.

The first run completed the combined save/reselection check, then a UUID read
timed out before the cleanup restore's first write. Its cleanup snapshot matched
the exact combined candidate. A separate guarded cleanup verified that state,
restored and saved the original package, and checked all four RAM blocks. This
observation motivated the bounded read-only retries above. Only the unfinished
cross-slot and CLI cases resumed, using fresh baselines. Evidence and recovery
packages are local/ignored under `work/apex6-backups-20261108/readback/` and
`readback-2/`; the aggregate is `readback-2/results.json`. No hardware test
process or temporary profile setting remains active.

## Native vibration and trigger scenes

The native configuration backend and CLI now expose only the controls present
in web Space Station's Basic/Pro feedback pages. The currently served entry,
vibration, trigger and gyro bundles matched the 2026-11-07 local captures.
Both vibration pages use `VibrationSimpleWorkbench-B-YLTJMI.js`; scene selection
uses `button-CIH827rx.js` and `TickRange-DyOSfYwy.js`.

| Control | Vendor behavior implemented |
|---|---|
| Grip vibration | Shared enable and strength 1–5; both grips receive the selected preset |
| Trigger-bound grip feedback | Independent left/right enable and strength 1–5; pull the configured trigger to feel its feedback |
| Trigger scenes | Twelve vendor scenes; select left/right/both |
| Scene travel | Levels 1–3, selecting start positions 50/80/178 |
| Scene frequency | Levels 1–3 for the four looping gun scenes only |
| Normal mode | When leaving a scene, disable the selected motor modes, reset their base-layer input curves to linear and clear their base-layer trigger zones, matching web Pro |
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
to RAM 6 and does not change area-1 native streaming cleanup.

`gpa6_haptics.HapticConfig` composes the existing `gpa6_profile.MappingConfig`
with lossless motor data. `vibration`/`set_vibration` and
`trigger_scene`/`set_trigger_scene` provide reusable backend controls.
`gpa6_haptics.read` and `edit` bind a fresh state to its UUID and slot. Changes
across mapping/motors have ordered writes, full read-back and reverse rollback
only when the exact candidate remains on the same device/profile. Selecting
a scene zeros conflicting trigger vibration curves first; enabling vibration
from a scene disables that scene before enabling its binding. Settings may
persist without explicit save. Unknown scene parameters remain readable;
unsupported travel/frequency combinations require selecting a known scene.

`VibrationTest` uses `evdev_rumble.RumbleOutput` and an input node resolved under
the selected HID USB root. It never uses the first arbitrary gamepad, enters
waveform mode or writes profiles. Its refreshed finite rumble effect is
stopped/erased on exit; UUID, slot and configuration changes terminate the test when detected
between holds. Checks are deferred while output is active. Its native
`ff_effect` ABI matched a compiled Linux-header check (48 bytes, union offset 16
on this host), and a hardware zero-output upload/start/stop/erase passed.

Independent offline execution of the pinned web helpers plus the vendor XMUL
encoder produced **160 complete-profile vibration cases** (both 1.8/1.9) and
**60 scene parameter combinations**. The fixture generator never imports the
Python implementation. The 28 focused tests also cover preserved bytes,
capabilities, invalid settings, conflicts, normal-mode resets, cross-domain
rollback, lost ACKs, changed UUID/slot/configuration, CLI opt-in and test cleanup.
All 26 backend scripts passed; `test_device.py` required host access for its
local socket and passed 14/14 there. The existing GUI model suite passed
772/772 with a writable cache; no GUI wiring was added.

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
the same effect with polling reintroduced rearming. Status queries now run only
between holds, serialized with output start. A separate 50-ms input/output
worker refreshes the vendor's 150-ms effect without blocking release on HID
reads. The final maximum-grip run was steady over 191 refreshes, maximum gap
50.23 ms, with zero HID queries during output. Profile/configuration changes
are detected between holds; the effect is stopped and erased on exit.

Second, traces caught nine evdev `SYN_DROPPED` events. The reader now discards
invalid queued events and refreshes axes/buttons from kernel state, following
the [Linux input protocol](https://docs.kernel.org/input/event-codes.html).
EOF reports device loss instead of retaining held values. Five new recovery
tests pass; the affected macro, relay and Apex6 DualSense suites passed 18, 69
and 28 checks respectively. The 28 haptics tests cover idle-only status checks,
right-only refresh, either/both-trigger transitions, release and worker errors.
A later trace captured successful resyncs and matched every start with a stop.
The initial reported release issue is retained in the raw evidence; event loss
was confirmed, but was not conclusively established as that symptom's cause.

The initially requested cross-trigger behavior was too strong an assumption:
ordinary rumble from a right press did not activate untouched left feedback.
The user confirmed left feedback worked when left itself was pressed. Restoring
continuous refresh did not change that behavior. At the user's request, A then
controlled rumble independently of trigger movement. With right-only binding,
feedback started on the right pull and faded after its release while A stayed
held. The trace recorded 98 full-strength requests, maximum gap 50.27 ms, both
pulled/released right positions under the A hold, and no active-output HID reads.
This supports native movement-dependent feedback; it does not establish exact
pressure/position sensing, decay timing or a power-saving motivation. No firmware
workaround or extra saved configuration control was introduced. A is only the
diagnostic harness gate; the production test retains the web's trigger gate.

The final nine-phase session and all earlier diagnostics exited cleanly. All
22 phases across 11 physical sessions restored the same original profile and
all four RAM blocks byte for byte; no output or temporary setting remains active.
Evidence is in `work/apex6-haptics-20261107/physical-results.json`, with full
traces and per-phase snapshots under `physical-button-gate/` and the earlier
`physical*` directories. Keep failed/ambiguous observations as recorded instead
of treating every diagnostic phase as a pass.

## Screen upload compatibility with Apex 5

On 2026-11-08 the locally pinned xHaptics Engine **5.0.1.4** and its bundled
`FirmwareConsole.exe`/`FirmwareLibrary.dll` were inspected offline. This confirms
the same screen-resource bootloader workflow as Apex 5. That inspection was
offline; subsequent implementation and hardware results are recorded below.

- The captured web encoder produces the same 160×80, byte-swapped RGB565 LVGL
  frames: four header bytes and 25,600 pixel bytes. Image conversion, cropping
  and previews can share the existing implementation.
- The native screen job enters upgrade mode and invokes `FirmwareConsole.exe`
  with `--upgrade_type 2` (`CUSTOM_PIC`), screen chip module 4, picture type/count,
  frame interval and restore-default metadata. The console selects
  `OtaNewUpdater` for the FRK chip family. Its constructor explicitly handles
  `K5FRK` and `K6FRK` together; custom-picture mode supplies only picture data,
  independently of the program/system-image offsets.
- The serial bootloader identity is again **FFAA:5555**, at **921600 8N1**, with
  DTR/RTS enabled. Picture base/version requests are opcodes 11/10, followed by
  4,096-byte sector erases (3), up-to-55-byte writes (5), and picture reset (12)
  carrying total byte count and the same checksum algorithm. The base address
  comes from the chip.

The shared uploader retains the Apex 5 behavior and handles these differences
for the Apex 6 route:

1. Upgrade entry is still command **31 / 0x1f**, payload **4**, but the engine
   uses GPA6 framing: a 32-byte report with checksum at byte 31. Offline Unicorn
   execution of the native encoder at RVA `0x218a90` exactly matches
   `gpa6.frame(31, b"\x04")`. The existing `screen_ota.enter_upgrade_mode` uses
   the legacy report-ID/envelope and checksum placement instead.
2. The bundled updater encodes the actual final write length. For one 25,604-byte
   frame the last payload is 29 bytes, with packet/data length fields **38/29**;
   our Apex 5 path retains **64/55** even for this short tail. This is a newer
   uploader difference, not proof that Apex 6 firmware rejects the older form.
3. The newer updater validates result codes and echoed write address/length and
   has bounded command retries. The opt-in route now implements these checks,
   buffers fragmented/coalesced replies and retries only identical commands.
   A missing reset ACK reports uncertain completion without repeating reset.

Separately, the LCD interface uses GPA6 `0xAC/0xAD` and reports
`defaultAnimationEnabled` and `statusBarResident`; no brightness field appears
in this interface. The captured web page exposes only the animation-display
toggle and describes disabling it as stopping playback while retaining the
material and settings. Its precise physical effect on Apex 6 is unverified;
do not infer it from Apex 5's misleading `OffScreen` name or measured behavior.
**User decision, 2026-11-08:** retain these findings as documentation only.
Do not implement Apex 6 backend, CLI or GUI controls for these flags or require
them for screen upload support.

`flydigi/gpa6_screen.py` now exposes `upload_picture` using the existing frame
codec and `screen_ota` transport. `tools/flydigi-screen show/animate/send` accept
`--experimental-apex6` with an explicit device selector and wired identity
check. The handoff from HID to serial is bound to the physical USB port and
checked again on the open descriptor. Recovery requires an explicit FFAA:5555
`--port` instead of a UUID; bootloader mode has no readable controller UUID.
No arbitrary tty or different-controller fallback is used. Inputs are checked
before upgrade entry: 1–150 exact frames and 1–2500 ms intervals. Interval
rounding matches the web editor's hundredths-of-a-second encoding. The legacy
serial route also now rejects more than 255 frames before entry.

Thirty focused software tests cover four independently generated complete
vendor packet sequences (1, 2, 5 and 150 frames; 74,558 packets), invalid input,
model/UUID/wired/USB-path checks, short tails, result/echo failures, bounded
retries, fragmented replies, disconnects and explicit restart. Reproduce the
fixture with `tools/gen-apex6-screen-fixtures` and a .NET 10 SDK plus the pinned
extracted assemblies. The generator invokes the vendor packet builder on an
uninitialized object without opening hardware or importing our protocol code.
Normal tests need neither vendor binaries nor .NET. All 31 backend scripts,
772 GUI model checks and REUSE lint pass. Local-socket tests required host
access; model checks used a writable cache directory. No new GUI integration
or Apex 5 hardware run is claimed.

Hardware acceptance on **Apex 6 Pro SKU 150, firmware 9.0.6.8, wired USB**:

| Case | Result |
|---|---|
| One-frame PNG through CLI `show` | User confirmed readable text, red on the left and green on the right. 7 erases and 466 writes; reset ACK in 7.3 s including upgrade entry. |
| Two-frame GIF through CLI `animate`, 500 ms interval | User confirmed both numbered frames, correct colors and roughly two frame changes per second. 13 erases and 932 writes; reset ACK in 9.1 s including entry. |
| Official stock resource through CLI `send --restore-default` | All 137 frames / 3,507,748 bytes sent; 857 erases and 63,778 writes, reset ACK in 245.7 s including entry. User confirmed the normal stock animation returned. |

All three used the chip-returned base **0x002ff000**, with no command retries.
The short final writes were accepted with their actual lengths (29, 3 and 13
bytes respectively). The stock transfer's reconstructed transmitted bytes
match the downloaded asset exactly. After each restart, the same UUID, format
versions, active slot, all slot/global CRC16s and four complete active RAM blocks
matched the original snapshots. The first animation post-check ran after a
fixed 20 s and found no controller; a later read-only check resolved the same
UUID and matched all configuration bytes. The local harness now waits boundedly
for reconnection rather than treating 20 s as sufficient. All sessions exited;
the stock animation is restored. Screen flash itself has no read-back API, so
the display claims combine acknowledged transfers with the user's observations.
Interrupted-upload recovery remains software-tested only.

On December 2, 2026 the desktop Screen page sent the two-frame test to the
same wired Pro at 500 ms per frame. The transfer took 8.6 seconds and the
operator saw both numbered frames alternate. **Restore stock image** sent the
137-frame resource in 224.7 seconds. After synchronization the operator
confirmed the normal animation was back. An independent profile read matched
the original controller UUID, active slot, and mapping, lighting and motor
checksums. [Local desktop acceptance record](../work/desktop-screen-20261202/)

The captured official page maps both SKU 149 and 150 to
[this stock animation](https://space_station.flydigi.com/assets/default_screen_image_149-CKZaevgU.bin),
at 100 ms per frame. Downloaded SHA-256:
`f755eb27942f028ac1d4b52d300005282f253768278718cc1be3e563d7178b3e`.

Local evidence: `work/apex6-screen-investigation-20261108/` contains extracted
assemblies, decompiled sources, native disassembly,
`upgrade-packet-comparison.json`, serial captures, before/after snapshots and
`hardware-results.json`. The bundled console SHA-256 is
`d0c8cae1569f434e6b67a9555e08da520c8a6c7d750cd47092174ee4ea761b80`;
the extracted library SHA-256 is
`6849f125abb3e07eced6bc1be450ecc1b21b7eb6b6930790cd849246d090a135`.
Vendor implementation files remain ignored and must not be committed.

## Evidence and versions

| Component inspected | Version | What it establishes |
|---|---|---|
| Updated installed Space Station | 4.2.2.3 | Old .NET SDK, architecture probe, desktop compatibility boundaries |
| Official web Space Station | V5.0.1.1 | Model/capability handling, new configuration codec, xHaptics UI |
| Separate Flydigi xHaptics Engine | 5.0.1.4 | Native C++ HID output, motor sample rate, stereo DSP and lifecycle |
| Flydigi xHaptics Engine update | 5.0.2.12 | Offline comparisons of spectral analysis, transient separation, carrier synthesis and packet encoding. [Release evidence and Go implementation](xhaptics-engine.md) |

The desktop update completed, including replacement of `hidapi.dll`. Its ASAR
package metadata reports 4.2.2.3; the installation's plain `version` file is
the Electron version. Desktop assemblies were decompiled. The separate engine
was downloaded and **unpacked without installing or starting it**; selected
native routines were disassembled and emulated offline. All 119 files in the
5.0.1.4 release manifest matched their SHA-256 hashes. Its generation date is
2026-09-21.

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
UUID, unlike our old 13-byte UID assumption.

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

For a first DualSense bridge, Flydigi's ordinary-game-audio synthesis is optional:
games already supply their intended waveform through our USB/IP audio endpoint.
We can preserve those haptic channels and filter/resample them for the pad.
Reproducing Flydigi's conversion of ordinary sound is a separate feature.

## Recovered real-time packet

The ordinary streaming path builds a **32-byte private frame** and passes it to
Windows HID as a **33-byte write with a leading zero report-ID placeholder**.
Our old transport instead builds 32 bytes including report ID 3. Linux framing
must follow the device descriptor; the emulator must model that distinction.

Offsets below exclude the leading HID placeholder:

| Offset | Value |
|---:|---|
| 0–1 | `5a a5` |
| 2 | `57` (command 87) |
| 3 | `1b` (25-byte payload + 2) |
| 4 | Control byte |
| 5–28 | Eight interleaved `(trigger, left grip, right grip)` sample triples |
| 29–30 | Zero padding |
| 31 | Sum of bytes 2 through 30, modulo 256 |

Control is `0x80 | (selector & 3)`, plus bit 2 for trigger, bit 3 for left grip,
and bit 4 for right grip. The engine selects left (0), right (1), or both (2)
for the single trigger sample column. Each grip has its own sample column.

Samples are clamped to `[-1, 1]`, scaled as `(x + 1) * 127.5` with float32
arithmetic, rounded half up, and clamped to `[0, 255]`. Neutral is **128**.
Disabled channels and missing samples receive 128. The builder selects the
last eight samples of a longer buffer.
Eight samples at the reported 1 kHz imply nominal **8 ms / 125 packets per
second**; actual delivery cadence, receiver buffering and jitter tolerance are
unmeasured.

**Forza Horizon trigger output.** In xHaptics Engine 5.0.1.4 the native
Forza telemetry module evaluates brake and accelerator effects separately.
Its real-time output routine (RVA `19c620`) sets up both triggers with
`0x53`, area 1, target 2, mode 3, parameters `06 40`. It then builds
`0x57` reports containing eight trigger waveform samples and a selector for
left, right or both. Neutral trigger samples are `80`. Each Windows HID
write includes the leading report ID `03` and the checksum at offset 32.

Offline execution of Flydigi's own builders and racing validator produced
the setup prefix `03 5a a5 53 07 01 02 03 06 40` (checksum `a6`).
The validator accepted this report and a right-trigger waveform report.
It rejected both captured Deathloop mode-4 commands when supplied with the
racing report ID and their correct checksums. Those two commands come from
the separate game-trigger translator. Physical XInput travel during the
Forza waveform remains unmeasured.

Mode command **0x53 / 83** now takes `[area, target, mode, ...params]`, confirmed
in both web and native code. The engine's general motor-setting API checks ACK
errors, but its separate session-cleanup routine does not: it reads persistent
motor mapping through 0xA3 and attempts to replay it using writes alone. This is
not proof that firmware accepts restoration. See the
[restoration investigation](#native-engine-restoration-investigation) for the
observed refusals and the distinction between stopping output and restoring
the saved live modes. The Pro operator verified the left and right
selectors used by the relay's mode-3 trigger waveform path.
[Trigger feedback](#trigger-feedback)

### Offline verification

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
offset 30 over different bytes. The engine uses length 27 and the format above.
The [older SDK transcription](../PROTOCOL.md#3b-k6trigger--low-level--waveform-gated-to-k6-in-the-sdk)
is historical evidence rather than the shipping implementation reference.

`ControllerCommunicationThread.ProbeNewArchitecture` probes command 7. On
success it accepts PID `2401` into the new-architecture branch and reports
other PIDs unsupported. `ControllerRepository` skips old profile initialization
in that branch. Updating the desktop alone therefore does not expose the whole
current Apex 6 implementation.

The web configuration stack also changes substantially: command 7 reads format
versions, 0xA3 reads RAM blocks, and 0xA4 stages/commits chunks with length/CRC32
checks. `XMUL` mapping files have v1.8/v1.9 codecs, layers, activators, macros,
zones and TLV blocks; `LGHT` is a separate lighting format. The current fixed
Apex 5 profile blob cannot be reused. Legacy profile writes should stay refused
even when experimental haptic streaming is enabled.

## Original implementation and test plan (2026-09-22, before hardware)

| Area | Reusable | Required work |
|---|---|---|
| Discovery/identity | Registry and selectors | Dialect probe, framing, UUID, SKU names, runtime motor flags, permissions/SDL IDs |
| DualSense input/audio | USB/IP device and haptic PCM capture | Model new input/motion reports separately where evidence differs |
| Waveform output | Audio acquisition and worker structure | Stereo anti-alias filtering/resampling to 1 kHz, eight-sample pacing, bounded buffers and underruns |
| Trigger effects | DualSense effect decoding | New motor configuration/translation and selector routing |
| Stop/reconnect | Relay lifecycle structure | Neutral/disable, saved motor-map restoration, reopen/reconfigure |
| Persistent configuration/UI | General UI concepts | New codecs/transfers, capability handling and defaults |

`flydigi/haptics.py` sums both channels into low/high energy for rotary motors.
`tools/flydigi-ds5-usbip` drives that path at 60 Hz with a latest-value mailbox,
discarding earlier PCM blocks. Keep that behavior for rotary pads. Linear grips
need a separate sample-stream backend that preserves stereo and continuity,
filters before downsampling, and handles delayed audio explicitly.

The first implementation milestone should be an opt-in experimental backend
and a stateful emulated pad. Hardware availability is **not** its acceptance
gate. Its test suite should include:

1. Identity variants with/without `hapticGrip`, unknown feature bits, different
   report descriptors and format versions. Reject legacy configuration writes.
2. Byte-for-byte comparison against vendor-derived fixture packets. Keep the
   fixture generator independent of the production encoder so a shared mistake
   cannot make both encoder and mock agree.
3. Fake-clock streaming checks: sample order, left/right isolation, resampling
   of known signals, neutral/disabled channels, bounded latency and underruns.
4. Stateful start/stop: require motor setup before accepting waveform output;
   verify neutral/disable and restoration of the original motor map. Inject
   failed/malformed ACKs, mapping-read failures and partial setup.
5. Disconnect/reconnect, pad replacement, profile changes, output contention,
   and cleanup during exceptions. Ensure writes follow the selected UID.
6. Regression tests keeping Apex 5/Vader 5 on their existing paths. Add codec
   round-trips and transactional rollback tests when profile support is added.

This can establish software correctness against the recovered protocol. Label
the result **experimental, emulator-tested**: actual actuator response, trigger
selector behavior, USB/receiver timing and firmware quirks remain unknown. Do
not silently claim the emulator proves these physical properties.

Planning estimate for a developer familiar with this repository: **2–4
engineering days** for the protocol/emulator and standalone waveform prototype,
**1–2 additional weeks** for DualSense streaming with lifecycle/trigger integration,
and **several more weeks** for broad configuration/UI parity. These are scope
estimates; unresolved mode semantics may change them. The most useful first
deliverable is experimental grip-waveform support, with trigger translation
and full configuration tracked separately.

## Local reproduction

Desktop sources: `work/apex6-research/4.2.2.3/decompiled/`. Formatted web bundles:
`work/apex6-research/web/pretty/`; anchors `Tn` (info), `rn` (0x53), `On.k6`
(defaults), router `ut` (runtime grip override). Engine presets:
`engine-unpacked/{app}/config/profile-packages/global/realtime-audio/`.

The engine installer uses Inno Setup 7.0.0.3. Maintainer-distributed `innounp`
2.71.1 extracted it under Wine with `-x -b -q -y -dengine-unpacked`; the old
installed `innoextract` could not parse it. Offline verification dependencies
were installed only under ignored `work/apex6-research/python-tools/`.

The working desktop launch was recovered from Claude logs and repeated here:

```bash
distrobox enter wine-arch -- bash -lc '
  export WINEPREFIX=$HOME/.local/share/wineprefixes/flydigi
  export WINEDEBUG=-all
  cd "$WINEPREFIX/drive_c/Program Files/Flydigi Space Station"
  setsid nohup wine "Flydigi Space Station.exe" >/tmp/ss-launch.log 2>&1 </dev/null &
' </dev/null
```

The successful run logged an established UI/backend socket. No single root
cause was proven for the earlier failed attached launches.

## Implemented first milestone

`flydigi/gpa6.py` owns the new protocol; `flydigi/waveform.py` owns stereo DSP,
pacing and session cleanup; `flydigi/mock/apex6.py` models the device.
`tools/flydigi-apex6` provides identity reads and opt-in tone/WAV playback.
The registry names all three SKUs and preserves the entire 16-byte UUID.
`identity.SUPPORTED` deliberately continues to describe legacy configuration
support (`k5`, `f5`), keeping the GUI, daemon and older relays off the new dialect.
The `37d7:2502` permission rule is included. The experimental USB relay prints
SDL launch options including `37d7:2502`; default GUI/legacy options are unchanged.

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
disables trigger output during playback. The USB relay enables mode 3 for
the trigger pair, then sends game effects as samples in `0x57` packets
without waiting for per-effect ACKs.
Session cleanup uses native stop commands and replays the fresh motor
mapping without waiting for mode ACKs.

The DSP accepts 48 kHz stereo PCM or the two haptic channels from four-channel
DualSense PCM. It uses a 769-tap Blackman-windowed sinc low-pass at 350 Hz before
48:1 decimation, with 8 ms group delay. Packet pacing is nominally 8 ms. The
40 ms queue cap, stale-data discard, neutral underruns and periodic UUID/profile
checks are tested using a fake clock. Claims exclude this project's other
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
[Launch instructions](../README.md#apex-6-and-apex-6-pro-virtual-dualsense)

### Motion input

When the pad advertises an IMU, the relay reads unsolicited
`0xef` reports on a separate handle to the same vendor interface. If the
stream is idle, command `0x11` enables raw input for the session. On exit,
the relay releases the route it enabled. Each valid sample supplies six
signed words starting at byte 17 of the unwrapped report. The relay maps
gyro to `(Y, −X, −Z)` and acceleration to `(X, Z, −Y)`, then encodes
both using the calibration in the virtual DualSense’s feature report
`0x05`. Use `--no-motion` to skip this route. [Decoder](../flydigi/gpa6.py) · [Pro receiver report fixture](../tests/test_ds5_apex6.py)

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

Each flagged 11-byte DualSense effect updates one
trigger. The relay uses the native xHaptics real-time setup (command `0x53`,
area 1, target 2, mode 3, parameters `00 40`). It renders eight samples
every 8 ms into the trigger lane of packet `0x57`. Physical XInput travel
drives both the virtual input and the effect gate. Grip channels are
independent. The ordinary Apex 6 keeps its own 60 Hz rotary grip output.
The decoder recognizes **16 wire type IDs**. Eleven produce tactile effects,
two stop playback, and three factory/debug IDs silence the addressed side.
Slopes and per-zone strengths are variations of the same wire types.

| DualSense effect | Trigger waveform |
|---|---|
| Feedback (`01`, `11`, `21`) | An 85 Hz buzz gated by position, using the requested strength for the active zone. Ten-zone reports can describe slopes and isolated zones. |
| Weapon (`02`, `12`, `25`) | A short, decaying 95 Hz kick when travel crosses the break point. Returning below the start rearms it. |
| Vibration (`06`, `26`) | A tone at the requested frequency and strength, gated by start position or individual zone levels. |
| Bow (`22`) | A rising draw cue followed by a snap, using the two supplied strengths. |
| Galloping (`23`) and Machine (`27`) | Timed pulses or amplitude changes inside the requested travel interval. |
| Stop or Off (`00`, `05`), factory/debug (`fc`–`fe`) | Silence on the addressed side. Unflagged sides and unrecognized type IDs retain their previous effect. |

The carriers and their envelopes are tactile approximations. The trigger
stream carries one waveform at a time. Following the native Forza mixer,
matching active blocks play on both sides. If the blocks differ, the side
with the larger encoded peak plays, with the right side winning a tie.
The relay samples the current effects and travel once per block. A stop
and reapplication between samples can merge into one continuous cue.
[Renderer](../flydigi/ds5_trigger_waveform.py) · [DualSense effect fields](https://gist.github.com/Nielk1/6d54cc2c00d2201ccb8c2720ad7538db) · [PadForge carrier frequencies](https://padforge.org/docs/reference/flydigi-apex-internals/#apex-6-pro)

A separate mode-3 waveform experiment addressed one motor at a time under a
light hold. The operator identified left then right before learning the order.
This verified the selectors used for trigger waveform playback.

#### Deathloop trigger waveform capture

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
streaming from the Pro's native `haptic_grip` flag.

The base Apex 6 sends each rotary motor the stronger of its HID and
audio-derived levels using evdev `FF_RUMBLE`. A 40 ms gap clears the audio
contribution while preserving any active HID rumble. If the evdev node lacks
write permission or rumble support, the relay logs the problem and continues
serving trigger feedback. [Shared Apex 5 and base Apex 6 audio conversion](findings-haptics.md#haptic-audio-conversion)

For the Pro's linear grips, USB callbacks queue up to 40 ms of PCM. The
output worker discards stale blocks and resets the filter after overflow.
A disconnect releases virtual inputs and clears feedback on both Apex 6
models. On exit, the relay rereads motor RAM and attempts to replay both
trigger entries and, on the Pro, both grip entries. The firmware can reject
replay even after playback stops. [Motor restoration findings](#native-engine-restoration-investigation)

Pinned native-code fixtures cover motor setup, stop and matching cleanup.
The relay tests exercise USB output reports, trigger routing and release,
grip mixing, reconnect and shutdown with fake controllers. Base-model playback
and the feel of other trigger effects remain unverified. A separate offline
prototype now synthesizes grip waveforms from ordinary stereo speaker audio.
[Lifecycle fixtures](../tests/fixtures/apex6-lifecycle.json) · [Relay tests](../tests/test_ds5_apex6.py) · [Game-audio prototype](xhaptics-engine.md)

### Earlier mode-4 trigger experiments on the Pro

The previous relay joined the desktop Apex 5 decoder to the xHaptics
game-mod `TriggerUpdate` handler. It sent
legacy modes 2 and 3 as volatile mode-4 commands and cleared resistance.
Fixture execution verified the target, parameters and ACK timeout.
The physical Deathloop and isolated-release measurements below concern
that earlier path. [Conversion](../flydigi/ds5_trigger.py) · [Game-trigger fixtures](../tests/fixtures/apex6-game-triggers.json)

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
from Flydigi's vendor origin report. Our relay reads XInput trigger travel
and derives the button bits from it. Whether the Pro's origin report
reflects release earlier than XInput during this symptom remains unmeasured.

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

`flydigi/gpa6_config.py` holds an advisory claim throughout capture, checks all
four fingerprints again after reading them, compares A1 state and format
versions, and verifies the full UUID. These checks detect observed changes;
they do not make the firmware reads atomic or exclude third-party writers.
The emulator's composition of the A1 CRC16s is a test assumption; the firmware's
exact checksum coverage has not been recovered.

Snapshots preserve each block's raw bytes and CRC32. Read-only inspectors add
v22 global settings, XMUL v1.8/v1.9 **header metadata only**, LGHT v2 settings,
and the known layout-2 grip entries. The remaining mappings, macros, TLVs and
trigger entries stay opaque. Unknown layouts and failed inner-format checks
produce a `decode_error` alongside the unmodified bytes. A verified transfer
therefore does not imply that its contents are understood or safe to restore.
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

## Configuration format reference

This section consolidates the formats used by `flydigi/gpa6.py`,
`gpa6_config.py` and `gpa6_profile.py`. Layouts come from the pinned vendor
core/codec/contract above; the hardware findings below distinguish what was
actually exercised on Pro firmware 9.0.6.8. A recovered field or enum does not
by itself mean its physical behavior has been tested or that the editor exposes
it. Reserved and uninterpreted bytes must be preserved.

All offsets and enum values below are **decimal**, except numbers prefixed with
`0x` and byte strings in code blocks. `u8`, `u16` and `u32` mean unsigned integers;
multi-byte configuration values are little-endian. Offsets in an XMUL or LGHT
body start at its four-byte magic, excluding the optional outer envelope.

### Transport and configuration commands

The 32-byte GPA6 request body, excluding any HID report-ID prefix, is:

| Body offset | Size | Meaning |
|---|---|---|
| 0 | 2 | Magic `5a a5` |
| 2 | 1 | Command |
| 3 | 1 | Payload length + 2 |
| 4 | 0–27 | Payload, then zero padding through offset 30 |
| 31 | 1 | Sum of bytes 2–30, modulo 256 |

On the measured receiver descriptor, hidraw writes prepend `00` to this body;
input reports are unnumbered and arrive without that byte. Other report layouts
must be derived from the HID descriptor, not borrowed from Apex 5.

Normal success replies have prefix `5a a5 command 01 00`, then the command's
payload. A3/A4 use the vendor's v21 reply variant, whose payload starts directly
after `5a a5 command`. Payload length comes from the command format, not a
request-style length byte. Compact replies place the checksum immediately after
the payload; padded replies put it at offset 31. The checksum sums bytes from
offset 2 up to, but excluding, the checksum. Padding is zero. Normal error
replies use byte 3 = 0 and an error byte at body offset 5.

| Command | Request payload | Success payload |
|---|---|---|
| `0x07` | Empty | Global, mapping and LED protocol versions: three `u16`; observed `(22, 19, 10)` |
| `0xA0` | `fieldId:u8, encodedValue...` | `0, fieldId` |
| `0xA1` | Empty | `activeSlot:u8, slotCRC16[4]:u16, globalCRC16:u16` (11 bytes) |
| `0xA2` | `slot:u8` | Same state layout as A1 |
| `0xA3` query | `1, ramId` | `1, status, ramId, slot, length:u16, crc32:u32` |
| `0xA3` chunk | `0, ramId, chunkIndex, 16` | `0, status, ramId, slot, totalLength:u16, chunkIndex:u8, count:u8, data...` |
| `0xA7` | `1, slot` | `0` |

A3 status 0 means success. Chunk indices address 16-byte units; the final
chunk can be short or padded, so trim to the total length before checking CRC32.
The one-byte index limits this reader to 4096 bytes. Slots are 0–3 on the wire
and 1–4 in the CLI. The firmware's exact A1 CRC16 coverage remains unknown;
do not substitute those values for A3's full-block CRC32.

RAM IDs are **1 global, 4 lighting, 5 mapping, 6 motors**. A4 stages a complete
block and commits it to active RAM; the hardware findings below give every A4
request and ACK layout. A7 requests saving the current profile. A2 selects
resident profile RAM; edits made without A7 survive both same-slot selection
and switching away and back. Neither A4 nor A7 is a way to
write an Apex 5 profile blob.

### XMUL/LGHT outer envelope

The captured RAM 4/5 blocks have this envelope; the format readers also accept
bare bodies beginning with their magic:

| Block offset | Size | Meaning |
|---|---|---|
| 0 | 2 | Total block length, including this four-byte envelope |
| 2 | 2 | CRC16-CCITT of the body, polynomial `0x1021`, initial value `0xffff`, no final XOR |
| 4 | Remaining | XMUL or LGHT body |

A3/A4 CRC32 covers the **entire block**, including this envelope, using the
standard reflected IEEE CRC32 (`zlib.crc32`). These checksums are independent of
the GPA6 packet checksum and LGHT's inner sums.

### Global settings: RAM 1, format 22

The block is 82 bytes: a two-byte prefix and an 80-byte payload. The captured
prefix is `01 00`; it is **not** the XMUL/LGHT length/CRC envelope, and its
semantics are not established. The table's offsets start at the 80-byte payload;
add two for an offset in the full RAM block. A0 field IDs are independent of
those offsets. Values/ranges listed are what the current editor accepts.

| Payload offset | Size | Field | A0 field ID | Encoding / editor values |
|---|---|---|---|---|
| 3 | 1 | Sleep time | 32 | Minutes, integer 0–255; special meaning of zero not hardware-tested |
| 4 | 1 | Quick switching | 20 | Boolean, write 0/1 |
| 7 | 32 | Display name | Not exposed | UTF-8 up to first NUL; read only |
| 39 | 1 | Stick center auto-adjust | 25 | Boolean, write 0/1 |
| 40 | 1 | Local mapping | 23 | Boolean, write 0/1 |
| 41 | 2 | USB report rate | 33 | `u16` Hz: 125, 250, 500, 1000 |
| 43 | 1 | Stick resolution | 34 | 8–12 bits |
| 47 | 1 | Allow third-party access | 37 | Boolean, write 0/1 |
| 52 | 1 | XInput Home | 38 | Boolean, write 0/1 |

The pinned decoder treats boolean value 1 as true. Other bytes remain opaque.
A0 applies a field directly; it does not take an XMUL blob or require the
profile editor's A4/A7 sequence. Read back the whole global block and compare
all bytes, not just the requested setting.

### Mapping profiles: RAM 5, XMUL v1.8/v1.9

The mapping protocol version reported by command 7 is 18/19; the XMUL body's
version field is 8/9. These are different encodings of the version.

| Body offset | Size | Meaning |
|---|---|---|
| 0 | 4 | ASCII `XMUL` |
| 4 | 4 | Version `u32`: 8 or 9 |
| 8 | 1 | Slot count, exactly 1 |
| 9 | 3 | Reserved |
| 12 | 2 | Long-press threshold in milliseconds |
| 14 | 2 | Double-press threshold in milliseconds |
| 16 | 4 | Reserved |
| 20 | 1 | Internal slot ID, 0; not the currently selected hardware slot |
| 21 | 3 | Reserved |
| 24 | 1 | Layer count, 1–4 |
| 25 | 3 | Reserved |
| 28 | Variable | Layers in sequence, then optional TLVs |

The long/double-press thresholds are shared by every button and layer in this
profile. Each hardware profile can hold different values. They are not per-button
fields or controller-wide global settings. The captured defaults were 300/400 ms.
The vendor's mapping UI describes long press as activation after holding for the
configured duration, and double press as two presses within the time limit.
The Apex 6 CLI and desktop Buttons page edit these fields and timed activators.
No equivalent fields have been identified in the decoded Apex 5 profile format;
macro delays and repeat intervals are separate settings.

Each layer has an eight-byte header:

| Layer-relative offset | Size | Meaning |
|---|---|---|
| 0 | 1 | Layer ID, unique within the profile, 0–3 |
| 1 | 1 | Reserved |
| 2 | 2 | Number of source-button mapping entries |
| 4 | 2 | Number of macro definitions |
| 6 | 2 | Reserved |

Following that header, sections appear in this exact order: mapping entries,
macro definitions, left trigger zones, right trigger zones, left stick zones,
right stick zones. Their variable lengths determine where the next layer starts.

Each **mapping entry** starts with `source:u8, activatorCount:u8, reserved:u16`,
followed by `activatorCount` five-byte records: `activatorType:u8, target[4]`.
The vendor limit is five activators per source. Activator types are simple (0),
timing-single (1), timing-long (2), timing-double (3), pulse-press (4),
pulse-release (5) and toggle (6). The CLI's `bind` command writes all seven types.

The supported source and gamepad-target IDs are:

| ID | Button | ID | Button |
|---|---|---|---|
| 0 | A | 11 | D-pad down |
| 1 | B | 12 | D-pad left |
| 2 | X | 13 | D-pad right |
| 3 | Y | 14 | C |
| 4 | LB | 15 | Z |
| 5 | RB | 16 | M1 |
| 6 | Back | 17 | M2 |
| 7 | Start | 18 | M3 |
| 8 | Left stick click | 19 | M4 |
| 9 | Right stick click | 20 | M5 |
| 10 | D-pad up | 21 | M6 |

A gamepad target is `[0, buttonId, 0, 0]`. Other four-byte targets use the shared
action codec described below; unselected entries remain verbatim. For example,
a complete M1-to-B entry is:

```text
10 01 00 00  00 00 01 00 00
source/count  simple + gamepad B
```

Removing an override removes the whole entry and decrements the layer's entry
count. Replacing an entry replaces all of its activators. Other source entries,
layer headers and the following sections retain their original bytes.

Each **macro definition** has `macroId:u8, triggerMode:u8, loopIntervalMs:u16,
actionCount:u8, reserved:u8`, followed by `actionCount` seven-byte actions:
`actionType:u8, target[4], timestampMs:u16`. Action types are press (0) and
release (1). Trigger modes are press-once (0), immediate-loop (1), wait-loop (2)
and press-hold (3). The macro editor below now edits these definitions.

Each **trigger-zone section** starts with a presence byte. Zero ends the section;
one is followed by `count:u8` and `count` six-byte records: `start:u8, stop:u8,
target[4]`. The recovered limit is four zones per trigger.

Each **stick-zone section** also starts with a presence byte. When present,
it contains `angleMode:u8, count:u8` followed by **eight fixed seven-byte records**,
including padding for unused zones. Each record is `start:u8, stop:u8, direction:u8,
target[4]`. Count is at most eight. Angle modes are 4-way (0), 8-way (1) and
overlapping 4-way (2). Directions are up/down/left/right (0–3), then
up-left/up-right/down-left/down-right (4–7). Do not skip only `count * 7` bytes:
the reserved records still occupy space.

### Richer button mappings

`gpa6_profile.MappingConfig` exposes `activators(source, layer=0)` and
`set_activators(source, actions, layer=0)`. Each action has `type` from the seven
native activators above and a `target`. A target may be a gamepad-name shorthand
or a dictionary using the fields below. Up to five actions, including repeated
types, are allowed. `None` removes an override; `[]` stores an explicit zero-action
entry. `none` is gamepad target ID 255, distinct from removing an entry.

`layer_ids()` lists existing IDs; `ensure_layer(id)` appends an empty layer if
absent. Existing layers and extension order remain intact. New layer references
must resolve in this profile; macro references must resolve uniquely in the
selected layer. Macro definitions have a separate editor described below.

The shared `gpa6_actions` codec uses these four-byte targets:

| Type | Wire kind | Fields after `type` |
|---|---:|---|
| `btn_gamepad` | 0 | `id`: button name/0–21, or `none`/255 |
| `btn_keyboard` | 1 | `key_id`: 0–255; optional `modifier`: 0–255 bitmask |
| `btn_mouse` | 2 | `mouse_id`: 0–4 |
| `btn_consumer` | 3 | `consumer_id`: 0–255, native consumer enum |
| `turbo_gamepad` | 10 | `button_id`; `turbo_interval_10ms`: 1–65535, little endian |
| `layer_hold`, `layer_toggle` | 20, 21 | `layer_id`: 0–3, existing layer |
| `macro` | 30 | `macro_id`: 0–255, existing macro in this layer |
| `simulate_mouse_move` | 40 | `delta_x`, `delta_y`: signed −128–127 |
| `simulate_mouse_wheel` | 41 | `delta_wheel`: signed −128–127 |
| `simulate_joystick_left`, `simulate_joystick_right` | 42, 43 | `axis_x`, `axis_y`: signed −128–127 |
| `simulate_linear_left`, `simulate_linear_right` | 44, 45 | `linear_value`: 0–255 |
| `simulate_moto` | 46 | `motor_value_left`, `motor_value_right`: 0–255 |

Unused target bytes are retained when editing the same target kind. Entry
reserved bytes, unknown unselected activators/targets, other layers, macros,
zones, curves and names are preserved byte for byte. Reads expose unknown target
bytes; typed writes refuse unknown types/fields and out-of-range values. Setters
validate the complete edit before mutating the profile object. This API extends
the existing Apex 6 profile object; it is not a legacy key-table/Qt adapter.
Writes still go through `gpa6_config.edit_ram`, with its UUID/slot checks and
conditional rollback. The legacy `map` command remains a simple replacement.

`tests/fixtures/apex6-activators.json` contains 56 independent complete before/after
XMUL bodies from the pinned current vendor encoder, covering both versions,
all seven activators, the target kinds, repeated activators, insertion, removal,
empty entries and layer creation. The fixture records the encoder SHA-256 and
minimal harness adaptation. Production tests use only those output facts; no
vendor implementation is checked in. Seventeen focused tests also cover
preservation, invalid references, atomic failure, CLI opt-in and fake-pad
write/save/rollback/restoration. All 24 backend scripts passed; the local-socket
device test needed host access after its sandbox run was denied.
The unchanged GUI model suite also passed 772/772, including the existing Apex 6
response-facade checks. No GUI wiring was added.

On the user's SKU 150 / firmware 9.0.6.8, seven bounded cases passed exact
write/read-back and restoration: timed actions, pulses, toggle, simultaneous
simple actions, layer hold, layer toggle, and a keyboard/mouse/turbo/no-button
combination. Every case restored the active slot and all four RAM blocks to the
fresh baseline. This establishes storage acceptance, not all target effects.
The first attempt timed out on a read-only A1 query before writing; original
bytes were verified unchanged. A bounded retry of that harness query allowed
the complete run. Evidence: `work/apex6-activators-20261107/readback-2/`.

Six guided physical phases then passed on the same controller, with M1 (the
upper-right rear paddle) as the activator source and A as the Shift-layer probe:

| Phase | Observed evdev output |
|---|---|
| Timed actions | Single tap → A, long hold → B, double tap → X, with 700/350 ms configured thresholds |
| Press/release pulses | Three X/Y pairs on press/release; measured pulse lengths 20–21 ms |
| Toggle | B remained held between taps; the next tap released it, twice |
| Multiple simple actions | Three holds produced B and X press/release events at identical timestamps |
| Hold Shift | A, A before; X, X while holding M1; A, A after release |
| Toggle Shift | A, A before; X, X after the first M1 tap; A, A after the second |

The tested Shift binding exists only in layer 0; layer 1 contains the A-to-X
override. No duplicate M1 binding was needed to release/toggle back in these
tests. The round verifies these concrete configurations, not timing boundary
accuracy, interactions between all activator combinations or all three Shift
layers. Keyboard/mouse, consumer, turbo, macro, analog and motor target effects
were not physically tested in this round. Every phase restored all four RAM
blocks and the active slot byte for byte. Final cleanup passed and the process
exited 0, releasing the HID claim and evdev reader. Evidence and event sequences:
`work/apex6-activators-20261107/physical/results.json` and per-phase logs.

Trigger zones and stick zones use the same target records. Their editor is
described below. The desktop Sticks and Triggers pages edit these zones.
Dedicated WASD/mouse presets remain separate work.

### Trigger and stick action-zone editor

`MappingConfig.trigger_zones(side, layer=0)` returns active zones as
`{start, stop, target}` records, or `[]` when absent.
`set_trigger_zones(side, zones, layer=0)` replaces up to four zones; `[]` removes
the whole selected section. Each target uses the shared `gpa6_actions` codec.

`stick_zones(side, layer=0)` returns `{angle_mode, zones}`, or `None` when absent.
Stick zone records add `dir` to the trigger fields. `set_stick_zones(side,
zones=None, angle_mode=None, layer=0)` replaces up to eight zones and/or changes
the section's angle mode. `zones=None` preserves records; `zones=[]` removes
the section. Omitted angle mode preserves the existing value or defaults to
`4way` for a new section. Mode-only edits need an existing section and change
only the mode byte, preserving even unknown directions/targets.

Accepted angle modes are `4way`, `8way`, `4way_overlap`; directions are up,
down, left, right, up_left, up_right, down_left and down_right. Endpoints are
integers in 0–255 with start ≤ stop. Overlaps, repeated directions and the
caller's ordering are retained rather than sorted or merged. This does not
establish firmware behavior at equal boundaries or every overlapping combination.
Zone targets have no separate button activator byte. Target layer/macro reference
checks are shared with button bindings; references must already exist.

Setters update only the selected control/side/layer section and validate before
mutating the object. Stick sections always occupy eight records when present.
Shrinking the active count preserves the former active records as inactive
padding; new sections initialize padding to zero. Replacing targets of the same
kind retains their reserved bytes. Clearing a section intentionally removes its
padding. Untouched sources, layers, macros, curves, metadata and unknown TLVs
remain byte-exact. Reads expose unknown directions/targets without rewriting
them; typed replacement refuses unsupported values. `describe()` now includes
both sides' zones for each layer, and the CLI `profile` output shows them.

CLI commands are `trigger-zones SIDE` and `stick-zones SIDE`. A trigger takes
repeated `--zone START STOP TARGET`; a stick adds the leading `DIR` argument
and optional `--mode`. `--clear` removes the selected section. Both support
`--layer` and `--save`, read without opt-in, and require `--experimental` for
writes. Changes go through the existing guarded RAM-5 write/verify/rollback path.
The editor does not synthesize response-curve changes or WASD/mouse presets.

`tests/fixtures/apex6-zones.json` records 88 complete before/after bodies from
independent execution of the pinned vendor encoder: both XMUL versions, both
sides, layers 0/1, trigger capacity, all stick modes, eight directions, insertion,
replacement, clearing and mode-only edits. Source SHA-256 and harness adaptations
are recorded in the fixture. No vendor code is checked in. Nineteen focused
tests additionally cover unused/reserved bytes, resizing, unknown target/direction
preservation, overlapping ranges, bad inputs, reference checks, CLI opt-in and
fake-pad write/save/power-cycle/rollback/restoration.

All 25 backend scripts and 772 GUI model checks passed after these changes.
The device test's local-socket checks required host access and passed 14/14
there; the other backend scripts passed in the sandbox.

Seven bounded cases on SKU 150 / firmware 9.0.6.8 passed exact write/read-back:
four-zone left/right triggers, eight-direction left stick, 4-way right stick,
overlapping 4-way left stick, an eight-to-one stick-zone shrink retaining unused
slots, and trigger/stick zones in layer 1 with M1 as its hold binding. Each case
restored all four original RAM blocks and the original profile. No physical
zone-effect claim follows from this storage test alone. Evidence and verified
restoration snapshots: `work/apex6-zones-20261107/readback/`.

#### Guided physical zone acceptance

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

### XMUL extension tail

After all layers, optional records use `type:u8, length:u8, value[length]`.
The terminator is `ff 00`. A body with no tail is also valid; the vendor's v1.8
encoder omits it when no extensions are present. Once a tail is present, this
editor requires a complete terminator and no trailing bytes. Unknown TLV types
are preserved if structurally valid.

| Type | Value length | Recovered meaning |
|---|---|---|
| 1, 2 | 12 | Left/right stick curve plus flags |
| 3, 4 | 11 | Left/right trigger curve |
| 5 | 24 | Gyroscope configuration |
| 6, 7 | 12 | Left/right trigger vibration curve, prefixed by a byte |
| 8, 9 | 12 | Left/right grip vibration flags and curve |
| 32 | Variable | v1.9 and v1.10 profile and macro names |
| 33 | 18 | v1.10 dual-axis tilt to stick |
| 34 | 11 | v1.10 stick to mouse |
| 35 | 3 | v1.10 native output overrides for a layer’s zones |
| 255 | 0 | End |

The common 11-byte curve is `startX, startY, endX, endY, midpointCount,
midpoint1X, midpoint1Y, midpoint2X, midpoint2Y, reserved[2]`, all bytes, with at
most two midpoints. Stick flags follow the curve: invert-X bit 0, invert-Y bit 1,
round bit 2. Grip vibration flags precede the curve, with enabled at bit 0.
These layouts are vendor-derived. The response editor decodes and edits types
1–4; it preserves the other types and all unrelated bytes.

Type 32 contains `nameLength:u8, UTF8Name[nameLength], namedMacroCount:u8`,
then records `layerId:u8, macroId:u8, nameLength:u8, UTF8Name[nameLength]`.
The whole value must fit the one-byte TLV length. v1.8 has no such name metadata.

### XMUL 1.10 on Pro firmware 9.0.8.6

On SKU 150 the reported format triplet changed from `22/19/10` to
`25/110/10`. All four slots retained their original XMUL 1.9 bytes. A
receiver test with SI 0.1.1.3 wrote and read an XMUL 1.10 timing change,
changed global sleep from 15 to 16, then restored both raw blocks. The
final global, mapping, motor and lighting bytes and slot checksums matched
the originals. A separate set of 24 receiver reads completed without a timeout.

Types 33 and 34 each carry a nine-byte curve with start X/Y, end X/Y, midpoint
count and two X/Y slots. Tilt also carries two accelerometer axis selectors,
the output stick, two inversion bits and up to two button/mode pairs. A slot
count of 255 leaves activation unspecified. Zero explicitly stores an empty
list. Stick mouse carries a source stick and a native-output suppression bit.
Type 35 carries a layer ID, presence mask and suppression mask. Bits 0 to 3
select left trigger, right trigger, left stick and right stick. A present,
clear suppression bit explicitly keeps native output. An absent bit uses the
firmware default.

The 1.10 encoder requires consecutive layer IDs. Migration preserves Shift IDs
by inserting any missing empty layers. Macro names and step records keep
their existing layout. The 1.10 format permits up to 16 unique macro IDs per
layer and 32 timestamp-ordered actions per macro. Zone intervals require
`start < stop`, macro targets must exist in the same layer and zone turbo
intervals are limited to 1–6553 units of 10 ms. Flydigi refuses to migrate
trigger zone thresholds through a non-identity response curve on that trigger.

The synthetic profiles in `tests/fixtures/apex6-mapping-110.json` came from the
Flydigi web encoder. They cover empty and two-button tilt activation, inversion,
two-point response curves, both stick choices and native output flags. The GUI
and CLI tests exercise these settings against a simulated controller.
[Flydigi encoder](https://space_station.flydigi.com/assets/vendor-gpa6-codec-D1Sn7-uz.js)

Hardware checks on the same Pro captured receiver gamepad events and relative
mouse reports from its mouse HID interface. Each mapping was applied to slot 1,
read back as XMUL 1.10, and then rolled back to the original XMUL 1.9 bytes.

| Physical gesture | Result |
|---|---|
| Tilt the controller with both sticks untouched | With LB released, left-stick X stayed between −89 and +121. Holding LB while tilting drove X from −32768 to +32767. Releasing LB returned X to center. |
| Sweep the right stick with stick-to-mouse enabled | The receiver sent mouse movement in both directions on both axes. With native output enabled, both gamepad axes reached full travel. With suppression enabled, both held their initial near-center values while mouse movement continued. |
| Pull LT through a base-layer zone mapped to B | With native output enabled, LT reached 255 and B pressed and released. With suppression enabled, LT stayed at zero and the receiver reported two B presses and releases. |

Six-second captures with the right stick centered measured the following
relative mouse output. Counts come directly from the receiver's mouse HID
report, before desktop pointer acceleration.

| Mouse curve start | Original location, net X/Y | About 1 m farther from the laptop, net X/Y |
|---|---|---|
| (0, 0) | +7 / −2 | +6 / +1 |
| (24, 0) | No movement reports | No movement reports |
| (2, 0) | Untested | No movement reports |

With the zero-deadzone curve, mean right-stick X/Y was (+6.0, −7.4) in the
original location and (+6.7, −7.6) after moving the controller, on axes spanning
−32768 to +32767. The relocation produced little change in the resting offset.
With the smaller (2, 0) deadzone, a deliberate right-stick circle still generated
mouse movement on both axes. The last nonzero mouse report was 0.71 seconds
before the user’s completion button press.
Local captures and profile comparisons are under
`work/apex6-mapping-hardware-20261203-022706/`.

### Gyro configuration

The gyro backend/CLI reuses `MappingConfig.motion`, `set_motion`,
`motion_curve` and `set_motion_curve`. Target and activation IDs follow the
legacy facade, but serialization remains entirely GPA6. Native activation
hold/toggle bytes are 0/1; legacy hold/click constants are 1/0. `keys` exposes
the first two native activation buttons, with LT/RT using IDs 22/23. The full
four-slot view is available in `activation_slots`; mixed activation types return
`enable_type=None`. These settings apply across the profile, not per Shift layer.
The Apex 5 sensitivity/deadzone/use-mode fields have no direct native equivalents
and are not exposed. The desktop Gyro page uses the native motion and curve methods.

The web controls are off/left stick/right stick/mouse, hold/toggle, primary and
optional secondary button, two inversion flags, a response curve with at most
two midpoints, and mouse window radius. Curves use the same absolute 0..255
`start`, `end`, `points` representation as other native response editors. Radius
uses 0..255 (the web presents a rounded percentage). There is no new always-on,
axis-routing or four-button editor merely because the wire can express it.

XMUL TLV 5 has 24 payload bytes: an 11-byte curve, inversion flags, target,
four activation/button pairs, X/Y axis routing and mouse window radius. Both
current curve-first and older prefix-first layouts are recognized, in the same
order as the vendor decoder, and edits retain their original ordering. Duplicate,
wrong-length or unrecognized gyro records refuse gyro edits; unrelated editors
preserve them and the profile report marks a gyro decode error. Unknown TLVs,
reserved flags/curve bytes, inactive midpoint bytes, extra activation slots and
all other layers/sections remain byte-exact. An absent extension has the web
editor's off/A-hold defaults and is created only when values change.

Selecting a different enabled target uses the web's first-use default curve:
stick `(0,0)..(145,255)` or mouse `(0,0)..(255,51)`. Selecting off or the same
target preserves the curve. Explicit target selection resets axis routing to
`imu_x`/`imu_y`, as the web does. The web's per-profile, per-target remembered
curves live in a separate host cache; this CLI does not implement that library.
Use explicit curve options to select a custom curve in the same transaction.
Keys-only changes preserve native slots 3/4; changing activation type applies
to every active slot, matching the web control.

`tools/flydigi-apex6 gyro` reads without opt-in. Target/activation/key, curve,
inversion, radius and save edits require `--experimental` and use the existing
UUID/slot/fingerprint checks, read-back and exact-candidate rollback. A composed
CLI edit validates its full candidate before a write. `--save` explicitly saves;
omitting it is not a temporary-preview guarantee on the tested firmware.

Independent evidence was refreshed from the official web assets on 2026-11-08.
`tools/gen-apex6-gyro-fixtures` pins the codec, contract, gyro page, router and
mode-switch hook by SHA-256. It executes the vendor encoder and mode-switch
function without importing the Python implementation. The 104 complete-profile
fixtures cover both XMUL versions, all target transitions, all 24 activation
buttons, hold/toggle and secondary activation, inversion, radius boundaries,
curves and absent-extension insertion. Sixteen focused tests also cover atomic
refusal, lossless preservation, prefix-first records, CLI composition, save and
lost-commit-ACK rollback. All 29 backend scripts and 772 GUI model checks pass;
the local-socket suite required host access, and GUI previews used a writable
`XDG_CACHE_HOME`.

Six hardware storage cases passed on the same Pro 9.0.6.8: right-hold,
left-toggle with secondary button, LT/RT activation, mouse radius, custom curve
plus inversion, and disable/clear-secondary. Every completed case restored the
original active slot and all four RAM blocks exactly. An A1 timeout before
commit interrupted the third case; abort/cleanup verified the baseline, and
only the four unfinished cases resumed after an independent baseline check.
Evidence: `work/apex6-gyro-20261108/readback/` and `readback-2/`.
Guided physical acceptance completed eight held-state phases across two
sessions, both exiting 0. Every phase, both final snapshots and both cleanup
snapshots matched the same original slot and all four RAM blocks. No test
process or temporary setting remains active. Raw evdev evidence and summaries
are in `work/apex6-gyro-20261108/physical/`, `physical-2/` and
`physical-results.json`.

| Check | Observation |
|---|---|
| Right stick, M4 hold | Full-travel output while held; inactive peak 121/32768 outside 150-ms transition windows |
| Right stick, M4 toggle | Three on/off pairs; output continues after activation release, inactive peak 201/32768 |
| Left stick, M4 hold | Selected left axes respond, right axes remain near center; focused repeat inactive peak 137/32768 and active peak 20831/32768 |
| LT and RT activation | Each trigger separately activates right-stick output; both release to near-center final state |
| Direction inversion | First rightward yaw reverses horizontal output; both upward-tilt trials reverse vertical output |
| Zero-output curve | With M4 held and pad moving, right-stick peak remains 121/32768, compared with full travel under the normal curve |

The initial left-hold recording included a brief 9034/32768 excursion after
release. It did not recur during the focused repeat with fingers kept clear of
the stick caps; its cause is unconfirmed. The trigger recording included one
brief 2729/32768 inactive excursion about thirteen seconds before the first
trigger pull; its cause is likewise unconfirmed. The second horizontal inversion
trial contained mixed motion, so only the first is clear directional evidence;
both vertical trials were clear. These are human movement checks, not calibrated
response measurements. Mouse output/window-radius behavior and precise nonlinear
curve shapes have storage verification only. No firmware workaround was added
for ambiguous observations.

### Macro editor

Added 2026-11-08. The current public [web macro page](https://space_station.flydigi.com/assets/MacroPage-BQP-6oDL.js)
matched the previous local capture. The current contract and configuration
codec were also downloaded and pinned for independent fixture execution.
The contract limits the editor to **10 definitions per layer and 32 actions
per definition**. The UI bounds repeat intervals to 0–10,000 ms; absolute
timestamps have a 16-bit millisecond ceiling. These editor limits are narrower
than the storage field widths and are not inferred firmware capacities.

`gpa6_profile.MappingConfig` adds `macros(layer=0)`, `macro(macro_id, layer=0)`,
`set_macro(macro_id, steps=None, macro_type=None, interval=None, name=None,
layer=0)`, `set_macros(definitions, layer=0)` and `clear_macro(macro_id, layer=0)`.
The layer arguments are keyword-only. `macro_limits` reuses `mapping.MacroLimits`
with native values; its step limit is per macro, not the shared Apex 5 budget.
All setters are atomic. `None` preserves a field; empty steps clear the body,
and an empty name removes that name. New definitions default to an empty
press-once macro with interval zero. Read/copy/no-op operations preserve the
original envelope and bytes.

Definitions use `macro_id`, `type`, `interval`, `name`, `steps`. `type` is one
of the four native strings, **not** the legacy numeric macro enum:
`press_once`, `press_loop_immediate`, `press_loop_wait`, `press_hold`.
Bindings remain independent typed macro targets in the selected layer. This
does not make the legacy Qt MacroModel or its key-based identity directly
compatible; GPA6 loading, routing and UI adaptation remain separate work.

Steps reuse the existing recorder's relative `delay` and `event` conventions:
`mapping.MACRO_PRESS == 1`, `MACRO_RELEASE == 0`. The wire values are the reverse
and are translated explicitly. A step carries either `key` or native `target`.
Gamepad keys, keyboard/modifiers, mouse buttons, consumer actions, trigger
values and stick vectors use the shared four-byte action codec. Recorder
`select`/`thl`/`thr` map to back/LS/RS, and LT/RT become linear targets.
Home has no supported target in the recovered codec and is refused. Macro,
layer, turbo and motor targets are not offered as macro steps merely because
the shared wire codec can encode them.

The timeline rejects negative/noninteger delays, duration overflow, repeated
presses and releases without preceding presses. Normal modes require all
pressed targets to be released; sticks may change direction while held but
must return to center. Hold mode accepts presses only and refuses sticks,
matching the UI's mode conversion constraints. Mode changes require callers
to supply suitable steps; the backend does not silently synthesize releases
or discard them. Empty definitions are valid, as in the web editor.

Untouched definitions, layers, zones, extension TLVs, header bytes and reserved
target bytes are preserved. Names patch only the selected v1.9 metadata record,
retaining the profile title and other raw names. Ambiguous IDs/names and malformed
selected metadata are refused. Unknown stored modes/events/targets remain
readable; name/interval-only edits preserve their body. `set_macros` can retain
unchanged opaque definitions. Names on v1.8 are explicitly refused rather than
discarded. The total metadata payload must fit one byte; oversized UTF-8 names
are refused without truncation or a partial edit.

Deletion removes only the selected definition and matching same-layer button
activators and trigger/stick zones. Remaining actions keep their raw bytes;
empty mapping entries are removed. Other layers with the same macro ID remain
intact. A pre-existing nested reference from another macro causes refusal.
This avoids dangling stick-zone references too; the examined web removal helper
only cleaned button and trigger-zone references.

`tools/flydigi-apex6` exposes `macros` and `macro ID`, repeated `--step`, a
shared-format `--steps-file`, `--mode`, `--interval`, `--name`, `--empty`,
`--copy-from`, `--clear`, `--bind`, `--layer` and `--save`. Creation plus binding
is one `gpa6_config.edit_ram` transaction with UUID/slot checks, full read-back
and exact-candidate rollback. Writes require `--experimental`; A4 persistence
rules are unchanged. No legacy write path or GUI allowlist was widened.

`tools/gen-apex6-macro-fixtures` executes pinned vendor code offline, without
importing the Python implementation. `tests/fixtures/apex6-macros.json` contains
43 complete-profile comparisons across v1.8/v1.9, both layers, all four modes,
all supported target kinds, timestamps, names, insertion, edits and deletion.
It also captures the web's sequence validator results and editor limits.
The 23 focused tests cover these plus reserved/unknown bytes, duplicate and
malformed data, atomic failures, binding cleanup, recorder compatibility,
guarded writes, lost commit ACK rollback and CLI opt-in.

Eight storage cases passed on Apex 6 Pro SKU 150, firmware 9.0.6.8:
all four playback modes with an M4 binding, step/name edits, a layer containing
ten definitions with one 32-step body, deletion with binding/zone cleanup, and
typed target bodies. Every case verified the full candidate and then restored
the original slot and all four RAM blocks exactly. Evidence is in ignored
`work/apex6-macros-20261108/readback/`. Storage verification is distinct from
the subsequent guided playback checks below.

#### Guided macro playback acceptance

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

### Stick and trigger response editor

`gpa6_profile.MappingConfig` wraps an XMUL blob with the existing profile
conventions: `blob`, `cfg_id`, `copy()`, `stick(side)`, `set_stick(side, ...)`,
`trigger_curve(side)` and `set_trigger_curve(side, ...)`. It is an independent
codec, not a subclass of the legacy flat-profile codec. Use the existing
`gpa6_config.edit_ram(ctrl, 5, transform, ...)` transaction to apply it. The
legacy device allowlist and legacy write functions remain unchanged.

The shared stick facade uses 0–100 percent deadzones, existing curve preset IDs
and 0–127 relative control points, so the current stick-model controls can be
reused. Moving a deadzone rescales existing midpoint input positions into the
new window and preserves their outputs. A single deadzone change is clamped
against the other boundary; explicitly setting both beyond 100 percent is
refused. Inversion and circular output only change their respective flag bits.
Choosing a preset resets the endpoints and curve shape, retaining the flags.
XMUL has no stored preset ID: the returned `type` is inferred from the geometry,
and choosing Custom alone keeps the current bytes and inferred type.

For exact Apex 6 coordinates, `response_curve(control, side)` returns
`{"start": (x, y), "end": (x, y), "points": [(x, y), ...]}` on a 0–255 scale.
`set_response_curve` accepts these fields as keyword arguments; `None` preserves
a field and `points=[]` clears active midpoints. Zero to two midpoints are
supported. Input coordinates must be ordered within the endpoints; equal input
coordinates are permitted for step responses, and output need not be monotonic.
The native curve is also included in `stick()`/`trigger_curve()` under `curve`.
The stick's nine-value `bank` is an interpolated UI preview on the existing
50–150 display scale (`bank_is_preview=True`), not a stored firmware sample bank
or measured response. The desktop Sticks and Triggers pages plot the stored
native points as a preview.

`set_trigger_curve(zero=..., end=...)` uses the existing 0–255 travel-window
convention and produces a linear response when the window changes.
`mirror_points=False` keeps the native output endpoints and midpoints, refusing
points stranded outside the new input window. Use `set_response_curve` for
explicit nonlinear edits. Supplying unchanged window bounds preserves the
existing curve exactly.

Missing extensions read as a full-range linear curve (round output for an absent
stick extension), following the vendor editor's defaults, with `present=False`.
Reads, copies and empty setters never create extensions. Actual edits can add a
TLV and terminator, including in v1.8 profiles with no tail. Existing reserved
bytes, unknown flag bits, unused midpoint slots, unknown TLVs and every other
layer/section retain their exact bytes. Duplicate selected TLVs, unsupported
lengths and invalid midpoint counts are refused for that response control;
inspection reports its decode error without preventing unrelated button edits.

The implementation has 24 independent before/after cases from the pinned vendor
encoder in `tests/fixtures/apex6-config.json`: v1.8/v1.9, both controls, both sides
and zero/one/two midpoints. `tests/test_apex6_response.py` also checks complex
layer preservation, reserved bytes, UI facade units, malformed data, CLI gating,
verified transactions, lost-commit rollback and exact restoration with the fake
pad. The Qt model suite also exercises existing `StickModel` controls and the
travel properties of `TriggerModel` over this facade. The native desktop
adapter handles editing and writes through the GPA6 profile package.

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

#### Guided physical response acceptance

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

### Lighting: RAM 4, LGHT v2

Command 7's LED protocol version (observed 10) is separate from the LGHT
body's version field (2), just as the mapping protocol and body versions differ.

| Body offset | Size | Meaning |
|---|---|---|
| 0 | 4 | ASCII `LGHT` |
| 4 | 2 | Version `u16`, exactly 2 |
| 6 | 4 | Payload length `L:u32` |
| 10 | 2 | Sum of bytes 0–9, modulo 65536 |
| 12 | L | Mode/configuration payload |
| 12 + L | 2 | Sum of the payload bytes, modulo 65536 |

Total bare-body size is `14 + L`. The payload begins with a mode byte:

| Mode | Meaning | Bytes after the mode, before optional vibration flag |
|---|---|---|
| 0 | Off | None |
| 1 | Solid | `R, G, B, brightness` |
| 2 | Breathing | `brightness, speed, colorCount`, then RGB triples |
| 3 | Gradient | `brightness, speed, colorCount`, then RGB triples |
| 4 | Streaming | `brightness, speed` |
| 5 | Default | `brightness, speed` |

An optional final byte is the vibration flag (0/1); absent means false.
The encoder emits it explicitly. RGB channels are 0–255; the editor accepts
brightness/speed 0–100 and one to eight colors for modes 2/3. Other trailing
bytes or unknown modes are refused for editing. Full encoded outputs for all
six modes, with both vibration states, are compared with independent vendor
fixtures in `tests/fixtures/apex6-config.json`.

## Apex 6 Pro hardware findings, 2026-11-07

The user confirmed the controller was connected through its receiver, with no
USB cable attached to the controller. The original "wired" label was an incorrect
reuse of Apex 5's connection enum. GPA6 mode 1 means receiver. A subsequent
direct-cable check with the receiver unplugged confirmed mode 0 means wired.
The UUID stayed identical and all configuration blocks matched across transports.
Unverified mode values remain unknown rather than inheriting the legacy enum.

The tested device reports SKU 150, USB `37d7:2502`, firmware `9.0.6.8`, format
versions `(22, 19, 10)` and feature bits `0x9f`. Its vendor collection uses
unnumbered 32-byte input/output reports: hidraw writes need a leading zero;
reads do not. Battery level is on a 0–10 scale, unlike Apex 5's 0–5 scale.
The device list now keeps each model's scale separately.

Captured descriptor, identity replies and initial RAM blocks are in
`tests/fixtures/apex6-hardware.json`. Local traces and before/after snapshots
are in ignored `work/apex6-hardware-20261107/` and
`work/apex6-acceptance-20261107/`.

Two assumptions in the first implementation were wrong: RAM 4 is LGHT lighting
and RAM 5 is XMUL mapping; and identical control requests within 100 ms are
silently suppressed. Repeated queries at 0/5/20/50 ms timed out; 100/200 ms
succeeded. The transport now spaces only identical GPA6 control requests by
100 ms. Legacy packets and the 8 ms waveform stream are unaffected. This also
fixes consecutive UUID reads when opening a UUID-selected controller.

The new editor implements the following recovered transactions:

| Command | Observed behavior |
|---|---|
| A0 | Global field/value write; ACK `[0, fieldId]`. Sleep time changed and restored, with all other global bytes preserved. |
| A2 | Select slot 0–3; 11-byte state ACK. Unsaved RAM survives both same-slot selection and switching away/back. |
| A4 begin | Request `[0, ramId, length:u16le, crc32:u32le]`; 10-byte v21 ACK `[op, status, ramId, slot, length:u16le, crc32:u32le]`. |
| A4 chunk | Request `[1, byteOffset:u16le, count:u8, data...]`, at most 16 data bytes. ACK length is the cumulative offset. Repeating the last chunk is idempotent. |
| A4 commit | Request `[2, length:u16le, crc32:u32le]`; ACK echoes length and CRC32. Full RAM read-back verifies the result. |
| A4 abort | Request `[3]`; successful ACK starts `[3, 0]`. Remaining target fields are not used. |
| A7 | Request saving the active profile with `[1, slot]`; ACK payload `[0]`. A modified 600 ms long-press timing survived A2 selection, which alone does not prove persistence. |

One mapping chunk initially timed out. The editor now retries a timed-out
offset-addressed chunk up to three attempts; begin and commit are not replayed.
A separate hardware probe confirmed that a duplicate chunk does not append
data twice. Six mapping edit/restore round trips then passed. The physical
M1-to-B check produced Linux `BTN_EAST` (305) press/release events from the
upper-right rear paddle. Solid lighting edits and restoration also read back
correctly. The timing edit was restored, saved and the slot reselected; all original
RAM blocks matched the starting snapshot afterward.

`gpa6_profile.py` edits XMUL v1.8/v1.9 mappings without rebuilding unrelated
sections: other layers, macros, trigger/stick zones, curves, metadata and
reserved bytes are preserved. `map` replaces one source's activators with one
simple gamepad target, or removes the override with `default`. Timing changes
touch only the two u16 fields and enclosing checksum. The fixture generator
also executes the independent vendor encoder on complex two-layer profiles
with macros and zones; tests compare complete edited bytes for both versions.

Writes are restricted to global fields and RAM 4/5. UUID/model/format checks,
slot fingerprints and advisory claims prevent common targeting mistakes.
After an ambiguous error, rollback is attempted only if the same device/slot
still contains our exact candidate bytes. An external edit is not overwritten.
A7 is explicit and addresses the current profile as a whole, but **A4 edits can
already persist without it**: the user restarted the controller and receiver,
and an A-to-B edit made without A7 was still present. Exact flash-write timing
is not established. The fake pad conservatively models persistence at A4 commit;
it no longer promises volatile previews or discard-on-selection. Lost A7 ACKs
are reported; read-back alone would not establish exact flash behavior.
Unplugging or a third-party writer can still prevent restoration.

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
Local mapping and center auto-adjust have only been verified by
write/read-back/restoration, accepted for settings support without further
physical checks. Third-party permission was subsequently tested as described
below. Stick/trigger response editing was subsequently added with independent
codec, fake-pad and guided physical-input coverage as described above. Diagnostic
snapshot import remains unavailable. Desktop configuration and native motor
editing were added later. [Desktop editor coverage](../gui/README.md#apex-6-routing) · [Native feedback](#native-vibration-and-trigger-scenes)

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
mode restoration remains unresolved. The default emulator accepts restoration;
a regression injects the observed refusals. With the native lifecycle described
below, it verifies unacknowledged trigger/grip disable and replay, claim release
and no profile writes or selections.

#### Native engine restoration investigation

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
exclusive claims and periodic identity/profile monitoring remain the Linux
routing layer. The separate explicit `Protocol.mode()` API still checks ACKs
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
for ACKs. Firmware acceptance and exact live-mode restoration remain unverified.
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
remain alongside them. All 23 backend scripts passed, including the Apex 5
regressions and 146 tests across the five Apex 6 suites. Logs are in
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

Regression verification at the acceptance commit: all 22 backend test scripts
passed. The subsequent takeover addition passed all four Apex 6 suites: 43
protocol/lifecycle, 28 snapshot, 23 captured-wire/editing and 27 USB DualSense
integration tests. The earlier GUI suites passed 762 model checks, 131 window
checks and 138 QML tests (none skipped). New tests explicitly
refuse Apex 5 in the GPA6 editors and leave legacy transport pacing unchanged.
An Apex 5 was not physically attached during this session; its preservation
claim is based on the existing software regressions, not a new hardware run.
