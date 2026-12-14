# Device settings

This guide covers the legacy settings protocol used by Apex 5 (`k5`) and
Vader 5 Pro (`f5`) on [7.1.x.x firmware](profiles.md#vader-5-pro-firmware-boundary).
For Apex 6, use the [GPA6 configuration reference](gpa6.md#configuration-format-reference).
See [project status](../../PROGRESS.md) for hardware coverage.

| Task | Implementation |
|---|---|
| Read status or change a setting | `flydigi/settings.py`, `tools/flydigi-settings` and the desktop Device page |
| Set the status bar or always-on display | Command 19, subcommands 8 and 9, on the [Screen page](../guides/screen.md#display-settings) |
| Edit LED frames and save lighting | [RGB configuration](#rgb-the-led-config-blob) and `flydigi/lighting.py` |
| Copy a profile to the Switch bank | [Switch bank](#the-switch-bank-four-more-profiles-the-host-can-write-and-never-read) |

Measurements below used an Apex 5. Space Station 4.2.0.9 provides the
reference layouts. Decompiled sources are excluded from the repository.
Run `python3 tests/test_settings.py` to exercise decoding, command framing,
read-back and acknowledgements for unsupported subcommands on `FakePad`.

Six writes are verified on hardware. Command 3 confirmed each change to
19 sub 1 (quick-switch), 19 sub 4 (Turbo button shortcuts), 19 sub 9 (always-on
display), 21 (precision), 22 (sensitivity) and 23 (sleep time).
Command 29 (restart) is untested. It has no read-back and requires reopening
the device handle (`settings.restart` and `flydigi-settings restart`).
The app shows the report rate. Changing it with `tools/flydigi-settings report-rate`
requires `--i-know`.

The CLI has 16 subcommands: `show`, ten on/off switches (`quick-switch`, `xbox-home`,
`motion-debounce`, `mapping-switch`, `stick-debounce`, `auto-calibration`, `stick-rebound`,
`status-bar`, `always-on`, `audio`), `sleep <0..60|never>`, `precision`, `sensitivity`,
`report-rate` and `restart`. The three numeric ones take names, not the wire values below: `8bit`,
`9bit`, `10bit`, `11bit`, `12bit`, `14bit`, `16bit`; `highest`, `high`, `middlehigh`, `middle`,
`lowmiddle`, `low`, `lowest`; and a rate in Hz — 125, 250, 500 or 1000 — inverted to the wire value
on the way out by `tools/flydigi-settings`. `report-rate` and `xbox-home` refuse to
run without `--i-know`. Every operation, `show` included, goes through `identity.require(ctrl)`
first. The guard accepts the project's supported `k5` and `f5` models and refuses other
new-protocol Flydigi pads; it is a model-support check, not an Apex-only gate.

The CLI and desktop check the verified model before sending `status-bar`
or `always-on`. The app allows either legacy transport on Apex 5.
Vader 5 Pro has no display, so both commands are refused before dispatch.
The screenless mock clears the corresponding support bits. Its command 3
reply is synthetic and does not establish which bits a physical Vader reports.

## Command 3: the whole settings block in one read

`ReadHardwareFunctionStatus`, NewXInput command **3**, payload length 2 (no arguments). The reply
carries capability and enabled bits separately, so the pad reports both what it supports and what is
on:

```
data[5]  supported   bit0 quick-switch config   bit1 Xbox home button  bit2 motion debounce
                     bit3 mapping switch        bit4 stick debounce    bit5 stick auto-calibration
                     bit6 stick rebound         bit7 status bar always on
data[6]  enabled     same bit order
data[7]  supported   bit0 always-on display (SDK: `OffScreen`)   bit1 audio
data[8]  enabled     same
data[9]  sleep time        data[10] report rate
data[11] stick precision   data[12] stick sensitivity
```

A command-3 reply from a wired Apex 5:

```
reply  5a a5 03 01 00 fb 7b 01 00 0f 00 02 11 …
```

Everything is supported except **motion debounce** and **audio**, and everything supported is on
except **always-on display** — so the panel is dark — and **status bar always on**. Sleep time is
**15** (minutes), report rate **0**, stick precision **2**, stick sensitivity **17**.

Sleep time is a byte of minutes, readable as well as writable. 0 is Flydigi's "never", and
`settings.set_sleep_minutes` clamps to 60, which is their own picker's ceiling rather than the
byte's.

`audio` is unsupported, which matches `AudioUsable` being gated, and `motion debounce` is also
unsupported. Neither sub-command should be exposed for this pad. The **report-rate field reads
0**, outside the known wire-value map `{1=1000, 2=500, 4=250, 8=125}`. The reference enum names
0 `ReportRate_None`; this project represents it as the observed `None`/default marker. Its semantic
rate is unknown, so it must not be mapped to 1000 Hz or written without hardware validation.

The endpoint descriptors advertise 1 ms intervals for all three IN endpoints and 4 ms intervals
for both OUT endpoints:

```
3-4:1.0  xpad    ep_81 IN   interrupt  1 ms    the Xbox-compatible gamepad
                 ep_02 OUT  interrupt  4 ms
3-4:1.1  usbhid  ep_82 IN   interrupt  1 ms    keyboard/mouse node, `05 01 09 06` descriptor
3-4:1.2  usbhid  ep_83 IN   interrupt  1 ms    the vendor interface, `06 a0 ff` descriptor
                 ep_03 OUT  interrupt  4 ms
```

The pad is full-speed (12 Mbit/s), where 1 ms is the shortest USB frame, so the IN descriptors set
a 1000-polls/s ceiling. They do not establish the semantic mapping of report-rate value 0. The
vendor stream was measured separately at approximately 970 reports/s while wired. The 4 ms OUT
interval bounds command writes. Evdev is event-driven and emits nothing while a stick is still,
whereas the vendor stream continues to send reports. Interface 1.1's keyboard/mouse descriptor
exposes the `Flydigi Flydigi APEX5  Keyboard` and `… Mouse` evdev devices; interface 1.2 is the
vendor node this project opens.

Both numeric fields are enums in `Flydigi.SharedResources`, and neither is the number it looks like:

```
JoystickPrecision   None, 8Bit, 10Bit, 12Bit, 9Bit, 11Bit, 14Bit, 16Bit    (declaration order!)
JoystickSensitivity None=0, Highest=14, High=15, MiddleHigh=16,
                    Middle=17, LowMiddle=18, Low=19, Lowest=20
```

`JoystickPrecision` uses the enum declaration index, not the bit depth. The wire values therefore
do not increase monotonically with resolution: `precision = 2` is **10 bit**.
`sensitivity = 17` is **Middle** — the "Center sensitivity: Fast / Medium / Slow" control, which
has seven wire values behind three UI choices.

Three settings look alike, and only two exist on a k5:

| Setting | sub-id | on this pad | English UI string |
|---|---|---|---|
| Joystick debounce | 5 | supported, on | "Joystick debounce" — off makes sticks read subtle movement better but jitter at rest, and **disables auto-calibration** |
| Rebound algorithm | 7 | supported, on | "Rebounce algorithm" — filters the reverse spike a stick's inertia produces on release |
| Motion debounce | 3 | **unsupported** | none, in any of the twelve locales — only a dangling `IpcCommandEnum_EnableMotionDebounce` |

Space Station's debounce toggle is sub-id 5. The app greys its stick-auto-calibration row unless
stick debounce is on (`SettingsModel.autoCalibrationUsable`), following Flydigi's own
`disable_joy_debounce_desc` string: turning debounce off prevents automatic calibration from
working.

Precision is device state, not profile state: 21 and 22 are standalone commands read back through
command 3, while the control points live in the 840-byte blob, and all four factory profiles carry
identical ones. Profile 1 read at 12-bit and at 10-bit returns byte-identical curve regions:

```
curve  00003f3f7f7f7f 00003f3f7f7f7f      at 12-bit and at 10-bit
extra  00323e4b5764707d8996 0000 …        likewise
```

The stored control points are on their own fixed scale, so the stick's 0..127 and the trigger's
0..255 are two fixed normalisations of the stored format, with bitness changing only how finely the
output is quantised; a curve editor does not have to know the pad's bitness.

### Precision quantises the evdev report, not the vendor stream

Sampled by sweeping the sticks in full circles for a fixed 20 seconds and counting how many
*distinct* values each axis produced; quantising to N bits inside a 16-bit field caps that count
at 2^N.

| Stream | at 10-bit | at 12-bit |
|---|---|---|
| evdev gamepad node (`Flydigi Apex 5`) | **1008, 1014, 1013, 1020** — all four axes against 1024 = 2¹⁰, none over | **~3050 per axis** — far past 1024, heading for 4096 |
| vendor input report (hidraw, marker `0xEF`) | ~2100 per axis, no lattice | ~1800 per axis, no lattice |

The vendor stream shows no ceiling at either setting, and the gcd of its distinct values is 1 rather
than 64 or 16 — so **the raw stream is not quantised by this setting at all**. It carries the pad's
own resolution and the control sits downstream of it, on the XInput path: a relay or a probe reading
sticks off the vendor stream is unaffected by this setting, and an evdev reader is not.

The sticks themselves are in that report, at `motion.STICK_OFFSETS`, and nothing reads them —
[PROGRESS.md](../../PROGRESS.md).

Measuring any of this needs third-party mode off: with it on, `controller_data` is off and the evdev
node sends nothing at all, so a 10-bit run reads as a dead pad rather than a quiet one —
[steam.md](../research/steam.md).

## Command 19: the sub-command map

Command **19** is a generic "set feature N": `[4]=4, [5]=subId, [6]=value, [7]=crc`.

**Sub-id N is bit N-1 of the command-3 reply**, with 9 and 10 rolling into the second byte pair. The
read layout above and the sub-command map below are one list, `settings.FEATURES`, and
`tests/test_settings.py` asserts the invariant.

| sub | feature | sub | feature |
|---|---|---|---|
| 1 | **Quick-switch config** — Flydigi call it "Fast Swap Config"; their string templates the modifier as `{{key}} + A/B/X/Y` and does not name FN. Picks a profile on the pad, nothing running | 6 | joystick auto-calibration |
| 2 | Xbox home button — reachable on the wire, refused by Flydigi's wrapper; see below | 7 | joystick rebound |
| 3 | motion debounce | 8 | status bar always on — [screen.md](../guides/screen.md) |
| 4 | [Turbo button shortcuts](#turbo-button-shortcuts) (`mapping_switch`) | 9 | **always-on display** — the SDK's `OffScreen` name is inverted against what the bit does; measured in [PROTOCOL.md](../../PROTOCOL.md) §8c |
| 5 | joystick debounce | 10 | audio (gated on the `AudioUsable` bit from command 3) |

Standalone, `[4]=3, [5]=value, [6]=crc`: **20** report rate `{1000=1, 500=2, 250=4, 125=8}`,
**21** joystick precision, **22** joystick sensitivity, **23** sleep time in minutes. **29** restart
takes no argument: `[4]=2, [5]=crc`.

Replies to 20, 21, 22 and 23 are matched on the command byte alone: only command 19's reply has ever
been measured, so no success-flag position is asserted for the other four.

**The SDK restricts Xbox Home to the XInput interface.**
`ControllerHidManager.CreateDeviceFromHid` decides the type from the HID device it opened:
`ManufacturerString == "Microsoft"` → `XInput`, else `VendorId != 14295` → `DInput`, else
`NewXInput`. `14295` is `0x37D7`, Flydigi's vendor id — what `flydigi/device.py` matches on. The
enum records *which interface the SDK talks through*: **XInput** is a pad or dongle enumerating as a
Microsoft device, commanded through that impersonated interface, where the Xbox-home write is
command **48** with `[2] = 10` to enable and `9` to disable; **NewXInput** is a device on Flydigi's
own vendor id, this pad's vendor interface and every `5a a5` packet this project sends. The Apex 5
is composite and is both at once — `1.0` is the Xbox-compatible gamepad `xpad` binds, `1.2` is the
vendor interface.

`EnableXboxHomeButtonCommandFactory` has a full NewXInput branch building command 19 with sub-id 2,
so the command exists for this mode. Both `ControllerSdk.EnableXboxHomeButton` and
`EnableXboxHomeButtonImpl` guard the call with
`if (controller.ControllerType == ControllerType.XInput)`. There is no locale string for the setting
in any of the twelve languages, and their service forwards only the `Usable`/`Enabled` bits to the
UI. This pad reports it supported **and on**, and `19 / 2 / 0` takes the same path as every other
sub-command; what it does to the Home key is unmeasured.

The Apex 5 CLI exposes `xbox-home` behind `--i-know`. The desktop toggle is
specific to [Apex 6](../research/apex6.md#apex-6-pro-hardware-findings-2026-11-07).
Space Station v4's renderer receives only `Enabled` and shows no toggle.
The SDK hardcodes `XboxHomeButtonUsable` for `f4`, `fp3`, `fp4` and Apex 4
SKU 102. Those models share Home with the power button. On a measured
Vader 4, a short press sends Guide and a long press powers off. The Apex 5
has a separate rear power switch.

**Command 48 is the XInput dialect's sub-command opcode**, the counterpart of 19's sub-id space:
`[0]=0xA5, [1]=48, [2]=sub`, fifteen bytes, no checksum, on the transport in
[devices.md](../research/devices.md). Every other setting there carries its value
in `[3]`; Xbox home alone spends two sub-ids and no value byte, which is what an either/or mode flip
looks like rather than a stored preference.

| sub | function | sub | function |
|---|---|---|---|
| 1 | `ExtraInfo` — trigger, screen and switch chip versions | 9 | **Xbox home off** |
| 2 | read screen setting | 10 | **Xbox home on** |
| 3 | status bar always on | 11 | upgrade mode: screen chip, and the main chip on WCH |
| 4 | read auto-sleep period | 12 | upgrade mode: trigger chip |
| 5 | sleep time | 13 | motion debounce |
| 6 | force trigger, every mode but the grip bind | 14 | test vibration |
| 8 | force trigger, the grip bind — and `TestScreen`, which collides with it | | |

The CLI and desktop share `settings.apply(ctrl, name, value)` for ordinary
settings. It dispatches to command 19 or 20–23, then reads command 3 back.
Unknown names raise `SettingsError`. Restart uses `settings.restart`.

A command-19 ACK (`5a a5 13 01 00 <value> <crc>`) echoes the value and omits
the sub-ID. Even unsupported subcommands can receive an ACK. The SDK's
`data[5] == subId` check therefore succeeds only when the value equals the
sub-ID, such as writing 1 to subcommand 1. `settings.set_feature` checks
`data[2] == 19 && data[5] == value`. Read command 3 to verify the result.

| Command | Written | Read back as |
|---|---|---|
| 19 sub 1 | 0, then 1 | quick-switch off, then on |
| 19 sub 4 | 0, then 1 | Turbo button shortcuts off, then on |
| 21 | 3 | precision 12-bit (from 10-bit) |
| 22 | 16 | sensitivity Middle-high (from Middle) |
| 23 | 30, then 15 | sleep 30 min, then 15 |

### Turbo button shortcuts

Space Station 4.2.0.9 binds `mappingSwitchEnabled` to **Turbo Function**
(`turbo_mapping_title`) and sends `EnableMappingSwitch`. Its help includes
onboard macro recording for Vader 5 Pro and for Apex 5 firmware 7.0.2.9 or later.
[Issue #10](https://github.com/mkaliaha/openflydigi/issues/10) reports that
enabling this switch unlocked onboard recording on Vader 5 Pro 7.1.5.4
over the receiver.

On Apex 5 firmware 7.0.4.5 over the receiver, Turbo + B toggled
[rapid fire](profiles.md#key-table-at-offset-13) with the switch on.
After `19 / 4 / 0`, the same shortcut left all 840 profile bytes unchanged.
Command 3 confirmed the switch was off and then back on after `19 / 4 / 1`.
With it back on, Turbo + M1 also supported [remapping, macro recording
and clearing](profiles.md#onboard-recording). Only rapid fire was tested
with the switch off.

## Commands beyond the settings block

**Reset all profile slots to factory — command 175.** Despite the reference factory name
`ResetMappingConfigByCfgIdCommandFactory`, the `cfgId` argument is ignored. A measured run sent 175
with one slot id and all four profiles returned to factory state, including their names and
`0xFFFF` tags. The command uses the 10 s flash timeout and is gated on the more accurate capability
name `ResetAllMappingUsable`. Treat it as destructive and global; `drivers.legacy_profiles.reset_all_configs` sends
the neutral slot byte 0 and the CLI names the operation `reset-all`.

**Restore one profile slot — write the factory blob, then commit with 166.** This separate path is
also hardware-verified. Profile 3 returned as `配置3`, with no remaps or macros and with gyro off;
its tag changed from `0xFFFF`, while the other three slots remained untouched. The factory blob must
match the identified model. Its title at offset **770** is twenty bytes of UTF-16LE, so a per-slot
restore also restores the factory name. A UI confirmation must state that the mapping, macros,
gyro, and name are replaced. The title field holds at most ten UTF-16 code units.

**Controller nickname** — read command **2**; write command **24**. The hardware-backed project
writer accepts 1–26 UTF-8 bytes and appends no checksum. The pad stores one byte beyond the name
length, so a checksum placed after the name becomes part of the stored nickname. The Space Station
4.2.0.9 reference builder instead writes its checksum at fixed index `[6]`, overwriting the second
byte of every multi-byte name. That fixed-index form is a reference-builder bug, not the project
write format; `identity.nickname_packet(..., reference=True)` exists only to reproduce it.

**Cooperative lock** — `AcquireControllerCommandFactory` **28**, `[4]=23, [5]=acquire, [6..25]` an
ASCII tag truncated at 20 bytes, `[26]=crc`; the reply carries the grant in `data[5]`. Advisory
only, and unimplemented here. It is *not* a precondition for trigger commands: the SDK never calls
it before `SetForceTrigger`, and 81/82 are hardware-verified without it.

**Transport flags** — `motion.read_transport` (command **16**) returns the five flags
`controller_data`, `raw_data`, `keyboard`, `mouse` and `third_party`, plus the 20-byte `control_by`
tag, so "is something else driving the pad, and what" is one read. The tag fills in with `SDL` on
its own once third-party control is allowed — [steam.md](../research/steam.md).

## Battery: a 0..5 level, and no finer figure

The pad reports charge as a level of 0..5 plus a separate charging state — six states, so 20%
granularity. Nothing in the command set carries a finer figure than that.

Every path resolves to the same 4-bit nibble, at raw index 12 of the command-1 reply: the high
nibble is 1 while charging and the low nibble is the level (`motion.read_versions`).
`HeartBeatCommandFactory`'s NewXInput branch is `Battery = (data[i] >> 4 == 1) ? 6 : (data[i] & 0xF)`,
and the XInput and DInput branches do the identical thing at `data[23]` and `data[10]`.
`ExtraInfoCommandFactory` carries no battery field at all, so a 1% figure exists nowhere in the
command set; if one exists it is in the dongle or the input report. The only richer variant is a
`DeviceCode == "f4"` special case remapping raw 3→2 and 5→6.

**The scale is 0..5, not 0..15.** The nibble is four bits, but the values are not a byte range:
Space Station ships exactly seven battery icons and picks one as `Power${level <= 6 ? level : 0}.svg`,
while the SDK turns the charging bit into the literal **6**. So the domain is 0..6 with 6 meaning
*charging*, leaving **0..5 for charge and 5 as a full pad**. `motion.CHARGING_LEVEL = 6` and
`motion.MAX_LEVEL = 5` are the one source of truth; the GUI reads
`BATTERY_STEPS = motion.MAX_LEVEL` rather than repeating the number.

Confirmed on hardware: wired, `battery_level: 5, charging: False` — full.

The same multi-packet reply carries, in order after device type and connect type: MAC (4 bytes,
reversed), the battery nibble, chip type, motion chip type, then seven BCD firmware versions — main,
dongle, switch/SI, trigger, screen, ADC, NearLink. `IsAckFinished` is
`data[4] > data[3] || data[4] == data[3] - 1`, so it is fragmented.

`motion.parse_versions` / `read_versions` decode them: versions start at raw offset 16, two BCD bytes
each, one version field per nibble — `0x70 0x45` is 7.0.4.5. **All-zero means "not present"**, not
version zero, which is how a wired pad reports no dongle and an Apex 5 reports no ADC chip (that one
is a Vader 4 part).

`DeviceUtil.CompareVersion` is `string.Compare(new, old, Ordinal) >= 0` — an ordinal *string*
comparison, so their own gate rejects firmware 7.0.10.0 against a 7.0.3.0 minimum, because "1" sorts
below "3". `motion.version_at_least` compares numerically.

## The vibration bind

Tier 1 is one bind — game rumble drives the trigger motors — and each "supported game" is a
**preset** of numbers for it: `vibType`, `vibFilter`, `pwmScal`, and `vibParams` (stroke, pressure,
strength, frequency per side). The bind's four numbers — intensity coefficient, vibration threshold,
travel range and frequency — are the Vibration effect's knobs on the app's **Triggers** page
(`effects.EFFECTS`), and are also reachable from `tools/flydigi_cmd.py bind`. Its stored
form is the profile blob's `bind` sub-struct, J4 in
[profiles.md](profiles.md).

Stored trigger effects need a live command to take effect. On capable pads,
`effects.engage_stored` waits 500 ms and sends one command per side, 82 for
a Vibration bind or 81 for other effects. Side 3 (`Both`) acknowledges the
command without engaging the effect ([protocol section 3a](../../PROTOCOL.md#3a-setforcetrigger--effect-based-used-by-the-dsxadapter-trigger-path)).
The CLI and desktop use `profile_write.write_profile` to replay effects after
active-slot edits. Both Apply and Save require the active slot. Reading
another profile to verify a pending write would select it and re-seat the
trigger motors.
Disconnecting clears the live bind, so [game routes](../development/game-detection.md)
reapply it as needed.

## RGB: the LED config blob

`TestLedCommandFactory` (command **245**, `[4]=5, [5]=R, [6]=G, [7]=B, [8]=sum(3,3+5)`) ACKs cleanly
and echoes the exact RGB values back, but **the controller's lighting does not change** — tested
with 3-second holds per colour, re-sent at 4 Hz, so an overriding mode would have shown as a
flicker. 245 lives in `command.test/` alongside
TestScreen/TestJoystick/TestRF and is exposed as `IpcCommandEnum_TestRgb`; these are factory-test
commands and may require the device to be in a diagnostic state first.

The real path is the persistent config: `flydigi/lighting.py`, with a Lighting page in the app.
Three commands, sharing the blob transfer of [PROTOCOL.md](../../PROTOCOL.md) §9:

  * `ReadLedConfigCommand` = **167**, `[4]=4, [5]=cfgId, [6]=pkgSize, [7]=sum`
  * `WriteRgbConfigStart` = **168**, `[4]=6, [5]=cfgId, [6]=startIdx, [7]=nPkts, [8]=pkgSize, [9]=crc`
  * `WriteRgbConfigCommand` = **169**, written in packs: `[4]=len+3, [5]=packNum, [6..]=pack data`

LED and mapping blobs move as contiguous runs of changed packets. Each
header announces the start and packet count. `flydigi/blobs.write_blob`
holds `ctrl.claim()` throughout. Only the [qualified UID and bank checks](profiles.md#legacy-transfer-destinations)
may interrupt a run on Apex 5 7.0.4.5 and Vader 5 Pro 7.1.5.4.

**The Apex 5's config is 380 bytes**, 19 packets of 20, and not the shape the older decompiled
struct describes — do not assume `id[16]` × 10 or a 490-byte blob:

```
 0, 1   config version, little endian (0x0300 on this pad)
 2      click feedback
 3, 4   loop start / loop end frame
 5      cycle time -- a larger number is a *slower* animation
 6      brightness, 0..100
 7      LED count (12 on an Apex 5)
 8      mode
 9      grip sync
10..20  0xFF fill, written deliberately by `RgbConfigParserV30`, not merely reserved
20..    animation frames: 10 x 12 LEDs, 3 bytes each, RGB
```

Derive the geometry from the blob rather than assuming it: `leds_per_frame` is byte 7 and `frames`
is `(len(blob) - 20) // (3 * leds_per_frame)`. Writing colours against assumed dimensions runs off
the end and silently grows the config.

**The mode byte does not select an effect.** The pad has no animation generator — it plays the
stored frames, cycling `loop_start`..`loop_end` every `cycle_time`. `mode` only records which of
Space Station's generators produced the data, so writing a different mode number changes nothing
visible. Its values are `LedType`: 0 Unknown, 1 Flow, 2 Breath, 3 Gradient, 4 Feedback, 5 On,
6 Close, 7 Default (`LedType`, written and parsed by `ControllerDataMapper`).
An Apex 5 ships storing 7, `Default`, which is the first config
`ControllerDataMapper.GetDefaultLedConfigsByDevice` builds for a pad on this protocol.

Changing the lighting means **writing frames**. `LedConfig.apply_effect(effect, colours)` dispatches
to nine generators — `set_off`, `set_flow`, `set_rotation`, `set_breath`, `set_solid`,
`set_static_multi`, `set_rainbow`, `set_wave`, `set_flash` — and writes the effect id into the mode
byte alongside their frames. The ids are `RgbEffectTypeProto`'s (the cooler and dock enum), not
`LedType`'s, so the number a config records is not the one Space Station would map back to its own
picker.

So bridging the DualSense lightbar to the pad is a frame write (`set_solid`), not a mode write. The
lightbar is `data[45..47]` of the DualSense output report, R/G/B, in the same indexing
`flydigi/ds5.py` uses for everything else in that report. Nothing here decodes it —
`ds5.parse_output` takes only rumble and the two trigger-effect blocks.

### Byte 9 is GripSync; byte 2 is ClickFeedback

`LedConfig.grip_sync` writes byte 9; the Lighting page's switch is labelled "Vibration light
effect", Flydigi's own string for it, described as "There will be a special light effect when the
grip vibrates". `LedConfigParser`'s v3.0 branch reads it at index 9, and the measured Apex 5 stores
**1**.

Measured at brightness 80, the same left-grip-only rumble run twice with only byte 9 differing:

| byte 9 | what the ring did while the motor ran |
|---|---|
| 0 | nothing at all |
| 1 | **a segment of the bar dimmed**, then returned when the rumble stopped |

The same dimming appears at brightness 20. Which segment dims did not reproduce between runs — left
in one, right in another, not obviously following the motor that was running — so the side mapping
is open.

**Byte 2 is `ClickFeedback`, and Space Station sets it as a consequence rather than as a control**:
`configBean.ClickFeedback = config.Mode == LedType.Feedback` — true exactly when the user picks the
**Feedback** lighting mode, `LedType` 4. Feedback and `On` generate byte-identical frames — the one
chosen colour in frame 0 and every other frame black, since the v3 builder blacks out `frame != 0`
for both — so the only wire difference between the two modes is byte 2 and `loop_end` (1 for
Feedback, 0 for On).

**Space Station offers Feedback on a Vader 4 and on no other pad.**
`ControllerDataMapper.GetDefaultLedConfigsByDevice` builds the mode picker per device and adds
`LedType.Feedback` behind exactly one condition, `deviceCode == "f4"` — with `Brightness = 50`,
`Period = 15` and one colour, blue 100. The Apex 5 is `k5`, so the mode never reaches this pad's
picker. Whether it means anything beyond the latch below can only be answered on a Vader 4 Pro,
where it is offered; none of the twelve locales describes it, just the bare word.

**Byte 2 drives no input feedback on this pad.** Hardware validation used a one-packet diff over
the stock Default frames and confirmed the value by read-back. Face buttons, shoulders, triggers,
paddles, LM/RM, D-pad, stick clicks, stick movement and motion produced no response with
third-party control either on or off. Rumble and a live trigger-vibration effect produced only the
byte-9 dimming above. A captured Feedback transaction — an undiffed 42-packet mapping write,
mode-4 RGB config with byte 2 set, one colour in frame 0, later frames black, `loop_end = 1`, an
observed command 171, 250 ms, then command 166 — likewise rendered and held its colour without
reacting to those inputs.

**On a k5, byte 2 latches the displayed frame.** While set, later frame writes do not appear.
In hardware validation, red remained visible while blue and white frames were written; clearing
byte 2 displayed the pending frames immediately, and setting it again froze the displayed frame.
Because `write_config` sends packet 0 first and byte 2 is in that packet, enabling it in the same
transfer latches the display **before that transfer's frames arrive**. Command 166 re-renders past
the latch.

**Project lighting write sequence:**

| # | call | wire | note |
|---|---|---|---|
| 1 | `WriteRgbConfigById` | 168/169 | write the LED blob; changed packets may be diffed |
| 2 | `SaveConfig` → `PermanentSaveMappingConfig` | **166** | optional flash commit using the active mapping slot's existing version tag |

Lighting has no version tag of its own. A lighting-only save therefore reads command 161 and passes
the active mapping profile's current tag to 166; rolling a new mapping tag would announce a profile
change that did not occur.

**Space Station 4.2.0.9 reference path:** its lighting flow first calls `WriteMappingConfig` with no
old config, sending all 42 mapping packets, then writes the LED blob with 168/169 and ends in plain
166. The current project does not repeat the unchanged mapping blob.

**Command 171 is not a lighting step.** Reference call sites identify it as `SaveSwitchConfig`, not
as part of either lighting write flow. Its builder is internally inconsistent: a length byte of 4
puts `cfgId` where command 166 puts the checksum, followed by a checksum at offset 8 over a range
that excludes that id.

`framing.build_save_switch` reproduces the exact bytes acknowledged on hardware.
Lighting changes never send command 171.

## The Switch bank: four more profiles the host can write and never read

**The pad stores eight profiles, not four.** 0..3 are the XInput ones every other command here
addresses; 4..7 are the Nintendo Switch ones, which it plays in Switch mode. Flydigi's
`ApplySwitchConfigAsync` refuses any id outside `> 3 && < 8`, their `SaveConfig` accepts a live slot
anywhere in 0..7, and `GenerateControllerApex5` sets `IsSupportNs` — so this is an Apex 5 feature.
All of the following is **measured on an Apex 5**.

  * **Command 171 is command 166 with a destination.** 166 commits the running profile into the slot
    it came from; 171 commits it into the slot named in the packet. The source is whatever is
    running either way, which is why a caller has to read the profile it means first.
  * **Reads alias.** Command 163 for slot 4 returns slot 0 byte for
    byte, and slot 5 returns slot 1 — same sha, same title, same tag. The firmware masks the high
    bit on the read path. `legacy_profiles.read_status` retains both the logical slot (0..3)
    and the raw slot (0..7) for bank checks.
  * **In Switch mode the pad is not a Flydigi device at all.** It enumerates as `057e:2009`,
    Nintendo's own Switch Pro Controller, with no `37d7` and no `06 a0 ff` vendor collection.
    Legacy discovery cannot match it and neither can Space Station, whose transport is hidapi and
    nothing else. So the Switch bank is **write-only from any host**: configured in XInput mode,
    observable only on a Switch. That is why their UI offers "apply to Switch configuration" rather
    than an editor for those profiles — there is no way to fetch one.
  * **Command 171 writes distinct Switch-bank storage.** Validation modified profile 3 in working
    memory (`m1 → start`, `y → select`) and committed it to slot 6. Profile 3's flash copy retained
    `m1 → m1`, `y → y` and tag 43586; Switch mode emitted **Minus for Y and Plus for M1**. The
    destination bank is therefore distinct and executes the profile written by 171.
  * **Paddle remaps work in Switch mode.** M1 emitted its configured Pro Controller button, while
    an unmapped M1 emitted nothing. M1..M6 can therefore provide inputs absent from the physical
    Pro Controller layout.

`MappingConfig.normalise_for_switch` returns keyboard-bound keys to controller input
and restores stick output on both sticks. Switch mode supports neither keyboard bindings
nor alternate stick roles. The [copy operation](../../flydigi/application/legacy_profiles.py)
stages these edits in working memory, sends command 171 once and restores the source
only if the controller identity, bank and intermediate bytes still match. Cleanup never
sends command 166. Destination acknowledgement and source verification are independent.

**`OldLedConfig` is mapping-profile bytes 3..13**, ten bytes the [legacy layout](../../flydigi/codecs/legacy/layout.py) skips —
it goes from offset 2 straight to the key table at 13. The measured Apex 5 reads
`[32, 4, 40, 160, 0, 0, 255, 0, 0, 0]`; the `4` matches the LED config's `cycle_time` and `255, 0, 0`
looks like a colour, so it is probably a stale mirror of the older LED format. Nothing outside
`MappingConfigParser` computes it, and both applications preserve it unchanged.

## Command inventory, by feature

The following inventory groups the transcribed Space Station command factories by feature. The
local `decompiled/` sources are not part of the public repository.

| Feature | Commands |
|---|---|
| Screen image (gamepad + charging dock) | `TestScreen`, `OffScreen`, `ReadScreenSetting`, `EnableScreenStatusBarAlwaysOn`. The HID upload family (`UploadPic2K2Start/Data/End/Finish`, `UploadPicCommandK1/K2`, 208..211) parses and ACKs on an Apex 5 and puts no picture on the panel, while still changing stored state — 211 commits picture metadata, and an upload leaves the status-bar flag on ([screen.md](../guides/screen.md)). The serial path of [PROTOCOL.md](../../PROTOCOL.md) §8d is what drives this screen |
| Trigger config, game-independent | `SetForceTriggerCommandFactory`, `K6Trigger*` |
| Profile switching | `ApplyMappingConfigByCfgId`, `SaveCurrentMappingConfig`, `ReadCurrentMappingConfigId`, `WriteAllMappingConfig`, `ResetMappingConfigByCfgId` |
| RGB / LED | `WriteRgbConfig`, `WriteAllRgbConfig`, `ReadLedConfig`, `TestLed` |
| Macros | On v3.1 the profile's own page at 230, plus command 162 to make one live — this pad. On v3.2 a store of its own behind `ReadMacroConfig` (172) and `WriteMarcoConfig` (173/174), used by Vader 5 Pro, with hardware writes still unverified; `SetHardwareMacroEnable` (80) is XInput/DInput-only dead code. → [PROTOCOL.md](../../PROTOCOL.md) §9a, [profiles.md](profiles.md) |
| Device settings | 22 in `command.setting/`: report rate, stick sensitivity/precision, debounce, rebound, auto-calibration, motion debounce, sleep time, dock smart stop, mode switch, nickname |
| Dock / cooler | `Flydigi.ChargerSdk.dll`, `Flydigi.CoolerSdk.dll` (in `bundle/`, not decompiled) |
