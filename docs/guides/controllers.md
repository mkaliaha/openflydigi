# Controller profiles, settings and accessories

[Apex 5 backup and recovery](#back-up-and-edit-an-apex-5-profile) · [Vader 5 Pro](#vader-5-pro) · [Compare GPA6 desktop controls](#apex-6-and-vader-5-pro-in-the-desktop-app) · [Apex 6 and Pro](apex6.md) · [CD2](#cd2-charging-dock)

## Common workflows

Find the firmware and full controller ID in **Devices** or with
`tools/flydigi-devices list`. Use the [same selector](setup.md#select-a-device)
on each command. Legacy writes and reads that activate a profile require a
verified controller ID. If identification fails, check `flydigi-settings show`
or `flydigi-screen status` before trying again.

**Receiver pairing is one-to-one.** A Flydigi receiver cannot switch to
another controller on the fly. When the paired pad disconnects, its
controller interface disappears. Using a different pad requires re-pairing.
You can still switch profiles on the connected controller with its shortcuts.

| Controller | Back up before editing | What to watch for |
|---|---|---|
| [Apex 5](#back-up-and-edit-an-apex-5-profile) | `tools/flydigi-mapping --device uid:YOUR_UID backup 0 profile0.bin` | Reading slot 0 activates it. Save pending changes first. |
| [Vader 5 Pro 7.1.x.x](#legacy-71xx) | Desktop backup or `tools/flydigi-mapping --device uid:YOUR_UID backup 0 profile0.bin --packed` | A raw backup omits the separate macro store. |
| [Vader 5 Pro 7.2.2.8](#gpa6-7228) | **Controller → Back up from pad…** | Full recovery includes settings shared by all profiles. |
| [Apex 6 and Pro](apex6.md) | **Controller → Back up from pad…** or [CLI backup](apex6.md#apex-6-command-line) with `--full` | Library restores keep the destination’s global settings. A full restore replaces them. |

## Apex 6 and Vader 5 Pro in the desktop app

These controls apply to **Apex 6**, **Apex 6 Pro** and **Vader 5 Pro
7.2.2.8**. Choose the pad in **Devices**, then open
**Controller** to see which of its four profiles is active.

### Save and switch profiles

Check the controller and profile number before saving. Profile and lighting
saves skip automatic backups, even with **Force write**. To keep the current
profile, use **Back up from pad** before editing.

- **Save profile** sends mappings and vibration settings together.
  **Save lighting** sends only lighting. Edits in the other editor stay
  in the app. Changes take effect immediately. The controller handles
  storage automatically, so you may lose changes if you turn it off too soon.
- Check **Force write** before saving to ask the controller to store the
  active profile immediately. This can include earlier changes on the pad
  and controller-wide settings. You can also check it after a normal save
  and click Save again without editing anything. The checkbox is off by
  default. Both editors share the same choice for the selected controller.
- **Save accepted** means the controller acknowledged a forced write
  and its active settings matched. To check persistence, reconnect after
  a restart and read the profile again.
- **Device** settings apply across all four profiles. Switches and menus
  take effect immediately. For **Sleep after**, type or step to a number,
  then click **Apply** beside it or press **Enter**. Clicking away leaves
  the controller unchanged. These controls don't create recovery files.
- **Switching in the app** asks only if the switch would discard edits.
  Cancel to keep editing. Switching in the app or on the pad can save
  changes already applied to the controller. Neither creates a backup.
  The Controller page checks
  the active slot every two seconds while visible. With no pending edits,
  the editor follows the new profile and its lighting. Changes within the
  same slot may require **Reload from pad**.

| If you see… | What to do |
|---|---|
| A different slot running with a draft open | Switch back on the pad. Use **Check again** if offered. Writes stay locked until the original controller, slot and settings match. |
| A request to discard profile, lighting or macro edits | Cancel to keep editing. Opening a dock preserves the draft. Let a write finish before changing controllers or quitting. |
| An unconfirmed write, switch or Save | Note any drafts you want to recreate. Choose **Reload from pad** and review the active profile. A failed read keeps the drafts. After an uncertain Save, reconnect and check what persisted before retrying. |
| A restore preview that no longer matches the file or destination | Cancel, reload and open the preview again. Keep the file in place until the restore finishes. |

### Copy a profile

Open **Profile library** from **Controller** or **Devices**. Choose
**Back up active slot**, switch to the destination and review **Restore
selected profile…**. Check any format conversion and playback warnings.
Apex 6 and Pro share a library. You can copy profiles across the family
with [compatible features and formats](../reference/apex6-cli.md#back-up-and-restore).
Transfers between rotary and haptic models keep the destination's grip
motor settings. GPA6 Vader has its own library.
With no pad selected, choose a family to import, export or remove saved profiles.

Library operations use the profile only, even when you import a full
backup. Keep the original file for [full recovery](#gpa6-recovery-files).

### Controls by model

| Feature | Apex 6 and Apex 6 Pro | Vader 5 Pro on GPA6 |
|---|---|---|
| Extra inputs | M1–M4, LM and RM | C, Z and M1–M6 |
| Disable a button | **Disabled** is available for ordinary gamepad actions on XMUL 1.10. | The firmware rejects Disable. **Reset this button** restores the native default for the selected layer. |
| Feedback | Trigger scenes, travel and frequency. The base model uses rotary grips and the Pro uses linear grips. | Rotary grips and independent trigger vibration. The firmware advertises trigger vibration only. |
| Lighting and display | **Vibration light effect** and wired **Screen** uploads on pads with a display. | Six base effects. The editor preserves the light sync flag. The controller has no display. |
| Virtual DualSense | [USB DualSense mode](gaming.md#apex-6-and-apex-6-pro-virtual-dualsense) | Unavailable. **Allow third-party control** only changes a permission on the pad. |

**Tilt to stick**, **Stick to mouse** and zone output suppression require
XMUL 1.10 (protocol 110). Vader 7.2.2.8 reports 110. On Apex, check the
firmware. **Tilt to stick** uses the firmware default until you select
**Choose buttons**. Assign at least one button or restore the default
to activate tilt.

On **Macros**, select the layer. The app suggests a free **New macro ID**.
Choose **Record a macro → Start recording** and wait for **Stop** before
playing the sequence on the selected Linux gamepad. A detected controller
or slot change discards the capture. After recording, the sequence opens
in the [macro editor](apex6.md#macros). Review the steps, choose **Update
macro** and assign it to a button in that layer.

**Vibration → Test vibration for 10 seconds** uses the settings on the pad.
Hold either trigger past 20% for rumble. Release both to stop the motors
before changing profiles. The app checks the controller UUID and active
slot before each hold. During a hold it checks the open device for
disconnects without sending [status queries that can disturb rumble](../research/apex6.md#native-engine-restoration-investigation).
A slot change can go undetected until the next press.
See the [Apex hardware results](../../PROGRESS.md#apex-6-validation)
and [Vader firmware replay](../research/vader5.md#guarded-configuration).
Vader recording and vibration tests used simulated Linux input and output.

### Button actions, Shift and zones

In **Buttons**, the summary under **Button** lists every override in the
selected layer, including saved mappings and pending edits. Open the list
to see each output or action count. A plain button name uses the layer's
default. **No actions** means an empty override is still present. Choose
**Reset this button** to remove it.

To assign **Left Shift + A** to M1, select **M1** and add an action.
Choose **Output → Keyboard key → Press to bind**, hold Left Shift, press A
and release. Capture uses physical keys pressed after you start. You can
combine modifiers with one ordinary key or press modifiers alone. A second
ordinary key or an unsupported key leaves the binding unchanged.

**Esc** cancels capture. To bind Escape or a shortcut the desktop intercepts,
click the key name, search the list and check the left or right modifiers.
Key names follow US keyboard positions. Expand **Numeric values** to see
or edit the stored usage ID and modifier mask.

Stick and trigger zones and macro steps use the same controls. In a macro,
assign the same shortcut to both the **Press** and **Release** steps before
choosing **Update macro**. Choose **Save profile** to send the changes.

On **Vader 5 Pro 7.2.2.8** and **Apex 6 and Pro 9.0.8.6**, long
press takes 300 ms regardless of the stored value. For each button in a
layer, use at most one Toggle and one of each timed action. Two Toggles can
leave a button held. Remove the extra Toggle before changing the target.

- **Chords and macros.** Add a **While held** action per output. Allow at
  most two Turbo buttons, four macros, three keyboard usages and one
  consumer key at a time, including macro outputs. Put a delay after release
  to separate repeated taps. Use **While held** or **Once on press** for a
  delayed macro. A 19 ms pulse can cut off macros that depend on a held input.
- **Analog outputs.** New trigger bindings start at full pressure (255).
  Zero can cancel a physical pull. In a macro, set trigger or stick position
  on Press. Release ignores stored coordinates and centers the stick. You
  can move or copy an existing Release with coordinates.
- **Shift.** Bind an existing layer on Base. Use **While held → Hold Shift
  layer** for a temporary change or **While held → Toggle Shift layer** to
  alternate. Repeating **Long press** or **Double press** with Toggle Shift
  can select the same layer again. Tap once briefly to return to Base.
  An immediate Shift can interrupt other actions or leave a Toggle active.
  Try **Single press → X** with **Long press → Hold Shift layer** to tap for X
  and hold for Shift. Each layer starts from native button defaults. Add
  any desired Base remaps or zones explicitly.
- **Response curves.** Equal Start and End inputs bypass the curve. For a
  step, keep the input window open and put two midpoints at the same input.
  If a trigger zone works only once, widen it or reduce the jump in the
  curve. Test several full pulls and releases.

### GPA6 recovery files

The app verifies a recovery copy before a restore or factory reset. If verification fails,
it stops before sending changes. Keep these files private because they
contain the controller ID. Paths below are relative to
`$XDG_DATA_HOME/openflydigi`, normally `~/.local/share/openflydigi`.

| Controller | Factory reset | Restore |
|---|---|---|
| Apex 6 or Pro | `apex6/recovery/` | `apex6/profiles/` (**Before restore**) |
| GPA6 Vader | `vader5/recovery/` | `vader5/recovery/` |

Existing copies from earlier profile switches, profile edits and lighting edits remain usable.

- **Profile only.** Import the JSON in **Profile library** or select the
  existing recovery entry. Restore to the intended slot.
- **Profile and global settings.** Use the original full backup on the
  original controller, firmware and slot. Choose **Controller → Restore…**,
  check the source, slot and any playback warnings, then confirm **Restore
  profile and settings**. The app saves a recovery copy before writing.
  The [Apex CLI](../reference/apex6-cli.md#back-up-and-restore) uses
  `restore --full` for the same operation.
- For an older settings-only record in `apex6/settings-recovery/`, find the field
  under `setting` and re-enter its old value from `settings` on **Device**.

If the app cannot confirm a write, select **Reload** and check the value
before editing again. The controller may already have applied it.

### GPA6 factory reset

On supported **Apex 6**, **Apex 6 Pro** and **GPA6 Vader 5 Pro** controllers,
select the controller and open **Device → Factory Reset…**. Check the model, firmware
and full UUID before choosing **Erase all profiles and reset**.

**This cannot be undone.** The controller restores its built-in defaults
for all four profiles and global settings. Unsaved edits, user calibration
and pairing information can be lost. You may need to reconnect, pair and
calibrate the controller again.

OpenFlydigi creates a [recovery copy](#gpa6-recovery-files) of the active
profile on the controller and global settings. It keeps existing local
profiles and backups. Back up any other profiles you want to keep first.
The copy excludes unapplied desktop edits, calibration and pairing.

For the command line, choose the command for your controller. Replace
`YOUR_UUID` with the full value from `tools/flydigi-devices list`.
Type `RESET` only after checking the warning. Press Enter to cancel.

~~~sh
tools/flydigi-apex6 --device uid:YOUR_UUID factory-reset
tools/flydigi-vader5 --device uid:YOUR_UUID factory-reset
~~~

The controller can acknowledge the request before it restarts. OpenFlydigi
sends it once, then looks for the same UUID and reads back profile 1 and
global settings. It cannot verify the other slots, calibration or pairing.
An **unverified** result can mean the reset already happened, including
when the active profile was already at its defaults. Reconnect or pair the
same controller and reload it. **Do not repeat the reset to check.**

## Vader 5 Pro

The device list distinguishes the standard model (130), Dragon Ball Z
(144) and Elysia Elite (145). An unlisted edition on the Vader 5 Pro USB
interface appears with its DeviceType. Compatible profiles transfer between
editions using the same driver. Keep a separate backup for each controller.

Check the **controller firmware** in **Devices** or with
`tools/flydigi-devices list`. The two drivers use different profile formats.
Unknown firmware and device combinations stop at identification. Neither
driver supports a display or DualSense emulation.

### GPA6 7.2.2.8

**Experimental.** Tests cover [firmware emulation](../research/vader5.md#guarded-configuration).
OpenFlydigi still needs physical USB, receiver, playback and reconnect tests.
With [RF firmware 1.0.4.8](../research/vader5.md#wireless-input), held buttons
can register extra presses over 2.4 GHz. Try a USB cable if this happens.
Use a spare profile and keep a full backup. Selecting the pad reads only its
active slot.

1. Choose **Controller → Back up from pad…** and a new filename. This
   captures the active profile, macros, lighting, motors and controller-wide
   settings, including changes already on the pad. Keep the file private.
2. Select a profile. Avoid remapping buttons on the
   pad during the switch. It can save a remap made after the backup.
   If a change is reported, choose **Reload from pad** and check the slot.
3. C, Z and M1–M6 can trigger actions but cannot be gamepad outputs.
   Use [Save profile](#save-and-switch-profiles). Check actual
   playback, reconnect and reload. A matching read alone cannot establish
   that the firmware activated a mapping.
4. To keep global settings, [copy just the profile](#copy-a-profile).
   To replace them, use [full recovery](#gpa6-recovery-files).

The [Vader GPA6 CLI](../reference/vader5-cli.md) uses the same backup files
and numbers slots 1–4. **Devices → Save diagnostics…** can work even with
unsupported data. Its snapshot cannot be restored.

**Trigger and stick zones.** Start trigger zones at 6–250 with the default
response. Lower starts can leave a button held after release. With an
inverted response from 255 to 0, a 0–180 zone stays active at full squeeze
and releases on return. A 64–180 zone also releases at full squeeze.
Stick zones can start at 0–250. Select **8 directions** for diagonals.

To migrate a profile that combines custom trigger curves and action zones,
clear the affected zones in **Triggers** or reset the corresponding response
curves. Clear zones with equal start and end values or Shift targets. The
app keeps partial repairs in the draft and identifies the remaining side
and layer. Save profile becomes available once the profile can migrate.

### Legacy 7.1.x.x

Select the receiver in **Devices**. Save pending changes first. Reading
a profile can activate its slot. Lighting follows the open profile.
**Triggers** edits the [travel window](../protocol/profiles.md#trigger-travel-at-offset-123-j3).
Trigger vibration settings require GPA6.

**Back up v3.2 macros with the desktop app or `backup --packed`.** The
[packed format](../protocol/profiles.md#reading-editing-and-backups)
includes the 840-byte profile and a separate macro store (1,660 bytes on
7.1.5.4). Both interfaces accept 2,460-byte packed backups too. Apex 5 and
Vader profiles are incompatible even when both files are 840 bytes long.

Choose a new filename. This command activates slot 0 and saves a backup.

~~~bash
tools/flydigi-mapping --device uid:YOUR_UID backup 0 profile0.bin --packed
~~~

[Select the destination controller](setup.md#select-a-device) for restore.
A packed profile can move to another legacy Vader edition with compatible
formats. This command replaces the slot’s recordings and saves the profile to flash.
Review the controller, slot and both macro lists before typing `replace`.
**An empty incoming store erases all recordings in that slot.**

~~~bash
tools/flydigi-mapping --device uid:YOUR_UID restore 0 profile0.bin --save
~~~

For scripts, `--replace-macros` skips the packed restore prompt. Without
`--save`, restore stages the changes in memory. On v3.1 the CLI warns that
a profile-only backup may omit [onboard recordings](../protocol/profiles.md#checking-an-empty-macros-page)
and refuses to label it a packed backup.

| Restoring a raw v3.2 profile | Effect on separate recordings |
|---|---|
| CLI or desktop **Keep current macros** | Keeps the slot’s recordings. The desktop uses its last read or verified Apply, excluding discarded local edits. |
| Desktop **Clear macros** | Applying the draft removes every recording, including ones the editor cannot display. |
| Desktop **Cancel** | Leaves the draft unchanged. |

Raw files omit the macro store. Check **Buttons** and **Macros** before
applying a draft because a restored binding can refer to a missing
recording. Packed files supply their own recordings.

**Use Apply and save for macro playback.** In [7.1.5.4 replay](../protocol/profiles.md#vader-5-pro-firmware-replay)
Apply alone staged the bytes in memory. Keep the slot active until Save
finishes. Back up before re-recording a button on the pad. Replacing one
recording on the pad can make another unavailable. If the editor reports
read-only recordings, save a desktop backup. Duplicate pointers can
prevent the app from safely rebuilding the table.

**Hardware limits.** [Receiver reads](https://github.com/mkaliaha/openflydigi/pull/3)
were verified on controller 7.1.4.4 and receiver 0.4.6.7. A single-profile
restore stalled during macro transfer. [Writes, trigger travel and recovery
need hardware verification](../../PROGRESS.md#vader-5-boundaries). Use a
spare profile. After saving, test the [onboard](#turbo-button-shortcuts-on-apex-5-and-vader-5-pro)
and edited sequences, their timing and an unrelated binding. Repeat after
a slot switch and reconnect.

## Local mapping on Vader 5 Pro 7.2.2.8

With **Device → Local mapping and Turbo** enabled, hold the extra button,
Turbo and the desired output together. For example, **Turbo + M1 + A**
sets M1 to A in [firmware replay](../research/vader5.md#onboard-inputs-and-outputs).
Holding just **Turbo + M1** can map M1 to itself. This can prevent the
whole profile from loading even if the previous mapping still plays.

- **If the profile opens**, back it up. In **Buttons**, select **Base**
  and reset or remap each affected button. For older layouts the editor
  keeps partial repairs local until the whole mapping can load on XMUL 1.10.
- **If the app reports an XMUL 1.10 self-binding**, use **Devices → Save
  diagnostics…** first. When the app offers a shortcut, hold the displayed
  combination for 1.7 seconds. This replaces the affected mapping with A.
  Release all buttons and repeat for each listed button. Read the profile
  again, then remap the buttons, choose **Reset this button** for each
  one, or restore a known-good backup for that slot.

These shortcuts have only been tested in emulation. Keep a manual backup
if you want to undo the changes after switching profiles.

## Turbo button shortcuts on Apex 5 and Vader 5 Pro

For Vader, these instructions apply to [legacy 7.1.x.x](#legacy-71xx) only.
Finish pending profile edits first. Turn on **Device → Turbo button shortcuts**
(`mapping-switch` in the CLI).
For rapid fire, press **Turbo + B** to repeat B while held. Press the same
combination again to turn it off.

On [supported firmware](../protocol/settings.md#turbo-button-shortcuts),
hold **Turbo** and an extra button for 1.5 seconds, then release both.
Use M1–M4, LM or RM on either model, or C or Z on Vader 5 Pro. For example,
after starting a recording with **Turbo + M1**, choose one of these actions.

| Action | Result |
|---|---|
| Tap A, then Turbo | M1 sends A. Edit it under **Buttons**. |
| Tap A, then B, then Turbo | M1 plays a macro. Edit its steps under **Macros**. |
| Tap Turbo without entering anything | M1 returns to its default binding. |

Use **Controller → Reload from pad** to see the changes. Reloading discards
unapplied edits. If the controller changed since the profile was opened,
the app stops the write and keeps the draft. Note the edits you want to
repeat before reloading. Keep the edited slot active for both **Apply**
and **Apply and save**. Reloading the same staged changes still lets you
save them.

If an Apex 5 recording shows a missing release, check
playback first. The [last tap can play correctly](../protocol/profiles.md#onboard-recording)
even when the editor shows two presses.

## Inspect an Apex 5

The standard Apex 5 (128), EVA (129), Wuchang (133), Honkai: Star Rail
Castorice (134), Genshin Impact Skirk · Void Star (135) and Dragon Ball Z
(136) share the same controls and firmware rules. The device picker shows
the edition unless you set a nickname. Use the reported device type to
choose the [stock screen animation](screen.md#restore-the-apex-5-stock-animation).
An unlisted edition on the Apex 5 USB interface appears as Apex 5 with
its DeviceType. Compatible profiles transfer between editions. A new
edition can use custom images even before its factory animation is listed.

**Save pending edits before running `list`.** It activates each slot in turn
and tries to restore the initial selection. Selecting it again cannot recover
unsaved working data.

~~~bash
python3 tools/hid_probe.py
tools/flydigi-devices show
tools/flydigi-settings show
tools/flydigi-mapping list
~~~

Each profile read re-seats the Apex 5 trigger motors. Use
`flydigi-devices show` to inspect identity without switching slots.
`flydigi-mapping list` returns 1 for any unreadable slot.

## Back up and edit an Apex 5 profile

**Save any pending edits first.** Reading a slot activates it and can replay its
trigger effects. With multiple controllers, use the [device selector](setup.md#select-a-device)
on every command. This example backs up the first slot on an Apex 5.
Choose a fresh filename for each backup and use it again for restore.
The backup command overwrites an existing file without prompting.

~~~bash
tools/flydigi-mapping backup 0 profile0.bin
~~~

To undo an edit, restore the saved file to the same controller and slot.
This command writes to flash.

~~~bash
tools/flydigi-mapping restore 0 profile0.bin --save
~~~

Each of these examples changes the profile and saves it immediately. Choose
the operation you need.

~~~bash
tools/flydigi-mapping set 0 m1 a --save
tools/flydigi-mapping macro-record 0 m1 --seconds 8 --save
tools/flydigi-mapping gyro 0 right --key m1 --sensitivity 60 --save
~~~

`--save` commits the change to flash. Without it, the change is working memory
and is lost when the pad sleeps, changes profile, or powers off.

For a Vader 5 Pro on 7.1.x.x, [check the backup limits](#legacy-71xx)
before using this CLI. `tools/flydigi-mapping apply SLOT` switches profiles
on both legacy models. It skips stored force-trigger engagement on Vader 5 Pro.

`flydigi-mapping to-switch SLOT` selects the source. Save your work before
using it. The desktop requires the reviewed source to be active already.
The copy may need temporary changes to the running profile. The tool checks
the original device, bank and bytes before undoing those changes. If source
verification fails, reload the source and compare it with your backup before
any Save. If the destination acknowledgement was lost, inspect the destination
separately. A failure during cleanup does not undo a destination write.

**If a write is unconfirmed**, read the controller before retrying.
Activation, Save, reset and Switch copy can return 1 even if the command
reached the pad. In the desktop app, note pending edits and use **Reload
from pad** to read the profile and lighting together. A failed read keeps
your draft.

## Factory reset

These reset commands apply to Apex 5 and legacy Vader 5 Pro 7.1.x.x.
For Apex 6, Apex 6 Pro and Vader 5 Pro 7.2.2.8, see
[GPA6 factory reset](#gpa6-factory-reset).

Both reset commands replace your edits with defaults and ask for confirmation
unless explicitly bypassed.

To reset one slot to its factory profile, run `tools/flydigi-mapping reset 0`.
On Vader 5 Pro, this writes the v3.2 factory profile and clears that slot’s
separate macro store, even if the old profile was v3.1. **An 840-byte backup
omits that store.** If the controller plays macros missing from the desktop,
[check the backup](../protocol/profiles.md#checking-an-empty-macros-page)
before resetting. The reset also writes the edition's factory RGB preset
for profiles 1, 2, and 4 (CLI slots 0, 1, and 3).
Space Station 4.2.3.1 supplies no RGB preset for profile 3, so its lighting is
preserved. A single-slot Apex 5 reset also preserves the separate RGB settings.

**Resetting all slots cannot be undone.** `tools/flydigi-mapping reset-all`
resets all four XInput profiles and removes their names.

## Apex 5 device settings

On **Device**, switches and menus take effect immediately. To change
**Sleep after**, enter the number of minutes and click **Apply** beside
the field or press **Enter**. Moving focus away leaves the timer unchanged.

Enable **Device → Switch profile from the pad** to select a profile with
**FN + A, B, X or Y**. Save changes before switching. Switching can discard
both mappings and lighting applied only in memory.

With **Controller** open, the app checks the running profile every two
seconds. The checked row shows the profile open in the editor. If the pad
is running another profile, use **Reload from pad** to open it along with
its lighting, or switch back on the pad to keep editing the original.
Apply and Save are unavailable while the profiles differ.

On Apex 5 and legacy Vader 5 Pro, **Save** from either editor saves the
running bank's mapping, macros and lighting together. Apply any changes
you want to include from the other page first. A successful Save clears
both pending-save indicators. Unapplied drafts stay in the editor. If a
change on the pad makes the previous read stale, reload before saving.

~~~bash
tools/flydigi-settings sleep 30
tools/flydigi-settings sleep never
tools/flydigi-settings show
~~~

Use 0 through 60 minutes for sleep. Zero and `never` disable the timer.
An out-of-range value exits with status 2. Every settings write except
`restart` is followed by a full read-back. If the requested setting cannot
be confirmed the command exits with status 1. Check `show` before retrying. The
`report-rate` and `xbox-home` commands require `--i-know` because their behavior
is unmeasured or ambiguous on the reference hardware.

## Apex 5 display

To put the original animation back, follow the
[Apex 5 stock restore instructions](screen.md#restore-the-apex-5-stock-animation).

The Apex 5 display upload must be wired. A wireless upload can switch the
display chip into bootloader mode without exposing the serial device needed to
finish the transfer.

**Disconnect other screen bootloaders first.** The Apex 5 uploader refuses
to switch modes if a screen bootloader is already visible. If detection times
out before writing, [reconnect the cable to the same port](screen.md#safety-requirements).
For recovery, use
`--port /dev/ttyACM0` with the actual tty in place of `--device`. Both Apex
generations use `ffaa:5555`, and the bootloader cannot report the pad UUID.
Keep a copy of your image because the device offers no image read-back.

Choose one command at a time. Both `show` and `animate` replace the stored
image. After either upload, leave the pad connected for synchronization
and restart (about 15 seconds) before running another command.

~~~bash
tools/flydigi-screen status
tools/flydigi-screen show photo.jpg
tools/flydigi-screen animate spin.gif
tools/flydigi-screen off
~~~

Encoding and preview require Pillow. The [wired Apex 5 test](../../PROTOCOL.md#8d-the-serial-path--uart-ota-over-usb-cdc-the-route-that-drives-the-panel)
transferred 14 frames in 11.2 seconds over serial. Allow extra time for USB
handover, synchronization and restart.

## CD2 charging dock

The standard dock (0) and its ten collaborations share the same controls.
The app recognizes EVA (1), Castorice (2), Skirk (3), Elysia (4),
Phantom Blade Zero (5), Phainon (6), Zenless Zone Zero (7),
Endfield Arcane (8), Endfield Camille (9) and EVA Ayanami Rei (10).
A new edition on the CD2 USB interface appears with its dock DeviceType.

~~~bash
tools/flydigi-charger show
tools/flydigi-charger light pulse
tools/flydigi-charger light breath --colour ff0055 --brightness 80
tools/flydigi-charger lighting-sync on
tools/flydigi-charger list
~~~

With several docks connected, run `tools/flydigi-charger list` and select
one with `tools/flydigi-charger --device uid:YOUR_UID show`. Use the same
selector when changing lighting or a switch. Writes require a unique target.

Each effect uploads a complete animation. Leave the dock connected until
the transfer finishes. The app and CLI read back the lighting header and
check the selected dock's UID and edition. The dock cannot return the stored frames.
If a transfer stops partway through, select the dock again and upload the
whole effect to replace any partial animation.

Switch changes apply immediately. If the dock refuses a change, the app
shows the last confirmed state. Use **Reload from dock** to check it
without losing unrelated lighting edits. The CLI returns 1 for an
unconfirmed switch change.

Turning on **Sleep while docked** makes
both devices go dark while charging. **Power display** controls the pad’s
light strip during the charging animation even with **Lighting sync** off.
Other dock effects need **Lighting sync** to appear on the pad.

After you turn off **Sleep while docked**, an **Apex 6 Pro** may return
to its own lighting effect. Toggle **Power display** off and back on for
the charging animation, or **Lighting sync** for other effects. The tested
Apex 5 resumed syncing automatically.

### Restore CD2 stock lighting

**Applying an animation overwrites the dock's only set of frames.** You cannot
back them up. The four switches keep their settings.

1. Open **Dock → Lighting → Pick stock animation…**. The first entry marked
   **This dock** matches the dock's DeviceType, including 0 for the standard dock.
   A dock with an unlisted type has no matching entry. Every choice on it is Custom.
2. Select a cached entry or confirm **Download from Flydigi** for the listed
   file size. For a local Space Station mapping, choose **Picture** in the
   effect list and open the `.dat` with **Choose picture…**. Both paths check
   the file's size and SHA-256. A name alone cannot identify the artwork.
3. Review the 162-LED preview, edition, brightness and frame time. An unchanged
   match shows **Default**. Picking another edition or changing the frame time
   shows **Custom**. Setting the original frame time again restores Default
   eligibility for a matching file.
4. Select **Apply lighting** to write. A Default header on its own cannot
   supply a preview or enable Apply. If the write fails, check the selected
   dock and deliberately send a complete animation again.

For the CLI, use the type from `list`. This example is for the standard dock.
Replace `YOUR_UID` with the dock UID. Only the last command changes lighting.

~~~bash
tools/flydigi-charger list
file=$(tools/flydigi-charger fetch-stock 0)
tools/flydigi-charger check "$file"
tools/flydigi-charger --device uid:YOUR_UID send "$file" --restore-default
~~~

`fetch-stock` accepts types 0 through 10 and prints the verified path. It
reuses files under `$XDG_DATA_HOME/openflydigi/dock/cd2/` (normally
`~/.local/share/openflydigi/dock/cd2/`). Only a download needs curl.
`check` verifies the original file and decoded Default payload offline.
Neither command opens a dock. `send --restore-default` refuses a mismatch.
Omit `--restore-default` to explicitly send the file as Custom, even for
the same edition. Neither send variant downloads anything.

[Stock files and transfer details](../research/devices.md#cd2-stock-mappings)
describe the Space Station references. Physical playback and persistence
of these restores still need verification.
