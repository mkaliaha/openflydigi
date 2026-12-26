# Apex 6 and Apex 6 Pro

[Desktop profiles](#desktop-profiles-and-settings) · [Backup and restore](#apex-6-command-line) · [Game haptics](#game-haptics) · [Screen uploads](#apex-6-screen-uploads)

**Experimental support.** Apex 6 and Pro editions share configuration tools.
The app reads motor capabilities from the controller. An unlisted edition
on the Apex 6 USB interface appears as Apex 6 with its DeviceType. It
can use compatible portable profiles and custom images before its
[stock LCD animation](#apex-6-screen-uploads) becomes available.

[Hardware checks](../../PROGRESS.md#apex-6-validation) cover the standard
Pro on USB and receiver with firmware 9.0.6.8 and on the receiver with
9.0.8.6. The special editions passed simulation tests.
[Wired PBZ testing on 9.0.4.1](https://github.com/mkaliaha/openflydigi/issues/2)
confirmed grip playback but reported errors when stopping it. Physical tests of the other
special editions and base Apex 6 playback are pending.

The app requires a known HID layout and a supported motor map for profile
editing. Only models that report linear grips support
[grip waveforms](../reference/apex6-cli.md#grip-audio).
The CLI checks the motor map when stopping `tone` or `play`. An unsupported
map can prevent restoration even after successful playback.

## Desktop profiles and settings

**Back up before editing.** On Pro 9.0.6.8 a mapping survived a slot
change and restart without a forced write. To undo an edit, reapply the
original values or restore your backup.

1. Choose the pad under **Devices**. Open **Controller → Profile library →
   Back up active slot**. To include global settings, choose **Controller →
   Back up from pad…** and a new filename.
2. On **Device**, switches and menus apply immediately across all profiles.
   To set **Sleep after**, click **Apply** beside the number or press **Enter**.
   **Lighting** offers six effects and up to eight colours.
3. Check the controller and slot. Choose **Save lighting** for lights or
   **Save profile** for mappings and feedback. Both take effect immediately.
   If you plan to turn off the pad soon, check **Force write** before saving.
   See [saving, switching and recovery](controllers.md#save-and-switch-profiles).

In **Buttons**, assign up to five actions per button in each layer (Base
and three Shift layers). Choose from seven press behaviors. Macro actions
need a definition in the same layer. Resetting a button clears unrecognized
actions too. See [timing limits and Shift examples](controllers.md#button-actions-shift-and-zones).

### Turbo button shortcuts on Apex 6 Pro

Enable **Device → Local mapping and Turbo**. These shortcuts were
[tested on Pro firmware 9.0.8.6](../research/apex6.md#turbo-button-shortcuts-on-pro-firmware-9086).

- Press **Turbo + B** to toggle rapid fire. A 50 ms press and 50 ms gap
  produce ten presses per second while you hold B.
- To map **M1 → A**, hold M1 first, add Turbo and immediately add A.
  Hold all three together for 1.5 seconds, then release them.
- To clear M1, hold **M1 + Turbo** alone for 1.5 seconds and release.

Reload the profile to inspect the result in **Buttons**. For a sequence,
use **[Macros → Record a macro](#macros)**. Trying the Apex 5 recording
shortcut on this Pro cleared M1 without recording a sequence.

If clearing M1 on the controller leaves an explicit M1 → M1 assignment,
choose **Buttons → Reset this button** for M1 before saving on protocol 110.
The [1.10 loader](../research/vader5.md#onboard-inputs-and-outputs) rejects
extra buttons as outputs, even if an older profile held that assignment.
Use **Disabled** to suppress an ordinary gamepad action. Turbo needs an
actual output button.

## Sticks, triggers and feedback

**Sticks** and **Triggers** preview the response curve for each side.
Set the input and output endpoints (0–255) and up to two interior points.
Sticks also support presets, circular range and axis inversion.

Response applies across layers. Each layer has four travel zones per trigger
and eight direction/radius zones per stick, with three direction modes.
Zones can call macros in the same layer. XMUL 1.8 and 1.9 also allow zones
to select a Shift layer. On [XMUL 1.10](../reference/apex6-cli.md#xmul-110-mappings)
bind Shift to a button. Clearing zones affects only the selected side and layer.

| Control | Effect on existing settings |
|---|---|
| **Vibration** grip strength | Enables both grips and replaces both curves with one of five shared presets. |
| **Vibration** trigger feedback | Enabling it replaces that trigger’s scene. Changing strength alone keeps the mode. A zero curve can be restored to level 1. |
| **Triggers** scene | Replaces that trigger’s feedback strength curve. Choose from 12 scenes and three travel levels. Four repeating scenes offer frequency settings. |
| Return a scene to **Normal** | Resets that trigger’s response and clears its Base zones. Shift zones stay intact. |

Unsupported motor settings that cannot be restored are read-only.
The [CLI defaults to both sides](../reference/apex6-cli.md#vibration-and-trigger-scenes).

## Macros

Choose a layer to see its macros, playback modes and durations. Each layer
holds up to ten macros. **New macro ID** defaults to the next free ID.
Copying a macro puts an unbound copy at that ID in the open profile.

1. Choose **New macro** to start with a tap of A, **Edit** to change an
   existing macro, or [record from the gamepad](controllers.md#controls-by-model).
   Recording captures buttons, D-pad directions and trigger presses for up to
   30 seconds. Check the final releases if you reach the 32-step limit.
2. Select a step in **Sequence** to change its event, output or delay. The
   delay is the wait before that step. A press and a release count as two
   steps. Outputs include gamepad buttons,
   [keyboard shortcuts](controllers.md#button-actions-shift-and-zones),
   mouse and consumer buttons, trigger positions and stick movement.
   You can also change playback, the repeat gap and, on compatible
   profiles, the name.
3. **Update macro** puts the sequence in the open profile. Assign it on
   **Buttons**, **Sticks** or **Triggers** in the same layer, then choose
   **Save profile** to send the changes to the controller.

**Keep draft** lets you leave the editor and **Resume draft** later, even
after navigating away or reconnecting. **Save profile** stays unavailable
until you update or discard the draft. You can still save lighting.
Renaming an unsupported stored sequence or editing its repeat gap preserves
the sequence itself. Confirming deletion removes the macro and its matching
bindings only in that layer.

## Profile library and reconnects

The app retains unsent mapping, feedback and lighting edits on reconnect.
If the pad is running a different profile, switch back and use **Check
again** when prompted. [Reloading or switching](controllers.md#save-and-switch-profiles)
can discard drafts.

Use **Controller → Profile library** to [copy a profile](controllers.md#copy-a-profile).
The library is also available under **Devices** while disconnected. Select
**Apex 6** to import, export or remove saved profiles. Check the destination,
any conversion and playback warnings before restoring. The app creates a
verified [recovery copy](controllers.md#gpa6-recovery-files) before restoring.
Library restores leave global settings unchanged. For [full recovery](controllers.md#gpa6-recovery-files),
use **Controller → Restore…** with the original full backup on the same
controller, firmware and slot.

[Device → Factory Reset…](controllers.md#gpa6-factory-reset)
resets the entire controller. Back up each profile you want to keep first.
On-device renaming and copying to the Switch profile are unavailable.
[Two-pad tests](../research/apex6.md#two-pad-desktop-acceptance)
cover selection, reconnects, slot changes and lighting on an Apex 5 and a Pro.

## Apex 6 and Pro firmware 9.0.8.6

The pad’s advertised mapping protocol controls which features are available.
XMUL 1.10 adds **Gyro → Tilt to stick**, **Sticks → Stick to mouse** and
per-layer control of native stick and trigger output in action zones.
After a firmware update your slots may still hold XMUL 1.9. On protocol
110, editing the mapping converts it to 1.10. Force write keeps an
unchanged mapping in its original layout on both models.
[See the firmware requirements and migration limits](../reference/apex6-cli.md#xmul-110-mappings).

## Apex 6 command line

Copy the full selector from the first command. Pass `--device` once,
especially when several pads are connected. Choose a new backup filename.

~~~bash
tools/flydigi-devices list
tools/flydigi-apex6 --device uid:YOUR_UUID info
tools/flydigi-apex6 --device uid:YOUR_UUID show
tools/flydigi-apex6 --device uid:YOUR_UUID backup original.json --full
~~~

When [reporting results](https://github.com/mkaliaha/openflydigi/issues),
include the firmware shown by `list`, the `device_type`, `features_raw`
and `format_versions` values from `info`, and whether `show` reads the
profile. Keep the UUID, MAC address and backup private.

A **full backup** includes the active slot’s mapping, lighting, motors and
the global settings shared by all four slots. Use `restore --full` with
the same controller, firmware and original slot. Keep this file private.
Omit `--full` for a portable profile without global settings. A diagnostic
`snapshot` cannot be restored.

Use **`--from-slot 1`** to check that profile 1 is active before a change.
Only `slot` switches profiles. On Apex, the older restore option `--slot 0`
also means profile 1. If a configuration write is interrupted (exit 130),
check `show` before retrying. The controller may already have received Save.

See the [Apex 6 CLI reference](../reference/apex6-cli.md) for
[recovery copies](../reference/apex6-cli.md#back-up-and-restore),
[button actions](../reference/apex6-cli.md#button-actions-and-shift-layers),
[macros](../reference/apex6-cli.md#macros), [XMUL 1.10 mappings](../reference/apex6-cli.md#xmul-110-mappings),
[trigger scenes](../reference/apex6-cli.md#vibration-and-trigger-scenes) and
[grip playback](../reference/apex6-cli.md#grip-audio).

## Game haptics

Use [xHaptics](gaming.md#apex-6-xhaptics) for game audio and rumble or
Forza Horizon 4–6 Data Out telemetry. Both Apex 6 models support trigger
waveforms. The Pro also supports linear grip waveforms. Manual and Auto
playback were verified on the Pro with Onimusha audio and Horizon 6 UDP.
Base-model trigger playback and rotary rumble remain unverified.

For native DualSense effects, use [USB DualSense emulation](gaming.md#apex-6-and-apex-6-pro-virtual-dualsense).
Both pages stay visible during playback. Stop the active session before
starting the other mode or writing settings to that pad.

### Apex 6 haptics preview

To inspect the generated samples, render a [recording](../development/xhaptics.md#render-a-recording)
or [preview a live stream](../development/xhaptics.md#preview-a-live-game).
See the [hardware results](../../PROGRESS.md#apex-6-game-audio-synthesis) for
trigger response, grip attenuation and recovery after playback.

## Apex 6 screen uploads

Select a wired controller and open **Screen**. Choose a picture or animation,
adjust its crop and timing, then choose **Send to the pad**.

**An upload replaces the stored animation.** The controller cannot export it,
and even a full backup excludes it. Keep your original file.

Click **Pick stock animation…** and select the edition marked **This
controller**. Verified local files open immediately. If the entry shows a
download size, confirm **Download from Flydigi**. You can also use **Choose
picture…** to open a local `.bin`. Factory animations preview at **40 ms per
frame**. Check the preview and click **Restore stock image** to write it.

| Controller | Stock LCD animation |
|---|---|
| Apex 6 (149) and standard Apex 6 Pro (150) | [Standard animation, 137 frames](https://space_station.flydigi.com/assets/default_screen_image_149-CKZaevgU.bin) |
| Apex 6 Pro Phantom Blade Zero (152) | [PBZ still, 11 identical frames](https://space_station.flydigi.com/assets/default_screen_image_152-DseUPZv5.bin) |
| Apex 6 Pro Zenless Zone Zero (153) | [ZZZ animation, 109 frames](https://space_station.flydigi.com/assets/default_screen_image_153-jnkQHoFE.bin) |
| Apex 6 Honkai: Star Rail Phainon (154) | [Phainon still, 10 identical frames](https://space_station.flydigi.com/assets/default_screen_image_154-BVsaLdGx.bin) |
| Apex 6 Arknights: Endfield Camille (155) | [Camille animation, 125 frames](https://space_station.flydigi.com/assets/default_screen_image_155-zRic__4l.bin) |
| Apex 6 Arknights: Endfield Arcane (156) | [Arcane animation, 117 frames](https://space_station.flydigi.com/assets/default_screen_image_156-BKVX7q--.bin) |
| Apex 6 Pro EVA Ayanami Rei (157) | [EVA animation, 46 frames](https://space_station.flydigi.com/assets/default_screen_image_157-CBcUEOIh.bin) |

The editor recognizes factory files by size and SHA-256. You can
[use another edition’s artwork](screen.md#use-another-editions-animation)
or change the crop to send a custom animation. The interval control shows
10–2500 ms in 10 ms steps and the equivalent FPS.

For a CLI download, run `tools/flydigi-screen fetch-stock 150`, replacing
`150` with the type in the table. The GUI and CLI reuse verified files in
`$XDG_DATA_HOME/openflydigi/screen/` (usually `~/.local/share/openflydigi/screen/`).
A single standard file covers Apex 5, Apex 6 and Apex 6 Pro. Use the path
printed by the command even if the filename contains a different type number.
For a CLI restore, replace `STOCK_FILE.bin` with the downloaded filename.
Check the frames offline and compare the file’s SHA-256 with the
[recorded checksums](../protocol/screen.md#stock-lcd-animations).

~~~bash
tools/flydigi-screen check STOCK_FILE.bin
sha256sum STOCK_FILE.bin
~~~

If both checks pass, send the file to the selected pad. The example uses
Flydigi’s 40 ms interval. Omit `--interval 40` to use OpenFlydigi’s default.

~~~bash
tools/flydigi-screen send STOCK_FILE.bin --interval 40 --restore-default --experimental-apex6 --device uid:YOUR_UUID
~~~

For a custom picture or animation, use `show` or `animate`.

~~~bash
tools/flydigi-screen show picture.png --experimental-apex6 --device uid:YOUR_UUID
tools/flydigi-screen animate animation.gif --interval 100 --experimental-apex6 --device uid:YOUR_UUID
~~~

The Apex 6 CLI accepts 1–150 frames and intervals of 1–2500 ms, rounded to
the nearest 10 ms with a 10 ms minimum.
It checks identity and connection before switching the screen chip, binds the
bootloader to the selected USB port, and validates each erase/write reply.
Keep the pad connected throughout writing, reset and synchronization.

**If bootloader detection times out before writing**, reconnect the USB
cable to the same port. If the controller returns in normal mode, try
another port or hub. Cable recovery is unverified on both Apex 6 models.

To restart an interrupted upload, verify the bootloader tty and resend the
complete file. Replace `--device uid:YOUR_UUID` with `--port /dev/ttyACM0`
using the actual port. Keep `--experimental-apex6`. Both Apex generations
use the same `ffaa:5555` bootloader IDs, and this mode cannot report the
controller UUID. `--restore-default` marks the supplied file as stock.
You must supply the file yourself.

On the standard Apex 6 Pro with firmware 9.0.6.8, a still image, a two-frame
animation and the stock animation all displayed correctly and preserved the
original configuration. That stock test used 100 ms per frame. The 137-frame
upload took about four minutes, followed by synchronization and restart.
All listed files passed offline checks. Playback at 40 ms and restores
on the special editions still need hardware testing.

The app does not edit LCD animation or status-bar flags or Apex 6 nicknames.
Legacy Apex 5 commands refuse Apex 6 controllers. See [Apex 6 findings](../research/apex6.md)
for input layouts, receiver timing, motor restoration limits and test fixtures.
