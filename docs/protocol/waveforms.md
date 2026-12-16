# Apex 6 screen and motor protocols

[Real-time packet](#recovered-real-time-packet) · [GPA6 configuration](gpa6.md) · [Evidence and versions](../research/apex6.md#evidence-and-versions) · [User guide](../guides/apex6.md#apex-6-screen-uploads)

## Screen upload compatibility with Apex 5

The xHaptics Engine **5.0.1.4** and its bundled `FirmwareConsole.exe` and
`FirmwareLibrary.dll` use the same screen-resource bootloader as Apex 5.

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

Both routes check the result byte and opcode, the echoed erase address
and the echoed write address and declared length. The picture base must
align to a 4,096-byte sector and the entire erase range must fit in the
32-bit address space. A rejection stops the transfer. Reset is sent once,
only after all writes were acknowledged. Its reply can be as short as
two bytes. Losing the connection or the reply during reset leaves completion
uncertain. These are host-side checks. The [paired bootloader tests](../../tests/test_apex6_screen.py)
simulate failures on both routes.

The shared uploader retains these differences:

1. Upgrade entry is still command **31 / 0x1f**, payload **4**, but the engine
   uses GPA6 framing: a 32-byte report with checksum at byte 31. Offline Unicorn
   execution of the native encoder at RVA `0x218a90` exactly matches
   `gpa6.frame(31, b"\x04")`. The existing `screen_ota.enter_upgrade_mode` uses
   the legacy report-ID/envelope and checksum placement instead.
2. The bundled updater encodes the actual final write length. For one 25,604-byte
   frame the last payload is 29 bytes, with packet/data length fields **38/29**;
   our Apex 5 path retains **64/55** even for this short tail. This is a newer
   uploader difference, not proof that Apex 6 firmware rejects the older form.
3. The Apex 5 route waits for a quiet period after each reply and makes a
   single attempt per command. The Apex 6 route buffers fragmented or
   coalesced replies and can retry the identical packet up to three times
   if it receives no matching acknowledgement before reset.

Separately, the LCD interface uses GPA6 `0xAC/0xAD` and reports
`defaultAnimationEnabled` and `statusBarResident`; no brightness field appears
in this interface. The captured web page exposes only the animation-display
toggle and describes disabling it as stopping playback while retaining the
material and settings. Its precise physical effect on Apex 6 is unverified;
do not infer it from Apex 5's misleading `OffScreen` name or measured behavior.
These flags are documentation only. OpenFlydigi has no Apex 6 controls for
them and uploads do not depend on them.

`application.screens.upload_screen` uses the shared panel
codec and `screen_ota` transport. `tools/flydigi-screen show/animate/send` accept
`--experimental-apex6` with an explicit device selector and wired identity
check. The handoff from HID to serial is bound to the physical USB port and
checked again on the open descriptor. Recovery requires an explicit FFAA:5555
`--port` instead of a UUID; bootloader mode has no readable controller UUID.
No arbitrary tty or different-controller fallback is used. Inputs are checked
before upgrade entry: 1–150 exact frames and 1–2500 ms intervals. Interval
rounding matches the web editor's hundredths-of-a-second encoding. The legacy
serial route rejects more than 255 frames before entry.

The [screen tests](../../tests/test_apex6_screen.py) cover four independently
generated complete vendor packet sequences (1, 2, 5 and 150 frames; 74,558 packets), invalid input,
model/UUID/wired/USB-path checks, short tails, result/echo failures, bounded
retries, fragmented replies, disconnects and explicit restart. Reproduce the
fixture with `tools/gen-apex6-screen-fixtures` and a .NET 10 SDK plus the pinned
extracted assemblies. The generator invokes the vendor packet builder on an
uninitialized object without opening hardware or importing our protocol code.
Normal tests need neither vendor binaries nor .NET.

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
checksums. The local acceptance record in `work/desktop-screen-20261202/`
is excluded from the repository.

On December 14, 2026 a wired Pro (SKU 150, firmware 9.0.8.6) completed a
handover-only test. On the same chipset port where Apex 5 discovery timed
out, the wired HID disappeared after 0.16 s and the screen tty appeared
after 0.82 s on the original USB path. The driver matched it after the
five-second settle. This test stopped before opening the serial port.
After a power cycle the UUID, active slot, format versions, global settings,
mapping, lighting and motor bytes matched the original read-only backup.

Local evidence: `work/apex6-screen-investigation-20261108/` contains extracted
assemblies, decompiled sources, native disassembly,
`upgrade-packet-comparison.json`, serial captures, before/after snapshots and
`hardware-results.json`. The bundled console SHA-256 is
`d0c8cae1569f434e6b67a9555e08da520c8a6c7d750cd47092174ee4ea761b80`;
the extracted library SHA-256 is
`6849f125abb3e07eced6bc1be450ecc1b21b7eb6b6930790cd849246d090a135`.
Vendor implementation files remain ignored and must not be committed.

### Stock LCD animations

[Flydigi Space Station](https://space_station.flydigi.com/assets/ControllerScreenBody-DtBG2Bik.js)
selects the stock file by DeviceType. The base Apex 6 and standard Pro
share a file. Each special edition has its own.

| DeviceType | Stock file | Frames | Bytes | SHA-256 |
|---|---|---:|---:|---|
| 149, 150 | [Apex 6 and standard Pro](https://space_station.flydigi.com/assets/default_screen_image_149-CKZaevgU.bin) | 137 | 3,507,748 | `f755eb27942f028ac1d4b52d300005282f253768278718cc1be3e563d7178b3e` |
| 152 | [Pro Phantom Blade Zero (PBZ)](https://space_station.flydigi.com/assets/default_screen_image_152-DseUPZv5.bin) | 11 | 281,644 | `39a2b31768ae3af88c339e8283aa27ffb9cd1d27f6d5ce785c8acdff106a49f6` |
| 153 | [Pro Zenless Zone Zero (ZZZ)](https://space_station.flydigi.com/assets/default_screen_image_153-jnkQHoFE.bin) | 109 | 2,790,836 | `ef514d3cea9a220e9baae5a1eb3296870964aa057172d87890102baecdb59034` |

The files contain only frames. On December 16, 2026 the web client supplied
**40 ms per frame** for all three stock restores. The
[upload request](https://space_station.flydigi.com/assets/index-DLutIhwW.js)
carries one `frameInterval` for the whole animation. The November 7 capture
and the standard Pro hardware test above used 100 ms per frame.

OpenFlydigi defaults to 100 ms for `.bin` files. The
[restore instructions](../guides/apex6.md#apex-6-screen-uploads) show how to
select 40 ms. The [Apex 5 restore path](../../PROTOCOL.md#apex-5-stock-animation-timing)
passes a different value to the updater even though the standard models
share the same file.

`tools/flydigi-screen check` decoded and re-encoded every frame of all three
downloads byte for byte. Upload and display on both special editions still
need physical testing.

## Recovered real-time packet

The ordinary streaming path builds a **32-byte private frame** and passes it to
Windows HID as a **33-byte write with a leading zero report-ID placeholder**.
The Apex 5 transport includes report ID 3 in its 32 bytes. GPA6 on Linux
uses the report layout in the device descriptor.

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
the separate game-trigger translator. During FH6 Enhanced playback on Pro
firmware 9.0.8.6, the Linux XInput gamepad reported intermediate values,
full press (255) and release (0) on each trigger.
[Physical run](../research/xhaptics.md#horizon-data-out-replay)

Mode command **0x53 / 83** now takes `[area, target, mode, ...params]`, confirmed
in both web and native code. The engine's general motor-setting API checks ACK
errors, but its separate session-cleanup routine does not: it reads persistent
motor mapping through 0xA3 and attempts to replay it using writes alone. This is
not proof that firmware accepts restoration. See the
[restoration investigation](../research/apex6.md#native-engine-restoration-investigation) for the
observed refusals and the distinction between stopping output and restoring
the saved live modes.

The [5.0.2.12 Horizon replay](../research/xhaptics.md#horizon-data-out-replay)
also produced mode 3 with parameters `06 40`. Every 8 ms the engine computes
each trigger block's peak absolute distance from 128. Peaks of 0 or 1
are inactive. Two inactive blocks disable the column. Identical active
blocks select both triggers. Otherwise the stronger block wins, with RT
winning equal peaks. Selection runs again for each packet, even when both
pedal positions stay fixed. In 5.0.2.12 the racing builder also fills the
left and right grip bytes on a controller whose linear-grip enable bits
are clear. Software setup and the transition to native rumble during
sustained water have distinct ordered `0x53` sequences.
[Horizon motor tick and mode changes](../research/xhaptics.md#horizon-telemetry-effect-trace)

**Selector limitation on Pro firmware 9.0.8.6.** With the trigger column
enabled, the firmware routes its samples to both trigger paths. The two
low bits encode the sender’s intent. A released trigger can remain quiet
even though both paths receive the waveform. The grip columns remain
separate. [Firmware and physical checks](../research/apex6.md#trigger-routing-on-pro-firmware-9086)

## Independent trigger presets

The DualSense relay uses volatile command `0x53` with area `01`. Target
`00` selects LT and `01` selects RT. The table shows payload bytes after
the GPA6 header. The relay uses these forms on both Apex 6 models.

| Payload | Action |
|---|---|
| `01 side 04 00 strength frequency threshold` | Arm a repeating cue on one trigger. |
| `01 side 04 01 strength 01 threshold` | Arm a one-shot cue. The relay uses `01` in the third parameter byte. |
| `01 side 00` | Clear the runtime effect for that side. |
| `01 02 00` | Clear both trigger overrides. |

The trigger firmware compares travel to the last parameter. On the tested
Pro, release must cross below the activation threshold minus ten counts.
A threshold of ten or less can leave the trigger latched. The relay’s
minimum of 32 is a tuning choice. Mode 4 is independent of the grip stream.
A Pro can continue receiving grip-only `0x57` packets with control `98`.

The `0x53` reply identifies the command and status. It carries no target,
mode or preset bytes. A timeout alone cannot establish whether the pad
applied the command. See [relay timing and input recovery](../development/apex6.md#trigger-feedback).

## Streaming and validation

The rotary path in `flydigi/haptics.py` combines the two channels into low-
and high-frequency energy. The legacy USB/IP relay uses a 60 Hz latest-value
mailbox. Linear grips need continuous stereo samples, filtering before
downsampling and bounded buffering. The [waveform backend](../development/apex6.md#waveform-backend)
and [USB relay](../development/apex6.md#implemented-usb-dualsense-integration) cover these paths.

Independent fixture packets check encoding. Fake-clock and stateful emulator
tests check timing, motor setup, cleanup, disconnects and target selection.
Only hardware tests establish physical actuator response, transport timing
and firmware-specific behavior.
