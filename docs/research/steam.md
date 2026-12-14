# Steam/SDL arbitration and device handover

For native Steam mappings, enable **Let other software take the pad
over** on the Controller page. For the [Apex 5 DualSense relay](../development/dualsense.md),
turn takeover off and disable Steam Input for the game. If Steam loses a
saved binding after reconnect, check [which identity it assigned](#identity-assignment-and-steam-recognition).

Hardware and Steam logs here describe the tested Apex 5 setup. Space Station
findings refer to 4.2.0.9. The SDL source snapshot came from an unpinned
`main` revision. Check a named revision before applying these findings to
another SDL build. [Project status](../../PROGRESS.md)

## Concurrent access to one hidraw node

The desktop and game helpers share the Apex 5 vendor node (`/dev/hidraw4`
in the capture). The desktop polls device information every 30 seconds.
Helpers such as `flydigi-monitor`, `flydigi-forza` and `flydigi-dsx` can
send 32-byte effects as often as every 50 ms. SDL also sends command 28
(`0x1C`) every 30 seconds while it holds the pad.

1. **Interleaved writes.** A later effect can replace a previous one.
   Configuration writes need an uninterrupted sequence of packets
   (commands 164/165) followed by a separate commit (166).
2. **Misattributed replies.** Each hidraw reader receives other processes'
   replies. In this capture a rumble stop was followed by the desktop's
   command-1 reply.

   ```
   TX 03 5a a5 12 06 00 00 …          ← rumble stop
   RX 04 5a a5 01 01 00 80 01 …       ← command 0x01, nobody here asked
   ```

Without an `until` predicate, [Controller.send](../../flydigi/device.py)
collects replies for up to 300 ms by default. A predicate can stop after the
expected response or packet set. `ack_ok()` checks the echoed command and
success flag (`body[2] == cmd_id and body[5] == 1`). A response has no request
ID, so two independent senders using the same command can mistake one
another's acknowledgments for their own.

`Controller.claim()` takes an advisory `flock(2)` on the open node. The
kernel releases it when the last reference to the open file description
closes, including after a crash. A reentrant lock also serializes threads
sharing one handle. `send()` takes the claim, drains stale replies before
writing and keeps the claim while reading. The default lock timeout is five
seconds, with a two-millisecond polling interval. A configuration transfer
can involve up to 42 packets with individual acknowledgments.

- [Blob transfers](../../flydigi/blobs.py) hold the claim across a packet stream.
- [Profile writes](../../flydigi/profile_write.py) hold it across the writes,
  conditional macro reload, optional save and live trigger replay.
- [Lighting writes](../../gui/worker.py) hold it through the optional save.
  Command 166 commits the working state, including the running profile.
- `tools/flydigi_cmd.py` opens the node directly and takes the same file lock.

Steam and SDL can write during these operations because the lock is
advisory. The vendor interface remains usable with Steam Input on.
See [feature availability](#feature-availability-with-third-party-control).

`flydigi-haptics` and `flydigi-run` share the lock and choose the first
available Apex 5. The wrapper keeps its handle while the game runs and
claims the lock only for controller exchanges.

Hardware timings with Steam and steamwebhelper holding the node open
show the wait added by a competing claim.

```
node free:      0.44s
held for 1.0s:  1.36s   ← the waiter is granted the moment the holder lets go
held for 2.0s:  2.36s
claim(timeout=0.3) while held -> DeviceBusy: another process has held /dev/hidraw4 for more than 0.3s
```

`DeviceBusy` names the node and timeout. The desktop worker's legacy
`_attempt` path reconnects and retries once. Run `python3 tests/test_device.py`
to check cross-process exclusion, reentrancy, stale replies, release and
reacquisition, and two threads sharing a controller.

## Third-party mapping handover

The [Controller page](../../gui/qml/pages/ControllerPage.qml) changes a
device setting. Command 16 reads it and command 17 writes it. Takeover
lets SDL acquire the controller. The name Steam displays also depends on
the [assigned identity](#identity-assignment-and-steam-recognition).
Space Station warns that applications such as Steam and reWASD can take
control of mappings and override Space Station settings while takeover is active.

### Commands 16 and 17

The writer is command **17**, `EnableRawDataTransportInCommandFactory`, reached from
`ControllerRepository` through
`ControllerSdk.EnableRawDataInput(..., enableThirdPartyControl, ...)`:

```
[4]  = 7                 payload length
[5]  = controllerData    1 on, 0 off, 0xFF leave alone
[6]  = rawData
[7]  = keyboard
[8]  = mouse
[9]  = thirdPartyControl
[10] = crc over (3, 3 + [4])
```

`motion.set_raw_data(..., third_party=...)` sends the same bytes with the same checksum range;
`DeviceWorker.set_third_party` calls it with only `third_party`, leaving the other four at `0xFF`.

The reader is command **16**, `ReadRawDataReportStatusCommandFactory`. Request `[4]=2`,
`[5]=crc(3, 3+2)`. The reply decodes as follows, in the SDK's indices and in the raw ones used here —
the SDK's HID layer strips the report-id byte and this code keeps it, so everything shifts by one:

| SDK | raw | field |
|---|---|---|
| `data[5]` | 6 | `XInputEnabled` — `controller_data` |
| `data[6]` | 7 | `PrivateDataEnabled` — `raw_data` |
| `data[7]` | 8 | `KeyboardEnabled` |
| `data[8]` | 9 | `MouseEnabled` |
| `data[9]` | 10 | `ThirdPartyAppControlConfig.Enabled` — the third-party flag |
| `data[10..29]` | 11..30 | `ControlBy`, 20-byte ASCII, NUL-trimmed |

`flydigi.motion` implements both halves as `CMD_READ_TRANSPORT = 16`, `parse_transport`
and `read_transport`; the switch is on the Controller page (`gui/models/device.py`, `thirdParty`).

The [worker](../../gui/worker.py) passes the verified model code alongside the
seven command-1 firmware components. The [device model](../../gui/models/device.py)
compares `main` against [the minimum for that code](../../flydigi/motion.py).
The legacy switch stays hidden without a known model and firmware.

| Model | Device code | Minimum main firmware |
|---|---|---|
| Apex 5 | `k5` | `7.0.3.0` |
| Vader 5 Pro | `f5` | `7.1.4.1` |

These minima come from Space Station's `ControllerBusinessService`. For
other codes that version checks only the vendor ID (14295, `0x37D7`).
OpenFlydigi handles Apex 6 separately through its [native settings](../../gui/apex6.py).
`motion.version_at_least` compares numeric components, so `7.0.10.0`
qualifies on Apex 5. Space Station's ordinal `DeviceUtil.CompareVersion`
sorts the same string below `7.0.3.0`.

Two similarly named commands use different fields.

  * `EnableMappingSwitchCommandFactory` (19 sub-function 4) controls [Turbo button shortcuts](../protocol/settings.md#turbo-button-shortcuts).
  * `DeviceMaskCommandFactory` reuses id **16** on the *DInput* protocol (`CreateSimpleCommand()`,
    `[2]=maskController [3]=maskMedia [4]=maskGyro`), which is how the pad decides what to expose to
    the host. It is a different packet from the NewXInput command 16 above, which is built with
    `CreateSimpleCommand(isNewProtocol: true)` and `[4]=2`.

### Transport handover behavior

Command 16 distinguishes permission (`third_party`) from the driver
holding the controller (`control_by`). In the tested setup, enabling
takeover with Steam running changed both fields.

| Takeover | Holder | Steam label | Controller data | Raw data |
|---|---|---|---|---|
| Off | Empty | Generic XInput controller | On | Off |
| On | `SDL` | Apex 5 | Off | On |

The observed SDL `HandleStatusResponse` checks `data[9] == 1` in the
`0x10` reply (raw index 10). Otherwise it calls
`HIDAPI_DriverFlydigi_SetAvailable(device, false)`. When takeover is
allowed, the command-28 acquire packet supplies the holder tag.

```text
[0..4]   03 5A A5 1C 17   report ID, magic, command, length (23)
[5]      01 acquire, 00 release
[6..25]  SDL, padded with NUL bytes to 20 bytes
```

Command 16 returns that tag at raw offsets 11–30. SDL switched the
controller to raw reports even though OpenFlydigi left both data flags
at `0xFF`. The USB address, evdev names and VID/PID stayed the same.

### Space Station behavior

The Electron handler for `controlByThirdPartyAppEnabled` sends one
`IpcCommandEnum_EnableControlByThirdPartyApp` request.
`ControllerRepository.EnableThirdPartyAppControl` calls
`EnableRawDataInput(controller, null, null, null, null, enable, ...)`.
That produces the same command-17 packet as OpenFlydigi. All three
repository call sites leave the keyboard and mouse flags unset.

- **Status.** After acknowledgment, `StartThirdPartyMonitor` reads command
  16 every 30 seconds. The connect handler (`OnDeviceUpdateImpl`) starts
  that poll. `PrepareMappingConfigs` handles mapping blobs. Neither path
  reasserts takeover.
- **XInput.** On Windows, `DevconHelper.ExecuteDevconCommand` runs
  `devcon.exe enable|disable "USB\VID_37D7&PID_2501&MI_00"` on connection
  and around DualSense mode. This targets interface 0. OpenFlydigi leaves
  the corresponding Linux xpad driver bound.
- **Host keyboard and mouse.** `ControllerBusinessService` disables
  `KeyboardMouseInjectRunner` during takeover. The runner sends no pad
  commands. It uses kernel filters `FeizVKB64.sys` and `FeizVMO64.sys`
  installed through `keyfdo.inf` and `mousefdo.inf`. `FeizVKBComm.dll`
  supplies PS/2 set-1 scan codes through `FeizVkeyMouHelper` and
  `KeyCodeMapDic`. The examined `SpaceStationService` has no references
  to `SendInput` or `user32`.

### Persistent keyboard/mouse composite

The tested Apex 5 exposed `if01-event-kbd`, `if01-event-mouse` and
`if02-hidraw` while command 16 returned false for keyboard, mouse and
third-party control. The presence of these nodes alone cannot establish
whether takeover or keyboard output is active.

**No identified command drives the extra interfaces.** This remains an open protocol question.
`ControllerHidManager.FindSpecialHidDevice` accepts, for vendor 0x37D7, only
`UsagePage == 0xFFA0` — the vendor collection — so Flydigi's own software never opens these two
interfaces at all. The pad's self-advertised capability bitmap (command 3,
`ReadHardwareFunctionStatusCommandFactory.ParseAckData`) lists ten features and keyboard emulation
is not among them. The firmware may support behavior that Flydigi's software never requests, but no
request mechanism has been identified.

### Measured keyboard-target behavior

On the tested Apex 5, `tools/keyboard-target-probe` found that assigning
target 254 (`TARGET_KEYBOARD`) to A suppressed `BTN_SOUTH` without producing
a keystroke on the gamepad, keyboard or mouse nodes. Target 200, an undefined
value, preserved `BTN_SOUTH` in the same session. This agrees with the
mapping reader's identity fallback for unknown targets. It only tests one
such value.

The key-table entry has three bytes. `MappingConfigParser` writes 254 and
zeros both companion bytes even when it has `MapTypeKey.MapKeyboardKeyId`.
Putting a HID usage, Windows virtual key or pad key ID in either byte
produced no keystroke. Flydigi's reader collapses values above 32 to
identity, and `ControllerRepository` restores keyboard bindings from a
host file. On Windows a filter driver emits the key. Linux gets only the
suppression, so `MappingConfig.normalise_for_switch` strips these targets.

The legacy macro editor offers only `XINPUT_TARGETS` for step outputs.
In both the v3.1 page and v3.2 store, `m_fdg_macro_step_struct_t` has
`{time_l, time_h, btn, event}`. `MacroConfigParser` reads `btn` as a
`ControllerKey`. There is no keyboard field.

### Duplicate Steam listing

Enabling takeover with Steam running produced two entries in the Linux
capture. `steamwebhelper` held both hidraw nodes open. Reconnecting with
takeover already enabled produced one HIDAPI entry. Windows users have
reported similar behavior. See [identity assignment](#identity-assignment-and-steam-recognition).

```text
xpad on 3-4:1.0  -> event-joystick -> "generic XInput controller"
Steam hidapi     -> hidraw4        -> "Apex 5"
```

In the examined SDL source, the Linux evdev backend calls
`SDL_JoystickHandledByAnotherDriver` to identify duplicate devices.
`HIDAPI_IsDevicePresent` in `src/joystick/hidapi/SDL_hidapijoystick.c`
skips the pair `USB_VENDOR_FLYDIGI_V2` and `SDL_HIDAPI_DriverFlydigi`.
The source comment explains that SDL needs to watch for takeover changes
and cannot retrigger device enumeration when the flag changes. This keeps
XInput visible even when enhanced mode silences its reports.

In the tested setup Steam Input presented one virtual controller to the
game. Outside Steam or with Steam Input disabled, both physical interfaces
may be visible. Unbinding xpad temporarily removes its entry. The example
interface `3-4:1.0` belongs to the capture and can change on re-enumeration.
Avoid a persistent unbind rule. The relay and macro recorder need evdev.
For emulation, see [per-pad masking](../development/dualsense.md#per-pad-masking).

### Feature availability with third-party control

The tested Apex 5 had these results while SDL held the controller.

| Feature | Takeover off | Takeover on |
|---|---|---|
| Steam label during the toggle test | Generic XInput controller | Apex 5 |
| Standard gamepad input (xpad / evdev) | Working | Silent. After reconnect Steam showed only HIDAPI. |
| Vendor adaptive triggers | Working | Commands 81 and 82 acknowledged and felt |
| Profiles, lighting and curves | Working | Working |

With `controller_data=0`, evdev loses the stick and button reports used by
both DualSense relays, `joystick-curve-probe`, `stick-feel`, `gyro-probe`,
`trigger-stroke-probe` and [macro recording](../../flydigi/macros.py).
The vendor stream can still carry motion. A rising `motion=` count with
`evdev=` stuck at zero is a useful clue. Trigger verification included
physical feedback because an ACK alone can be misleading, as seen with
[command 245](../protocol/settings.md).

**Turn takeover off before starting the Apex 5 relay.** Neither CLI checks
command 16 before startup. With motion enabled, [the relay](../../flydigi/relay.py)
requests both controller and raw data via command 17. Another driver can
change those flags. With `--no-motion`, the relay skips that request.
In the captured setup, disabling takeover cleared `control_by`, restored
controller data and turned raw data off. The command changed only
`third_party`, leaving all four other fields at `0xFF`.

For legacy pads the desktop warns about the conflict on the Controller and
DualSense pages and blocks starting the relay while takeover is enabled.
It also disables the Buttons list and macro recording. The shared profile
footer has its own [write conditions](../development/desktop.md#apex-5-and-vader-5-pro).
Apex 6 uses separate native settings and input handling.

### Sticks, triggers and buttons in the vendor report

With third-party control on and `controller_data` off, the vendor operator-data stream still
delivered **3870 reports in 4 seconds** (~970 Hz), decoding to gyro ≈ 0 at rest and accel Z ≈
4096, consistent with the verified 1 g value. The stream remains active while evdev is silent.

Offsets from `OperatorDataParser`, NewXInput branch, **+1 for the report-id byte this code keeps**:

```
raw  4,5    left stick X    signed 16-bit little-endian, `00 80` = -32768, `ff 7f` = +32767
raw  6,7    left stick Y    same, then negate
raw  8,9    right stick X
raw 10,11   right stick Y   negate
raw 12..15  buttons         four bitmask bytes, mapped below
raw 16      left trigger    linear, one byte
raw 17      right trigger   linear, one byte
raw 18..29  gyro and accel  already implemented and hardware-verified
```

Their `data[17]`/`data[23]` land on the proven `GYRO_OFFSET`/`ACCEL_OFFSET`, which establishes the
+1 shift for the rest. Flydigi's own parser converts a stick axis with `num -= 65535`, off by one
against the `00 80` = -32768 extreme; subtract 65536, or unpack as signed.

`OperatorDataParser.IsButtonPressed` selects four button bytes per protocol; NewXInput uses
`data[11..14]`, which is raw 12..15 here:

| raw | bits |
|---|---|
| 12 | Up 0x01, Right 0x02, Down 0x04, Left 0x08, A 0x10, B 0x20, Select 0x40, X 0x80 |
| 13 | Y 0x01, Start 0x02, Lb 0x04, Rb 0x08, Lt 0x10, Rt 0x20, Thl 0x40, Thr 0x80 |
| 14 | C 0x01, Z 0x02, M1 0x04, M2 0x08, M3 0x10, M4 0x20, M5 0x40, M6 0x80 |
| 15 | Menu 0x01, Turbo 0x02, Home 0x08, Back 0x10 |

[Motion decoding](../../flydigi/motion.py) defines
`STICK_OFFSETS = (4, 6, 8, 10)`. The Apex 5 relays read stick input from
evdev. Reading it from vendor reports would also expose controls for
host-side hotkeys, but native DualSense games would still need Steam Input
disabled. Onboard mappings already expose M1–M6 as standard gamepad buttons.

## Identity assignment and Steam recognition

Whether Steam shows "Apex 5" depends on which of two synthetic identities the HIDAPI device gets,
and that is decided by a race at enumeration.

**The pad reports no serial number, so Steam invents one.** Evidence throughout this section is
Steam's own controller log —
`~/.var/app/com.valvesoftware.Steam/.local/share/Steam/logs/controller.txt` on this Flatpak install,
`~/.steam/steam/logs/` on a native one, with the display side in `controller_ui.txt` beside it:

```
Controller has an Invalid or missing unit serial number, setting to '37d7-2501-79acb62'
```

The synthetic serial has the form `<vid>-<pid>-<machine>`. The suffix
`79acb62` was also present on a DualSense (`54c-ce6-79acb62`) on this
host. The first device registered for a VID/PID gets the base serial.
A second representation in the log got `37d7-2501-79acb62g` and a separate
configuration file. Other controllers with the same VID/PID could also
collide.

The config set an identity binds to is a file on disk:

```
…/Steam/steamapps/common/Steam Controller Configs/<accountid>/config/configset_<serial>.vdf
```

with `configset_controller_generic.vdf` beside it in the same directory.

**Enumeration order produces two outcomes.** The two representations are distinguishable in the
log by mapping GUID — `...086804` with `paddle1-4`/`misc2`/`misc3` and a `Controller using HIDAPI
driver` line is the native path; `...080000` named `Flydigi Apex 5` with no driver line is xpad:

```
toggle off -> on, Steam already running
  01:24:30  flag off   index 0  GUID ...080000  (xpad)    -> 37d7-2501-79acb62
  01:24:37  flag on    index 1  GUID ...086804  (HIDAPI)  -> 37d7-2501-79acb62g   <- shown as Apex 5
  two entries

reconnect with the flag already on
  01:08:07             index 0  GUID ...086804  (HIDAPI)  -> 37d7-2501-79acb62
  01:15:52             index 0  GUID ...086804  (HIDAPI)  -> 37d7-2501-79acb62
  one entry
```

| | entries | holds `...79acb62` | holds `...62g` |
|---|---|---|---|
| flag off | 1 | xpad — "generic XInput" | — |
| toggled on while Steam runs | 2 | xpad | **HIDAPI — "Apex 5"** |
| reconnect, flag already on | 1 | **HIDAPI** | — |

After reconnect, HIDAPI inherits the base identity and the settings
previously associated with xpad. Steam may lose the Apex 5 label and
the bindings saved under `...62g`. To confirm the active driver, check
`controller.txt` for `Controller using HIDAPI driver, vid=0x37d7, pid=0x2501`
and `controller_ui.txt` for `Type: 30`. The HIDAPI mapping exposes paddles
and `misc2`/`misc3`. Command 16 showed `third_party=True` and
`control_by='SDL'`. The capture also has command-28 heartbeats every
30 seconds and command-1 replies. Bindings, motion and vendor commands
continued to work.

**To recover the other set of bindings**, turn takeover off and on while
Steam runs. This put xpad first and restored the HIDAPI suffix and label
in the Linux capture. Similar behavior has been reported on Windows.
In the examined SDL code, a command-17 reply invokes `HandleStatusUpdate`,
which calls `SDL_HIDAPI_Flydigi_SendStatusRequest` to query command 16.
Neither Space Station's connect handler nor OpenFlydigi performs an
automatic off/on cycle.

A possible SDL change would use the 13-byte UID from [command 4](../../flydigi/identity.py)
as the HIDAPI serial. The captured pad reported all zeroes for the command-1
address, and the SDL snapshot never queried command 4. Whether Steam would
accept such a serial or ship a build with that change remains untested.

**HIDAPI and xpad blocks never share a timestamp.** Across the captured log the two never appear at the
same timestamp for `37d7/2501`, though both can be live at once (01:24:30 and 01:24:37 above). That
does not match the carve-out's stated purpose of making the XInput interface *always* show up; the
evdev node is still present (`usb-Flydigi_Flydigi_APEX5-event-joystick`, xpad bound to `3-4:1.0`,
Steam holding `/dev/input/event16` open). The discrepancy remains unexplained.

## SDL Flydigi driver output support

The unpinned `src/joystick/hidapi/SDL_hidapi_flydigi.c` snapshot identifies
device IDs 128, 129, 133 and 134 as Apex 5. OpenFlydigi also recognizes
135 and 136. See [device IDs](devices.md).

| Feature | Observed SDL implementation |
|---|---|
| Sensors | 970 Hz wired, 295 Hz by receiver. The wired measurement agrees with the capture above. The roughly 300 Hz used for Apex 5 relay timing corresponds to the receiver. |
| Commands | Info (`0x01`), get/set status (`0x10`/`0x11`), haptic (`0x12`), acquire (`0x1C`). `FLYDIGI_ACQUIRE_CONTROLLER_HEARTBEAT_TIME` is 30 seconds. No commands 81 or 82. |
| Buttons | `HandleStatePacketV2` forwards the listed buttons except Turbo and Back (raw byte 15, bits `0x02` and `0x10`). |
| Output | `GetJoystickCapabilities` reports only `SDL_JOYSTICK_CAP_RUMBLE`. `SetJoystickLED`, `RumbleJoystickTriggers` and `SendJoystickEffect` return `SDL_Unsupported()`. |

`SendJoystickEffect` is the device-level backend for `SDL_SendGamepadEffect`.
SDL uses “joystick” for the whole controller. The sticks have no actuator.

`SDL_SendGamepadEffect` carries device-specific packets. A game sending
DualSense effects needs a translator for the Flydigi pad. The Apex 5
[relay](../../flydigi/relay.py) translates them into force-trigger commands.
The [Apex 6 relay](../development/apex6.md#trigger-feedback) translates them
into independent vibration presets or a shared waveform.
For native DualSense effects, disable Steam Input so the game can address
the virtual Sony device directly. Steam Input can also supply ordinary HID
rumble, as in the [Forza test](../development/game-detection.md#dualsense-mode).

The examined SDL driver includes `HIDAPI_DriverFlydigi_WritePacket`,
report ID and magic constants, and report ID handling in `HandlePacketV2`.
Adding trigger support would require three decisions.

- **Allowed commands.** A raw passthrough could also issue firmware upgrade
  (31), flash commit (166) and factory reset (253). An Apex 5 force-trigger
  interface should accept only validated 81/82 payloads. See
  [the protocol reference](../../PROTOCOL.md) §3a.
- **Model selection.** Vader trigger vibration uses `VibrationCommandFactory`
  (18 on NewXInput, 15 on DInput), gated by `IsSupportTriggerVibration`.
  The Vader 4 Pro used for comparison has no force triggers. The older SDK
  lists `K6Trigger*` commands 83/85/87. The implemented [GPA6 waveform
  encoder](../../flydigi/gpa6.py) sends command `0x57` (87).
- **Caller format.** The examined `SDL_gamepad.h` exposes no typed adaptive
  trigger API. A caller using the raw effect API needs the specific packet
  layout.
