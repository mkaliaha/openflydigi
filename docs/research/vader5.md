# Vader 5 Pro GPA6 firmware replay

[Issue #13](https://github.com/mkaliaha/openflydigi/issues/13) · [Device guide](../guides/controllers.md#vader-5-pro) · [Legacy firmware boundary](../protocol/profiles.md#vader-5-pro-firmware-boundary) · [GPA6 reference](../protocol/gpa6.md)

On Vader 5 Pro **DeviceType 130, main 7.2.2.8**, a mapping can read back
byte for byte and still fail to activate. The desktop and
[CLI](../reference/vader5-cli.md) check proposed mappings before applying
them. [Backup, restore and editing](#guarded-configuration) are experimental.
The configuration tests below use firmware replay.

## Wireless input

In [a Windows 11 hardware test](https://github.com/mkaliaha/openflydigi/issues/13#issuecomment-7683096150),
a controller on 7.2.2.8 with RF 1.0.4.8 and receiver 0.4.8.5 reported
configuration versions `22/110/10`, matching the emulator. Over 2.4 GHz,
the button mask briefly cleared 42 times during held inputs. A game can
interpret each drop as a release followed by another press.

Of 193,015 wireless motion reports in two idle captures, 1,452 failed
the checksum. A total of 1,274 reports had a zeroed tail, including 15
that passed the checksum. The wired capture showed zero such reports out
of 41,143. Lowering the USB report rate to 500 or 125 Hz did not resolve
the wireless problem.

[RF firmware replay](https://github.com/mkaliaha/openflydigi/issues/13#issuecomment-7683838797)
reproduced an overwrite of the controller's shared transmit buffer.
This could explain the malformed reports. The exact timing on physical
hardware remains unconfirmed.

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

## Paired native command checks

[Local firmware acceptance](../development/testing.md#local-firmware-acceptance)
compares the Vader 7.2.2.8 dispatcher with the Apex 6 Pro 9.0.8.6 command
handlers. The Pro test seeds synthetic active RAM. Both use simulated
peripherals and storage. These results apply to the pinned images only.

| Observation | Result on both builds |
|---|---|
| A0 global settings | All 275 field/value cases updated the expected RAM 1 bytes and matched the A1 global checksum. |
| A4 staging | Full A3 reads and fingerprint checks left 12 lighting records and one mapping committable. Aborting at Begin, first chunk or final chunk left both RAM and storage intact, even after a late commit attempt. |
| A2 | The immediate response named the destination with outgoing checksums. A1 and A3 still showed the old slot. Advancing the task saved the outgoing mapping and lighting without A7 and loaded the destination. |
| A7 | Supplying a stale slot still returned success. The task saved the **active** slot. RAM 1's 80-byte payload followed the controller across slots. The first 32 motor bytes were slot-local. |
| Lighting and triggers | Both stored both sync flags and 124 trigger records including scene payloads. Storage alone cannot verify physical sync or actuator output. |

The area-1 linear grip stream selector (0x53, target 0x12, mode 2)
changed grip RAM on Pro and was rejected on Vader. Keep the hardware
capability checks even where command payloads look interchangeable.

## Mapping inventory

Each row counts fixture cases, including equivalent edits in different source
layouts. The first run sent the original 1.8, 1.9 or 1.10 bytes. The second
decoded each case, selected 1.10 and re-encoded it using the web codec.
A case passes here only if the expected bytes read back through A3 **and**
the queued mapping loaded. For converted web inputs the Apex control runs the loader only.

For the original layouts the local acceptance suite now also drives the
9.0.8.6 Pro A4 handler with the same 483 mappings. All 483 were byte-exact
after A7, switching to the next slot and switching back. The Pro mapping
loader accepted every returned record in a separate call. The Vader
dispatcher retained and activated all 473 exact records across the same
round trip. This comparison uses emulated storage and explicitly advances
the firmware tasks. It does not measure power loss or physical flash.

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
Retargeting the first of two Toggles to keyboard usage 4 left that usage
held for all 400 final idle ticks after four presses. Replacing it with
Turbo X produced X on 200 of those ticks. Repairs may remove duplicates
one at a time while keeping the remaining actions in their original order.

With M1 holding Shift 1 and M3 emitting A, B and X in layers 0, 1 and 2,
an M2 Hold or Toggle Shift 2 binding in layer 1 left M3 emitting B.
The same M2 binding on Base could select Shift 2. A nested action to
return to Base was also ineffective.

Missing Shift overrides did not inherit Base edits on XMUL 1.10. On Base,
A, LB and M2 each produced X and an LT zone from 64 to 180 produced Y.
With M1 holding Shift 1, A and LB produced their native outputs. M2 and
the LT zone produced no button output. Releasing M1 restored the edits.

Both images also accepted mappings that outlasted the physical input.
With a 50 ms Turbo interval, On press, On release and Single press each
produced X on 500 of the last 1,000 idle ticks. While held produced none.
For Hold Shift 1 on M1, On release and Single press alternated between
Shift and Base on successive releases. In six cycles with M3 mapped to A on
Base and B on Shift, M3 produced B, A, B, A, B, A after release. With
While held, only the M3 tap during the hold used Shift.

For Toggle Shift 1, the harness pressed M1 for 99 ms every 600 ms and
sampled M3 (Base A, Shift B) during each press and twice after release.
On release and Single press both gave A during each press and B after
all six releases. While held gave B, A, B, A, B, A after release.
Toggle paired with Toggle Shift gave B, A, A, B, A, A. Adding Long press
X to Single press → Toggle Shift allowed an 80 ms tap to enter Shift
and a 400 ms hold to emit X and return to Base. The editors explain
these behaviors and refuse On release → Toggle Shift, which re-entered
Shift even after a long hold.

On both images, Long press and Double press with Toggle Shift 1
returned to Base on the next button down and re-entered Shift when
the gesture completed. Two qualifying gestures followed by one short
tap gave B, B, A after release. The editor explains this behavior and
allows both bindings.

Five simultaneous While held actions on one source produced all five
ordinary gamepad buttons, the first two Turbo buttons, the first four
press-once macros, the first three keyboard usages or one consumer key,
depending on the target type. Reversing the order changed which Turbo,
macro and keyboard outputs appeared. These observations concern concurrent
playback. They do not limit how many definitions a profile can store.

Long press shared the same resources. With two While held Turbo buttons,
a third Turbo on Long press never appeared during a 600 ms hold. With
four simultaneous press-once macros, a fifth on Long press played if
the first four released at 299 ms and failed at 300 or 500 ms. At 500 ms
an On press or Toggle fifth macro also failed.

Four press-once macros can also crowd out a fifth on release. On both
images, four 20 ms macros bound to While held or On press prevented
the fifth from starting on a 20 ms hold. It played after 21 ms.
With 500 ms macros a 100 ms hold missed the fifth and a 501 ms hold
played it. These cases covered On release and Single press. With
While held and immediate-loop or hold playback, releasing the source
freed the slots in time. The editor gives conditional timing advice.

Four On press or On release keyboard actions with usages 4–7 emitted
4–6. Four simultaneous macro presses gave the same result. Two simultaneous
consumer presses produced only the last ID. The same limits applied when
the last key came from a macro and the rest were direct bindings. With
On press 4 and While held 5–7, the held keys occupied all three positions.
Diagnostics check overlap on one source, including the first sequence of
each macro. They do not model every loop or combination of sources.

An On press pulse lasted 19 ms. With M1 held for 125 ms and a macro
delaying X by 18 ms, hold mode and immediate-loop mode produced one X
frame. Delays of 19 or 50 ms produced none. Once and finish-current-loop
mode both produced all 25 programmed X frames at each delay.

In Hold mode, X Press at 0 ms and X Release at 10 ms played for the full
10 ms under the same pulse. Adding B Press at 15 ms gave B for just 4 ms.
With While held, B lasted until M1 was released at 120 ms.

At Space Station's 32-event recording limit, 15 X taps followed by
simultaneous A and B presses left no time for the last chord. Both images
played only the X taps in Once and both loop modes. In Hold mode the
recorder puts all presses at 0 ms. Sixteen A/B pairs produced a single
A+B hold until release. A copy with a new ID repeated these results.

A macro moving the left stick to +127 at 0 ms and issuing Release at
−40 at 20 ms moved from +32512 to center. Changing Release to Press
produced −10240 until the centered Press at 40 ms. A two-step Vader
macro with +127 on both Press and Release also centered at 20 ms.
Backup and restore validation preserves those stored coordinates.

A trigger Press at zero produced no movement at rest and overrode a held
trigger with zero. A Press at 127 gave 127 on Vader and 508 on Pro.
Release restored the input sample (0 or 120 on Vader, 0 or 480 on Pro)
even when the stored Release value was 255.

A synthetic tilt sample also distinguished firmware-default activation (continuous),
an empty activation list (no motion) and an M1 hold (motion only on M1).

Only consumer IDs 0–12 and 100–112 changed the internal output in a sweep
of all 256 IDs. Keyboard usage 0 without a modifier produced no output.
Pressing and releasing X at the same macro timestamp produced no pressed
frame. A 1 ms release delay produced one tick in press-once mode.
Two 20 ms taps of X with the second Press at the first Release produced
one continuous 40 ms hold. A 1 ms gap separated the two taps. USB
delivery and the minimum reliable delay on a host remain unverified.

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

The loaders accepted all mappings in the zone sweeps. On Vader 7.2.2.8,
`tools/replay-vader5` applied, saved and reloaded each mapping in both
factory XMUL 1.8 and upgraded 1.10. On Apex 6 Pro SKU 150, 9.0.8.6,
it loaded the same 1.10 mappings directly. The mapping engines agreed
on both sides with the default response. Each interval below ended at 255.

| Input and mapping | Internal output |
|---|---|
| Trigger → X, starts 0–5 | Initially clear. Full travel pressed X. Returning immediately to rest left X held for the entire 1,000 ms observation. |
| Trigger → X, starts 6 and 250 | Full travel pressed X and returning to rest released it. |
| Trigger → X, starts 251–254 | X never appeared across all 256 Vader or 1,024 Pro input values. |
| Stick up → X in all three modes | Full travel pressed X at start 250 and failed to press X at starts 251–254. |
| Four stick diagonals → A, B, X and Y, start 64 | Each diagonal produced its own button only in `8way`. Neither `4way` nor `4way_overlap` produced any of the four buttons. |

With a 64–255 trigger zone, Vader released X when the curve started at
output 58. At 59 and 64 it kept X held for 1,000 idle ticks after full
travel. The Pro released X in all three cases. On both controllers a
peak output of 68 never pressed X and 69 did.

On Vader, a decreasing response can release above the zone. For 64–180
→ X, a rest output of 185 left X held and 186 released it. For a curve
falling from 255 to 0, an end threshold of 250 released and 251 held.
The upper release margin is strictly greater than 20 native units,
with 255 expanding to 1023. After priming the high side, a step down
to 175 entered the 64–180 zone and 176 missed. With a 255 to 0 curve
and a stop of 180 on both sides, starts of 0 and 5 kept X pressed at
full squeeze and 6 released it. Returning to rest released X for all
three starts on Vader. The Pro treats physical zero as zero output
and kept X pressed at rest for starts of 0 and 5. The editor checks
for a reachable entry on the appropriate side of rest.

For a stick up zone starting at 150 and a peak of 128,
input (0, 32767) missed but (20000, 32767) activated X. The second sample
lies outside the inscribed circle. Whether the hardware sends such a sample
is unverified, so the stick curve warning is advisory.

Both engines compare 10-bit trigger values. A curve coordinate of 255
expands to 1023. Other coordinates use four times the stored value.
The firmware stores the segment slope in signed 16.16 fixed point before
multiplying by the input distance. With midpoints (124, 121) and (130, 189),
Vader input 127 gives 619 internally. Rounding just once would give 620.
The 150–155 zone never fired on Vader but did on Pro. With midpoints
(120, 120) and (132, 197), the 132–134 zone fired at Vader input 123.

Vader samples 256 input values and the Pro samples 1,024. For a 64–180
zone, an upward sweep entered at 69 and a downward sweep re-entered
at 175. Entry from above required an output greater than five. The
step (64, 0) to (64, 255) skipped the zone entirely. Replacing the
second node with (65, 255) still missed on Vader but worked on the Pro.
With (64, 180) both produced X on the first full pull. On pulls two
through four both missed. Changing 180 to 175 restored repeated hits.
Both engines retain a filtered position with a 20-unit margin. An inactive
trigger can skip samples below 24 native units, so a return to rest can
leave that position unchanged. The editor checks two full sweeps with
the zone alone for advice. A different pull or another active zone can
change the result. The editor checks reachability separately.

On the Pro, the initial dead zone includes the first input even when a
second node shares it. With (64, 0), (64, 185), (100, 255), the response
stayed at zero through native sample 256 and then reached 741, skipping
the 64–180 zone. Moving the second node to (65, 185) restored activation.

Equal Start and End inputs bypassed the entire stick or trigger curve
on both images. On Vader a trigger curve from (127, 255) to (127, 80)
left X held for 1,000 ticks at rest after pulling through a 0–180 zone.
Changing the final input to 128 restored release. The editor keeps the
stored coordinates and checks the effective linear response for a
collapsed window.

With the curve (0, 0), (126, 0), (128, 179), (255, 146), a gradual
full squeeze and release missed a 147–149 zone on both engines. Jumping
from rest to 228 on Vader or 912 on Pro activated it. Widening the zone
to 147–151 or reducing the final output to 140 restored activation on
the gradual sweep. The editor warns about this case and permits the edit.

On XMUL 1.10 the native output suppression flag alone left the trigger
or stick value intact. Adding one 64–180 zone suppressed the native value
even at 32 and 255. At 120 the mapped button still appeared.

The reader keeps the original zone bytes and reports `playback_warnings`.
The desktop and CLI prevent new unreachable zones and mode changes that
would disable working diagonals. Existing zones can be backed up, restored
and repaired individually.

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

Without A2 or A7, the task at `0x08022108` stored the edited lighting,
mapping and global settings after 10,000 calls and the persistent trigger
record after 30,000 calls. The stored bytes matched the A7 run. These are
emulated task counts. Physical write timing remains unverified.

The [mock](../../flydigi/mock/apex6.py) builds synthetic defaults from the
7.2.2.8 field values. These include the command 1 version tuple, a 182-byte
XMUL 1.8 mapping, stick centers at 13/255, LB gyro activation and asymmetric
level-3 grip curves. `FakeVader5(sparse=True)` supplies a 46-byte mapping
without the optional extensions. The [paired replay](../../tools/firmware_acceptance/parity.py)
checks the mock against the image for all 483 originals and 448 additional
old gyro records. The additional sweep yielded 216 conversions and 232
refusals. Both native images accepted a saved scene record. Only Pro
accepted the tested linear grip stream. Acceptance of bytes alone gives
no evidence of physical scene playback or of a matching motor on Vader.

The mock advances queued tasks after dispatch by default.
With `FakeVader5(auto_advance=False)`, `run_tasks()`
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
  recovery file, it rereads the source and rechecks the slot, length and
  CRC32 of all four RAM blocks before sending one A2. The shared GPA6
  selector allows up to three A1 reads if the previous slot is still active
  or a reply times out. A different selection fails immediately. After a
  switch the Vader editor verifies the destination, controller identity,
  formats and unchanged global payload. It checks the outgoing slot's
  CRC16 in the A2 reply and checks any nonzero outgoing CRC16 in A1 after
  the switch. Zero in an inactive slot is ambiguous. A clean factory slot
  had no stored record. An edited profile with a left trigger midpoint of
  (138, 189) and a 329 ms double-press window had a stored record with
  CRC16 zero. Both switched back byte-for-byte in the replay. The editor
  keeps the recovery copy and verifies the active destination in both cases.
  It never retries or reverses A2.
- [Full backups](../../flydigi/storage/gpa6_packages.py) use
  `openflydigi.gpa6.backup.v2` with scope `vader-backup`. They contain
  raw blocks 1, 4, 5 and 6, the
  full padded UUID, mock flag, slot, device type, firmware tuple, feature mask,
  format versions and capture timestamp. A SHA-256 over the canonical JSON
  detects accidental changes. Restore requires matching source fields except
  the timestamp. A diagnostic snapshot remains useful for an unsupported
  profile and cannot be used for restore.
- The [portable library format](../reference/vader5-cli.md#switch-slots-and-copy-a-profile)
  is `openflydigi.gpa6.profile.v2` with scope `vader-profile`.
  It includes the source metadata, a name and blocks 4, 5 and 6. A copy
  preserves the destination globals, slot and all motor bytes outside the
  two trigger records. The target must match firmware, device type,
  formats, feature mask and mock status. The reader also accepts
  `openflydigi.vader5.backup.v1` and `openflydigi.vader5.profile.v1`.
- A mapping edit converts 1.8 or 1.9 to 1.10. Other edits and restore keep
  the stored layout. The backup reader refuses the known non-restorable
  older layouts above and unsafe 1.10 bindings. A4 returned status 4 for
  each synthetic 1.8 or 1.9 profile with extension 33, 34 or 35. All three
  1.10 controls loaded. Preflight rejects these mixed records before any
  settings or lighting write. Changes to globals use A0
  by field. A4 sends lighting before mapping. Motor changes use 0x53 area 0
  for one trigger at a time, allowing off and the observed `00 40 01` and
  `00 40 06` bindings. Scene records and changes to other global or motor
  bytes are refused.
- Before a write the editor compares the reviewed configuration to fresh
  RAM, exports a recovery copy to a new file and reads it back. It checks
  identity, active slot, other slots’ CRCs and all four blocks around each
  step. Each step's full read-back also serves as the next step's preflight.
  The Vader dispatcher accepted A3 reads during staging, so the writer
  repeats the comparison before A4 commit. Its final A1 check replaces
  the generic slot query here to avoid the native transport’s 100 ms
  wait for an identical request. The transport rechecks all
  four RAM fingerprints just before each mutation, including rollback
  and A7. The expected bytes follow the direction of each step. Both
  the writer and slot selector query RAM 5 last to detect late local
  remaps. An A4 abort can still discard a staged transfer after a remap.
  These checks narrow the race. In both replay and the mock, a switch
  after the final check left A4 staging intact. Commit changed the newly
  active slot and identified it in the reply. The writer detected this
  only after the change. A7 accepted the old slot number and the queued
  task saved the active slot. The firmware has no atomic comparison and
  write operation.
- Each mutation enters the rollback journal after the final check and
  immediately before transmission. For A4 this means the commit packet.
  A begin or data packet only changes the staging buffer. If a disconnect
  interrupts staging before any mutation, the desktop waits for the worker
  to finish and rechecks the full baseline before resuming the draft.
  Rollback requires the exact expected state and the same controller and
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

Intervening dispatcher edits changed sleep from 15 to 28 during a
proposed change to 17, and from 17 to 28 during rollback after a lost
A0 reply. Both runs left 28 in RAM. Separate edits to each of globals,
lighting, mapping and motors during the last identity reads stopped both
A2 and A7 before transmission. The recovery copy and simulated restart
retained the original configuration in all ten runs.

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

The vendor migration guard requires an identity curve on a trigger
with zones. In a separate 1.8 example, resetting the left trigger from
(10, 0)–(235, 255) to (0, 0)–(255, 255) before conversion preserved its
30–192 → X zone through a guarded write, Save and reinitialization.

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
even when both edges share a read. The original run checked the UUID and
slot at each rumble refresh. Both tests left all four blocks and emulated
storage unchanged. The shared GPA6 test now checks the UUID and slot before
each hold and polls the open descriptor during the hold. A profile shortcut
on the pad can go undetected until the next hold. Physical input
routing, rumble smoothness and an onboard recording gesture remain unverified.

A separate run through a simulated unnumbered 2401 receiver and the same
dispatcher also passed Apply, Save, fresh load, C → X, restore and guarded
selection of all four slots.

## Remaining work for issue 13

1. Confirm receiver and wired report delivery, UID padding and reconnect
   on Linux with DeviceType 130 and firmware 7.2.2.8. The image dispatcher accepts the 32-byte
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
