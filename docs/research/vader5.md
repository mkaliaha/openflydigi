# Vader 5 Pro GPA6 firmware replay

[Issue #13](https://github.com/mkaliaha/openflydigi/issues/13) · [Device guide](../guides/controllers.md#vader-5-pro) · [Legacy firmware boundary](../protocol/profiles.md#vader-5-pro-firmware-boundary) · [GPA6 reference](../protocol/gpa6.md)

On December 13, 2026, we replayed the Apex 6 configuration fixtures against
Vader 5 Pro **DeviceType 130, main 7.2.2.8**. We had no physical Vader.
The most important result for an editor is that **a matching RAM read can
describe a profile the controller did not activate**. The desktop and
[CLI](../reference/vader5-cli.md) now check proposed mappings before applying
them. [Backup, restore and editing](#guarded-configuration) are experimental.

## Which Space Station supports it?

Flydigi's [Windows updater](https://api.flydigi.com/pc/Update/software)
returned [Space Station 4.2.3.1](https://tencent-android.cdn.flydigi.com/PC/SpaceStation4.0/Flydigi%20Space%20Station_setup_4.2.3.1.exe)
for clients reporting either 4.2.2.3 or 4.2.3.1. The earlier saved Chinese
4.2.2.3 announcement directed upgraded Vader owners to the web editor and
described desktop support as future work. The 4.2.3.1 notes did not announce
that support. [Engine 5.0.2.12](xhaptics.md#release-evidence) is the separate
Windows xHaptics companion.

| Firmware catalogue | Version sent by client | Main chip sent | Main chip offered |
|---|---|---|---|
| [PC](https://api.flydigi.com/pc/Update/firmware) | 4.2.3.1 | 7.1.4.1 | 7.1.5.4 |
| PC | 4.2.3.1 | 7.1.5.4 | None |
| [Web](https://space_station.flydigi.com/api/Update/firmware) | 5.0.3.10 | 7.1.5.4 | 7.2.2.8, minimum app 5.0.0.0 |
| Web | 5.0.3.10 | 7.2.2.8 | None |

These are point-in-time POST responses. For software, send JSON
`{"version":"4.2.3.1"}`. For firmware, send
`{"device_code":"f5","device_id":130,"app_version":"5.0.3.10","main_chip":"7.1.5.4"}`
with the indicated versions. This does not establish the first GPA6 release
or support for DeviceTypes 144 and 145.

## What the web client does

- [Space Station 5.0.3.10 model table](https://space_station.flydigi.com/assets/index-CxBzM9Iw.js)
  lists C, Z and M1–M6, four rotary motors, takeover permission and XInput
  Home. It disables vibration-synced lighting. The [mainboard UI](https://space_station.flydigi.com/assets/MainboardRouteLayout-CeQq9UGA.js)
  and [trigger UI](https://space_station.flydigi.com/assets/TriggerBody-7Qzquvm1.js)
  gate screen, xHaptics and scene controls. Command 1 returns feature mask
  `0x27` (IMU, LED, Switch, trigger vibration). The trigger-vibration bit
  is separate from the trigger-haptic bit used by Apex editors.
- The [router](https://space_station.flydigi.com/assets/router-foWPtRSI.js)
  selects XMUL 1.10 from command 7 before writing, using the
  [codec](https://space_station.flydigi.com/assets/vendor-gpa6-codec-D1Sn7-uz.js).
  The [core](https://space_station.flydigi.com/assets/vendor-gpa6-core-BPfCX4IE.js)
  can use a CRC-guarded delta or a full transfer. This replay used full A4
  transfers. Web export stores mapping and lighting. Applying a local profile
  first reads the selected slot, keeps a local copy, writes lighting then
  mapping and compares decoded reads. Neither a CRC nor a decoded read
  establishes that the onboard mapping engine loaded the edit.
- The [macro editor](https://space_station.flydigi.com/assets/MacroPage-gQpW-ZsI.js)
  builds steps from host timestamps and raw input reports. That is a different
  path from recording a macro using only the controller.
- Web factory XMUL matches the image's 182-byte wrapped **1.8** mapping
  exactly, even though command 7 returns `(22, 110, 10)`. Web lighting uses
  mode 4, brightness 25 and speed 51. The image initializes mode 5, 80 and 50.
  The factory trigger records use mode 2 with `00 40 01` on both sides.
  The [vibration controls](https://space_station.flydigi.com/assets/VibrationSimpleWorkbench-Bx7DxvVi.js)
  use `00 40 06` when binding a trigger. Preserve original bytes on unrelated
  edits. Keep Apex defaults and haptic actuators out of this path.

## Mapping inventory

Each row counts fixture cases, including equivalent edits in different source
layouts. The first run sent the original 1.8, 1.9 or 1.10 bytes. The second
decoded each case, selected 1.10 and re-encoded it using the web codec.
A case passes here only if the expected bytes read back through A3 **and**
the queued mapping loaded. The Apex control runs the loader only.

| Fixture family | Cases | Vader original exact | Vader web 1.10 loaded | Apex 6 Pro 9.0.8.6 web 1.10 loaded |
|---|---:|---:|---:|---:|
| Activators and Shift | 56 | 54 | 50 | 52 |
| Macros | 43 | 43 | 43 | 43 |
| Gyro | 104 | 96 | 104 | 104 |
| Analog zones | 88 | 88 | 80 | 80 |
| Vibration curves | 160 | 160 | 160 | 160 |
| Mapping headers, edits and response curves | 28 | 28 | 28 | 28 |
| Mapping protocol 110 examples | 4 | 4 | 4 | 4 |
| **Total** | **483** | **473** | **469** | **471** |

In the original layouts, two sparse Shift profiles failed A4 commit with
status 4 and left the original mapping intact. Eight left-stick gyro profiles
loaded after the firmware replaced TLV 5 with tilt-stick TLV 33 and returned
1.10 data six bytes shorter. The strict writer correctly detected the changed
fingerprint. Do not ignore a mismatch to accommodate this conversion.

All 483 web conversions read back byte-for-byte on Vader. Fourteen failed
in the mapping task with result 5. The diagnostic reader retains the bytes
for all of them. Ten get a structural `decode_error`, four get
`decoded.activation_warnings`. These checks cover known failures, with no
general guarantee of active playback.

| Cases | Cause in 1.10 | Web behavior and editor implications |
|---:|---|---|
| 2 | Gamepad output 255 | [Disable](https://space_station.flydigi.com/assets/NativeOutputSwitchRow-B8qS1FqK.js) creates this binding. Apex 6 Pro accepts it and suppresses output. Vader rejects the whole mapping. Removing the override restores the default action, which is a different operation. |
| 2 | Explicit override with zero activators | The [web editor](https://space_station.flydigi.com/assets/triggerSourceMapping-B7UFtABv.js) normally removes a cleared entry. Preserve the difference when importing older data. |
| 2 | Layers 0, 1, 3 | Deleting Shift 2 can leave Shift 3 in place. Inserting an empty layer 2 preserves references and activates both profiles. |
| 8 | Zero-width trigger range and a layer-hold zone target | Fixing either alone still failed all eight. Correcting both loaded all eight. The [trigger editor](https://space_station.flydigi.com/assets/TriggerBody-fWDvOSyL.js) constrains the range when editing. These cases exercise older input to the codec. |

The offline Python conversion matched 473 web bodies, filled both Shift gaps
and rejected the eight zone cases. It preserves empty overrides and Disable
for diagnosis. The restorable Vader backup checks agreed with all 483
original results and all 483 conversions, including the eight normalized
profiles that could not be restored byte for byte. The shared Apex 6 and
6 Pro write path agreed with the 9.0.8.6 Pro loader on all 483 conversions.
The Apex 6 driver still refuses 1.8 on protocol 110.

### Onboard inputs and outputs

Both 1.10 loaders accept gamepad outputs 0–13 and reject 14–21. C, Z and
M1–M6 are **sources** 14–21 (physical mask bits 16–23). The same output
restriction appeared in turbo targets, macro steps and both trigger and
stick zones. The Pro loader accepts 255 in direct bindings, macro steps and
zones. Vader rejects it in all three. Both reject 255 in turbo actions and
both accept turbo intervals of 1 and 6553 units of 10 ms while rejecting
6554 and 65535. Both 1.9 templates in the K6 image accepted an M1
self-binding and an empty override. Both edits failed after conversion to
1.10. The shared editor checks the final mapping, including migration from
an older slot. Clear an extra button’s self-binding explicitly before saving.

For keyboard targets both loaders accepted usage IDs 0–254 with a zero
modifier mask. ID 255 failed with a zero mask but loaded with a nonzero mask
in button actions, macros and both zone types. The desktop uses the mask
to determine when 255 is available. USB keyboard output remains untested.

Raw third-party takeover lets a host consume extra inputs independently of the
onboard mapping. No takeover or virtual-pad support is implied by these tests.

For a concrete failure, first map M3 to X. Then change M3 to Y and disable
M1 in the same profile. A3 returned the new bytes, but simulated M3 still
produced X. Removing the M1 override and loading again produced Y.

On the upgraded Vader template all eight sources produced X through direct
mapping, press once, immediate loop, finish-current-loop, hold, and a toggle
activator on an immediate loop. These 48 checks compare every millisecond of
the internal button mask, including release. The toggle ran across the first
release and stopped on the second press. No host input events were measured.

On XMUL 1.10 the harness also followed four presses and releases of C
after Save and reboot. The Pro 9.0.8.6 loader and mapping engine gave the
same output masks for M1. Both loaders accepted all these bindings.

| Actions on one source | Simulated output |
|---|---|
| Toggle A, Toggle B | A stayed held through all four releases. Reversing the entries left B held. One Toggle alone alternated normally. |
| Two Single, Long or Double actions of the same type | Only the first target appeared. |
| Two While held, On press or On release actions of the same type | Both targets appeared and released. |
| Long press X with 120, 725 or 900 ms stored | X appeared 300 ms into the hold in every run. Vader compares elapsed time with the immediate 300 at `0x0802a8b6`. |
| Double press X with the same input sequence | A 50 ms window missed the pair. A 150 ms window triggered X. |

The editors prevent new duplicate Toggle and timed actions on these two
firmware versions. Diagnostics separate `playback_warnings` from loader
failures, so an affected binding can still be backed up and repaired.

With local mapping on, Turbo + extra key + A for 1.6 seconds remapped each
source to A. The legacy Turbo + M1 recording sequence with A and Y left an
M1 self-binding and no XMUL macro. We have no evidence yet for a standalone
recorder on this firmware.

The same two-button shortcut had different effects across layouts with local
mapping enabled. `tools/replay-vader5` exercised the shortcut handler, the
queued loader and the production backup reader.

- On factory XMUL 1.8, holding Turbo + M1 for 1.7 seconds and then repeating
  with M2 left two self-bindings. Both loads returned 0. Removing both
  overrides in one write produced the upgraded factory layout. Restoring
  the 1.8 recovery file reproduced all four original blocks and loaded again.
- On XMUL 1.10, each of C, Z and M1–M6 was first mapped to X. Holding
  Turbo and that button for 1.7 seconds wrote a self-binding into RAM.
  The loader returned 5 and the button still produced X. Holding Turbo,
  the same button and A together for 1.7 seconds replaced the binding.
  The loader returned 0, the button produced A and the active profile
  passed backup validation. This is an emulated [recovery option](../guides/controllers.md#local-mapping-on-vader-5-pro-7228).

### Analog zone playback

The loaders accepted all 60 mappings in each run. On Vader 7.2.2.8,
`tools/replay-vader5` applied, saved and reloaded each mapping in both
factory XMUL 1.8 and upgraded 1.10. On Apex 6 Pro SKU 150, 9.0.8.6,
it loaded the same 1.10 mappings directly. The mapping engines agreed
on both sides. Each interval below ended at 255.

| Input and mapping | Internal output |
|---|---|
| Trigger → X, starts 0–5 | Initially clear. Full travel pressed X. Returning immediately to rest left X held for the entire 1,000 ms observation. |
| Trigger → X, starts 6 and 250 | Full travel pressed X and returning to rest released it. |
| Trigger → X, starts 251–254 | X never appeared across all 256 Vader or 1,024 Pro input values. |
| Stick up → X in all three modes | Full travel pressed X at start 250 and failed to press X at starts 251–254. |
| Four stick diagonals → A, B, X and Y, start 64 | Each diagonal produced its own button only in `8way`. Neither `4way` nor `4way_overlap` produced any of the four buttons. |

These are playback limits. The reader keeps the original zone bytes and
reports `playback_warnings`. The desktop and CLI prevent new affected
zones and mode changes that would disable working diagonals. Existing
zones can be backed up, restored and repaired individually.

## Configuration and persistence

| Domain | Result |
|---|---|
| A0 global settings, RAM 1 | All 275 values in `GLOBAL_FIELDS` matched the expected 82 bytes, including every sleep byte, five boolean pairs, four report rates and five resolutions. |
| A4 lighting, RAM 4 | All 12 LGHT variants read back exactly, including both vibration flag values. Physical lighting and sync remain untested. |
| A4 mapping, RAM 5 | Includes layer-local macros. No legacy 172–174 store. A1 slot CRC16 covers mapping, so verify lighting and motors separately. |
| 0x53 area 0, RAM 6 | All 124 left/right changes matched the expected 64 bytes, covering off, binding and 60 scene payloads per side. Acceptance does not demonstrate motor output or justify exposing scene controls. |

A7 acknowledged before storage changed. Running the save task flushed the
80-byte global payload, first 32 motor bytes, wrapped lighting and wrapped
mapping to emulated storage. The next initialization read all four changed
blocks and played a C macro. Slots 2–4 retained their initial per-slot blocks.
Restoring the original settings and reloading reproduced all four original
blocks exactly. **Switching slots with A2 also persisted a pending mapping
without A7.** Its acknowledgement preceded the actual slot change. Do not
cycle slots for a read-only export.

The [mock](../../flydigi/mock/apex6.py) advances the queued tasks after
dispatch by default. With `FakeVader5(auto_advance=False)`, `run_tasks()`
lets tests separate the reply from storage. In replay, a reboot before
the save task lost pending changes. A2 echoed the destination with the
outgoing checksums. Its task persisted the outgoing slot index, globals,
lighting, mapping and the first 32 motor bytes. The destination index
became persistent on the next Save or switch. The [A1 checksums](../protocol/gpa6.md)
can change before the new mapping activates.

## Guarded configuration

Use **Devices → Configure…** or [flydigi-vader5](../reference/vader5-cli.md)
on DeviceType 130 with main 7.2.2.8, features `0x27` and command 7 formats
22/110/10. Selection reads only the active slot. Both the full backup
and the automatic recovery copy include any pending RAM changes and
the global settings shared by all profiles.

- Only the explicit slot selector sends A2. After verifying the outgoing
  recovery file, it rereads the source and checks RAM 5 length and CRC32
  one last time before sending one A2. The shared GPA6
  selector allows up to three A1 reads if the previous slot is still active
  or a reply times out. A different selection fails immediately. After a
  switch the Vader editor verifies the destination, controller identity,
  formats and unchanged global payload. It checks the outgoing slot's
  CRC16 in the A2 reply and again in A1 after the switch. An inactive
  factory slot can have no stored record and report zero in A1.
  It never retries or reverses A2.
- `openflydigi.vader5.backup.v1` contains raw blocks 1, 4, 5 and 6, the
  full padded UUID, mock flag, slot, device type, firmware tuple, feature mask,
  format versions and capture timestamp. A SHA-256 over the canonical JSON
  detects accidental changes. Restore requires matching source fields except
  the timestamp. A diagnostic snapshot remains useful for an unsupported
  profile and cannot be used for restore.
- `openflydigi.vader5.profile.v1` is the [portable library format](../reference/vader5-cli.md#switch-slots-and-copy-a-profile).
  It includes the source metadata, a name and blocks 4, 5 and 6. A copy
  preserves the destination globals, slot and all motor bytes outside the
  two trigger records. The target must match firmware, device type,
  formats, feature mask and mock status. Full recovery rules stay unchanged.
- A mapping edit converts 1.8 or 1.9 to 1.10. Other edits and restore keep
  the stored layout. The backup reader refuses the known non-restorable
  older layouts above and unsafe 1.10 bindings. Changes to globals use A0
  by field. A4 sends lighting before mapping. Motor changes use 0x53 area 0
  for one trigger at a time, allowing off and the observed `00 40 01` and
  `00 40 06` bindings. Scene records and changes to other global or motor
  bytes are refused.
- Before a write the editor compares the reviewed configuration to fresh
  RAM, exports a recovery copy to a new file and reads it back. It checks
  identity, active slot, other slots’ CRCs and all four blocks around each
  step. The Vader dispatcher accepted A3 reads during staging, so the writer
  repeats the comparison before A4 commit. The transport queries the
  expected RAM 5 length and CRC32 again just before sending a mutation,
  including rollback and A7. The expected bytes follow the direction of
  each step. An A4 abort can still discard a staged transfer after a remap.
  These checks narrow the race. The firmware has no atomic comparison
  and write operation.
- Each mutation enters the rollback journal after the final check and
  immediately before transmission. For A4 this means the commit packet.
  A begin or data packet only changes the staging buffer. On failure,
  rollback requires the exact expected state and the same controller and
  slot. An uncertain A7 leaves verified RAM in place. Check persistence
  after reconnect before deciding whether to restore.

The replay exercised the production writer at all five rotary grip levels,
then turned each trigger off and back on at level 3 while checking the other
side. A combined edit changed global settings, lighting, a named C → X
macro, gyro activation on Z and the right trigger. Dropping the last trigger
reply after its write exercised rollback both before and after the mapping
task ran. When both transfers finished before the task, the queued results
were 5 then 0. Both schedules restored all four blocks and stopped the new
macro. No Save followed the failed edit.

With local mapping enabled, replay completed Turbo + M2 + A while the
writer read RAM 6, after it had already read RAM 5. During staging, the
writer aborted the pending M1 → X change and kept M2 → A in RAM. When
the same gesture followed commit, both changes remained in RAM and
the writer withheld A7. Both paths required a reload.

When the pending edit was itself M2 → A, the shortcut produced bytes
identical to the proposal. Aborting before commit preserved those bytes
and M2 still produced A. A separate slot-switch replay injected the same
shortcut at three points. A change during the last source read stopped
A2. A change at dispatch appeared in the A2 reply and was already saved
to the outgoing slot. A change while the switch was queued was detected
by the post-switch check. All three required a reload. The recovery file
still described the original reviewed profile.

An XMUL 1.8 profile with custom curves and zones on both triggers loaded
successfully. Explicitly clearing both zone lists before conversion kept
both custom curves and produced a loadable 1.10 profile. A second 1.8
profile with linear curves loaded a zero-width left trigger zone, a
right trigger Shift target and a zero-width left stick zone in Shift 1.
Explicitly clearing all three before conversion produced a 1.10 profile
that loaded and read back exactly. The desktop can stage successive
repairs locally. Partial repairs cannot be applied. When the old
profile can migrate immediately, the desktop converts a copy first so
new curves and zones are authored in the 1.10 coordinate system.

A separate Apply activated the 17 ms macro. Save queued persistence, then
the storage task ran. A fresh initialization reproduced the edit and macro
playback. Restoring the original backup, saving and initializing again
reproduced the four factory blocks byte for byte. On each of slots 2–4,
the writer applied a Z → Y binding, disabled both triggers and turned off
lighting. Each slot retained the changes and played Y after initialization.
Restoring each recovery file reproduced the original slot after a second
initialization. The harness ran the production slot selector for each
switch, letting the first A1 return the old slot before running the
firmware event pump.

The replay also exported and reimported a named C → X macro from slot 4.
Switching to slot 1 persisted the slot 4 mapping without A7. The replay
set sleep to 17 minutes, copied the profile into slot 1 and saved it.
After initialization the macro played and the global sleep value was still
17. Restoring the destination’s recovery file removed the macro from slot 1.

A separate run connected the Qt model and device worker to the same
dispatcher. A synthetic recording stayed in the draft while Device and
Lighting wrote their changes. After binding C and applying, a library
copy from slot 1 to 4 retained the new global sleep setting and played
X after Save and reload. All seven automatic recovery files validated.

Desktop recording and the ten-second vibration test use the selected Linux
gamepad. A separate dispatcher run used synthetic evdev input and rumble
output. Recording produced a draft and the test requested a 150 ms rumble
effect. Recording processes each Linux input frame, preserving a 19 ms tap
even when both edges share a read. Before refreshing rumble the worker
checks the UUID and active slot. A switch during the first effect stopped
the next request. Both tests left all four blocks and emulated storage
unchanged. Physical input routing, rumble smoothness during these reads
and an onboard recording gesture remain unverified.

A separate run through a simulated unnumbered 2401 receiver and the same
dispatcher also passed Apply, Save, fresh load, C → X, restore and guarded
selection of all four slots.

## Remaining work for issue 13

1. Confirm receiver and wired report delivery, UID padding and reconnect on
   a contributor's 130/7.2.2.8. The image dispatcher accepts the 32-byte
   command with checksum at byte 31. Compact web request bytes followed by
   zeros failed direct dispatch. USB or receiver framing before dispatch is
   unresolved. The simulated unnumbered receiver covers the Linux adapter.
2. On a spare slot, check physical button and macro output, settings, lighting,
   gyro and vibration after reconnect. Verify recovery from a known backup.
   Investigate whether a standalone recording gesture exists.
3. Establish the first protocol switch version and check DeviceTypes 144
   and 145 before extending support.

## Reproduce

Use Python with Unicorn (tested with 2.1.4). The optional web comparison
uses Node.js. The tool has no HID or download path and checks each supplied
image and script against a pinned SHA-256. Keep inputs in ignored `work/`.

- [Vader main 7.2.2.8](https://api-web.cdn.flydigi.com/devicefirmwares/2026/12/02/OTA_F5_MH2113_Refactor_V7228_1130.bin)
- [Apex 6 Pro main 9.0.8.6](https://api-web.cdn.flydigi.com/devicefirmwares/2026/11/30/OTA_K6_MH2213_V9086_1130.bin)
- Web files, using their original names in one directory:
  [index](https://space_station.flydigi.com/assets/index-CxBzM9Iw.js),
  [codec](https://space_station.flydigi.com/assets/vendor-gpa6-codec-D1Sn7-uz.js),
  [contract](https://space_station.flydigi.com/assets/vendor-gpa6-contract-D9yOWhKz.js).

```sh
python3 tools/replay-vader5 work/f5-7228.bin
python3 tools/replay-vader5 work/f5-7228.bin --web work/web --apex-pro work/main9086.bin
```

[Replay harness](../../tools/replay-vader5) · [Web reference adapter](../../tools/vader5-web.cjs)

The Cortex-M images load at `0x08005000`. The harness initializes data and
SRAM, substitutes a synthetic serial number, stubs board services and logging,
and replaces the two low-level storage calls with an in-memory byte store.
It runs the Vader dispatcher at `0x0801de70`, observes the result of the queued
loader at `0x0801866e`, and steps the mapping engine at `0x080187f0`.
The Apex comparison uses `0x080248d0` and `0x08024904` directly. A separate
check supplies synthetic settings and stored headers to the Pro 9.0.8.6
image. Its A1 handler at `0x080184b8` and motor handler at `0x08018fb8`
matched the mock's 32-byte replies on all four slots and 11 motor requests,
including stop and refused replay commands. Firmware tasks are advanced
explicitly. This cannot measure USB, wireless delivery,
flash durability, scheduling latency, physical controls or actuator behavior.
