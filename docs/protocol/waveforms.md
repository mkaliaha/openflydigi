# Apex 6 motor waveforms and trigger presets

[Real-time packet](#recovered-real-time-packet) · [Trigger presets](#independent-trigger-presets) · [Streaming and validation](#streaming-and-validation) · [GPA6 configuration](gpa6.md) · [Evidence and versions](../research/apex6.md#evidence-and-versions) · [Game haptics](../guides/apex6.md#game-haptics)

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

The trigger firmware compares travel to the last parameter. The Pro's
XInput conversion releases below the activation threshold minus ten counts.
This is separate from the vibration gate. In offline 9.0.8.6 tests on
simulated base and Pro boards, a one-shot at 77 fired again on
`230 → 76 → 230` while XInput stayed at 255. Rewriting the scene under a
steady hold cut off the current burst without starting another. A threshold
of ten or less can leave the input latched. The relay’s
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
