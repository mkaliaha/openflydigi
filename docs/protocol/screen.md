# Apex 6 screen protocol

[Image format](../../PROTOCOL.md#8a-image-format--lvgl-v8-binary-25604-bytes-a-frame) · [Upload checks and recovery](#upload-checks-and-recovery) · [Hardware tests](#hardware-tests) · [Stock LCD animations](#stock-lcd-animations) · [Upload guide](../guides/apex6.md#apex-6-screen-uploads)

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

Upgrade entry uses command **31 / 0x1f**, payload **4**. Apex 6 uses a
32-byte GPA6 report with the checksum at byte 31. Offline Unicorn execution
of the native encoder at RVA `0x218a90` exactly matches `gpa6.frame(31, b"\x04")`.
Apex 5 uses the legacy report ID, envelope and checksum placement in
`screen_ota.enter_upgrade_mode`. Each driver checks the selected controller
and its physical USB path during handover.

After handover both models use the [same serial state machine](../../PROTOCOL.md#the-state-machine).
The updater rounds positive intervals to 10 ms ticks, with ties rounded up
and a minimum of one tick. For example, 25 ms becomes 30 ms. The final
write of a single frame carries 29 bytes in a 38-byte packet. The
[wired Apex 5 test](../../PROTOCOL.md#8d-the-serial-path--uart-ota-over-usb-cdc-the-route-that-drives-the-panel)
also confirmed the actual length echo for a 21-byte tail. Neither model
needs a quiet period after a complete ACK.

## LCD settings

The LCD interface uses GPA6 `0xAC/0xAD` and reports
`defaultAnimationEnabled` and `statusBarResident`; no brightness field appears
in this interface. The captured web page exposes only the animation-display
toggle and describes disabling it as stopping playback while retaining the
material and settings. Its precise physical effect on Apex 6 is unverified;
do not infer it from Apex 5's misleading `OffScreen` name or measured behavior.
These flags are documentation only. OpenFlydigi has no Apex 6 controls for
them and uploads do not depend on them.

## Upload checks and recovery

`application.screens.upload_screen` uses the shared panel
codec and `screen_ota` transport. `tools/flydigi-screen show/animate/send` accept
`--experimental-apex6` with an explicit device selector and wired identity
check. The handoff from HID to serial is bound to the physical USB port and
checked again on the open descriptor. Recovery requires an explicit FFAA:5555
`--port` instead of a UUID; bootloader mode has no readable controller UUID.
No arbitrary tty or different-controller fallback is used. Inputs are checked
before upgrade entry: 1–150 exact frames and 1–2500 ms intervals. Interval
rounding matches the web editor's hundredths-of-a-second encoding.

The Apex 6 web editor and the Apex 5 Windows editor both limit a selection
to 150 frames. OpenFlydigi retains its existing Apex 5 limit of 255 frames,
the largest value in the one-byte count field. These limits describe
software behavior. The maximum number of frames the panels can store
has yet to be measured.

The [screen tests](../../tests/test_apex6_screen.py) run both drivers against
four independently generated vendor sequences (1, 2, 5 and 150 frames,
74,558 packets per driver). They also cover invalid input, model, UUID,
cable and USB path checks, short and full final writes, result and echo
failures, bounded retries, fragmented and combined replies, disconnects,
uncertain reset outcomes and explicit restart. Reproduce the
fixture with `tools/gen-apex6-screen-fixtures` and a .NET 10 SDK plus the pinned
extracted assemblies. The generator invokes the vendor packet builder on an
uninitialized object without opening hardware or importing our protocol code.
Normal tests need neither vendor binaries nor .NET. Offline replay of the
three wired Pro captures below reproduced all 476, 948 and 64,638 requests
respectively with both drivers, including when replies arrived one byte
at a time.

## Hardware tests

The following uploads were tested on **Apex 6 Pro SKU 150, firmware 9.0.6.8, wired USB**.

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

## Stock LCD animations

[Flydigi Space Station](https://space_station.flydigi.com/assets/ControllerScreenBody-DtBG2Bik.js)
selects the stock file by DeviceType. The base Apex 6 and standard Pro
share a file. Each special edition has its own.

| DeviceType | Stock file | Frames | Bytes | SHA-256 |
|---|---|---:|---:|---|
| 149, 150 | [Apex 6 and standard Pro](https://space_station.flydigi.com/assets/default_screen_image_149-CKZaevgU.bin) | 137 | 3,507,748 | `f755eb27942f028ac1d4b52d300005282f253768278718cc1be3e563d7178b3e` |
| 152 | [Pro Phantom Blade Zero (PBZ)](https://space_station.flydigi.com/assets/default_screen_image_152-DseUPZv5.bin) | 11 | 281,644 | `39a2b31768ae3af88c339e8283aa27ffb9cd1d27f6d5ce785c8acdff106a49f6` |
| 153 | [Pro Zenless Zone Zero (ZZZ)](https://space_station.flydigi.com/assets/default_screen_image_153-jnkQHoFE.bin) | 109 | 2,790,836 | `ef514d3cea9a220e9baae5a1eb3296870964aa057172d87890102baecdb59034` |
| 154 | [Apex 6 Honkai: Star Rail Phainon](https://space_station.flydigi.com/assets/default_screen_image_154-BVsaLdGx.bin) | 10 | 256,040 | `5e114a79962ffc3e4f74d7b8cc44a64e396e6fdf229c1d9735849e335fe96672` |
| 155 | [Apex 6 Arknights: Endfield Camille](https://space_station.flydigi.com/assets/default_screen_image_155-zRic__4l.bin) | 125 | 3,200,500 | `49092029774166e0be69fb25b4cc06952a51f144f764350ee7f146466bb0d577` |
| 156 | [Apex 6 Arknights: Endfield Arcane](https://space_station.flydigi.com/assets/default_screen_image_156-BKVX7q--.bin) | 117 | 2,995,668 | `8527db03cf4759e6da09d14045fdc186e943c61ce79ebbed1f111714a66d9f74` |
| 157 | [Apex 6 Pro EVA Ayanami Rei](https://space_station.flydigi.com/assets/default_screen_image_157-CBcUEOIh.bin) | 46 | 1,177,784 | `3e811f6da0fa6518496f762029de09dd1bb73322e9decbf767f9e203415b9a46` |

The files contain only frames. On December 26, 2026 the web client supplied
**40 ms per frame** for every listed stock restore. The
[upload request](https://space_station.flydigi.com/assets/index-DLutIhwW.js)
carries one `frameInterval` for the whole animation. The November 7 capture
and the standard Pro hardware test above used 100 ms per frame.

The desktop [stock restore](../guides/apex6.md#apex-6-screen-uploads)
uses 40 ms for matching Apex 6 and Pro files, downloaded or opened locally.
The CLI defaults to 100 ms. The [Apex 5 restore path](../../PROTOCOL.md#apex-5-stock-animation-timing)
passes a different value to the updater even though the standard models
share the same file.

`tools/flydigi-screen check` decoded and re-encoded every frame of the listed
downloads byte for byte. Upload and display on the special editions still
need physical testing.
