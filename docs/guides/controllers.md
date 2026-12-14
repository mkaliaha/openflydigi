# Controller profiles, settings and accessories

[Apex 5 backup and recovery](#back-up-and-edit-an-apex-5-profile) · [Vader 5 Pro](#vader-5-pro) · [Compare GPA6 desktop controls](#apex-6-and-vader-5-pro-in-the-desktop-app) · [Apex 6 and Pro](apex6.md) · [CD2](#cd2-charging-dock)

## Common workflows

Use the selector from `tools/flydigi-devices list` when several pads are attached.
The settings and profile formats depend on the model.

| Workflow | Apex 5 | Apex 6 / Apex 6 Pro |
|---|---|---|
| Read settings | `tools/flydigi-settings --device uid:YOUR_UID show` | `tools/flydigi-apex6 --device uid:YOUR_UUID settings` |
| Back up a profile | `tools/flydigi-mapping --device uid:YOUR_UID backup 0 profile0.bin` activates and reads slot 0. Save pending edits first. | Controller → Profile library → Back up active slot, or `tools/flydigi-apex6 --device uid:YOUR_UUID backup profile.json` |
| Try a profile change | Apply changes in working memory. Save to keep the edit after a slot switch or power loss. | An applied mapping survived both a slot switch and a restart on Pro firmware 9.0.6.8. To undo a trial, reapply the original values or restore the saved profile package to its original slot. |
| Display upload | Screen page or `tools/flydigi-screen`, over USB | Screen page over USB, or [CLI upload](apex6.md#apex-6-screen-uploads) with `--experimental-apex6 --device uid:YOUR_UUID` |

The [Apex 6 guide](apex6.md) covers native desktop editors, profile restoration
and the local profile library. See [Apex 6 DualSense setup](gaming.md#apex-6-and-apex-6-pro-virtual-dualsense)
for the experimental USB relay.

## Apex 6 and Vader 5 Pro in the desktop app

This comparison covers [Apex 6 and Apex 6 Pro](apex6.md) and **Vader 5 Pro
7.2.2.8, DeviceType 130**. For a Vader on 7.1.x.x, see the
[legacy instructions](#vader-5-pro).

Select the controller in **Devices**. All three models use the same sidebar
sections for configuration. On **Controller**, choose one of four profiles
or open **Profile library**. **Switching profiles can make an
applied change permanent, even without Save.** Back up before experimenting.

If you switch on the pad, the app automatically opens the running profile
and its lighting when there are no unapplied edits. **Controller** checks
every two seconds while visible. With edits in progress, the app keeps
them on the original profile and blocks writes. Choose **Reload from pad**
to start over, or switch back and let the app verify the original profile.
If it offers **Check again**, use it with the original profile running.
Changes to lighting or vibration within the same profile can require
an explicit Reload.

When you select a different profile in the app, confirm the switch.
The app backs up the outgoing profile and verifies the copy before
switching. A switch made on the controller bypasses that backup.

- Check the controller and slot in the **Apply** or **Save** prompt.
  Save queues the entire running profile, including earlier changes you
  already applied. It can also persist controller settings. Changes still
  in the other editor stay in the app.
- **Device** writes each change immediately across all four profiles.
  **Lighting** has its own Apply button. The other editors apply mappings
  and vibration together. An unapplied edit stays in its own editor.
- **Buttons**, **Macros**, **Sticks**, **Triggers** and **Gyro** share the
  Shift, macro, response curve, action zone and motion editors. Tilt to
  stick, stick to mouse and zone output suppression require protocol 110.
  Vader 7.2.2.8 reports 110. On Apex, availability depends on firmware.
- **Record a macro** captures input from the selected Linux gamepad.
  Choose a free **New macro ID** first. Wait until the button
  says **Stop recording** before playing the sequence. Stay on the same
  profile while recording. A detected profile or controller change
  discards the capture.
  Review the draft, choose **Update macro** and assign it to a button.
  **Vibration** offers a ten-second rumble test with the settings on the
  controller. Hold either trigger past 20% and release both to stop rumble.
  A detected controller or slot change stops the test. On Apex 6, status
  reads [interrupt held rumble](../research/apex6.md#native-engine-restoration-investigation),
  so the app checks before each hold and after release. Vader checks
  throughout the hold. Release both triggers before changing profiles.
- Open **Profile library** from **Controller** or **Devices**. The list
  follows the selected pad and includes profiles from other pads in the
  same family. Apex 6 and Pro share a format. GPA6 Vader has its own.
  With no compatible pad selected, choose a family to import, export or
  remove profiles. Existing backups stay in their original folders.
- To copy a profile, back up the active slot, switch to the destination
  and review **Restore selected profile…**. The app checks compatibility
  with the destination firmware and keeps its controller-wide settings.
- When a controller has unapplied profile edits, lighting changes or a macro
  draft, the app asks before switching controllers. Cancel to keep editing.
  Opening the dock keeps the controller draft. Wait for a Vader write to
  finish before quitting or switching to a different controller.
- If the app cannot verify your draft when the original slot returns,
  **Check again** repeats the read. The draft stays locked if the original
  controller or reviewed bytes differ. To start over, reload and confirm
  discarding the edits.
- If a profile switch or Save is unconfirmed, use **Reload from pad** before
  editing again. Note any drafts you want to recreate before confirming
  reload. A failed recovery read keeps those drafts. After an uncertain
  Save, reconnect and check what persisted before deciding to save again.

On **Vader 5 Pro 7.2.2.8** and **Apex 6 Pro SKU 150, 9.0.8.6**, long
press takes 300 ms even if the profile stores a different value. For each
button in a layer, use at most one Toggle and one of each timed action.
Two Toggles can leave a button held. Remove the extra Toggle before
changing the target. For a chord, add a **While held** action for each
output. Allow for at most two Turbo buttons, four macros, three keyboard
usages and one consumer key at a time, including outputs inside macros.
Separate repeated taps with a delay after release or they can merge into
one hold. New trigger bindings start at full pressure (255). An explicit
zero can cancel a physical pull. In a macro, set the position on Press.
Release ignores it.
Stick Release centers the stick. You can move or copy an existing Release
with stored coordinates. Use Press to set a new position.

Bind Shift actions on Base and select an existing Shift layer. Choose
**While held → Hold Shift layer** for a temporary change or **While held →
Toggle Shift layer** to alternate on each press. Repeating **Long press**
or **Double press** with Toggle Shift can select the same layer again.
Tap once briefly to return to Base. An immediate Shift can interrupt
other actions on that button or leave a Toggle active. For example, use
**Single press → X** with **Long press → Hold Shift layer** to tap for X
and hold for Shift. A Shift layer uses the
controller's native button defaults where it has no override. Add any
Base remaps or zones you also want in that layer explicitly. To run
a delayed macro, use **While held** or **Once on press**. A 19 ms pulse
can cut off a macro that depends on a held input.

If Start and End have the same input value, the controller bypasses the
curve. To create a step, keep the input window open and put two midpoints
at the same input. Try several full pulls and releases. If a trigger zone
only works once, widen it or reduce the jump in the curve.

**Tilt to stick** starts with firmware-default activation. If you select
**Choose buttons**, assign at least one button. Clearing the last button
prevents tilt from activating until you assign one or restore the default.

| Feature | Apex 6 and Apex 6 Pro | Vader 5 Pro on GPA6 |
|---|---|---|
| Extra inputs | M1–M4, LM and RM | C, Z and M1–M6 |
| Disable a button | **Disabled** is available for ordinary gamepad actions on protocol 110. | The firmware rejects Disable. **Reset this button** removes the selected layer's override and restores the native default. |
| Feedback | Trigger scenes, travel and frequency. The base model uses rotary grips and the Pro uses linear grips. | Rotary grips and independent trigger vibration. The firmware advertises trigger vibration only. |
| Lighting and display | **Vibration light effect** and wired **Screen** uploads on pads with a display. | Six base effects. The editor preserves the light sync flag. The controller has no display. |
| Recovery | Profile copies contain mapping, lighting and motors. Global settings have separate recovery records. | A full recovery copy includes global settings and restores to the original controller and slot. |
| Virtual DualSense | [USB DualSense mode](gaming.md#apex-6-and-apex-6-pro-virtual-dualsense) is available. | The relay is unavailable. **Allow third-party control** only changes a permission on the pad. |

See the [Apex hardware results](../../PROGRESS.md#apex-6-validation) and
[Vader firmware replay](../research/vader5.md#guarded-configuration).
Vader recording and vibration tests used simulated Linux input and output.
Physical testing is still pending.

### GPA6 recovery files

The desktop verifies a private copy before writing from a profile or
lighting editor. If the copy fails, the app stops before sending changes.
Keep these files private because they contain the controller ID. Paths
below are relative to `$XDG_DATA_HOME/openflydigi`, normally
`~/.local/share/openflydigi`.

| Controller and action | Where to find the previous values | How to recover |
|---|---|---|
| Apex 6 or Pro profile and lighting edits | `apex6/recovery/` | Import the JSON in **Profile library** with Apex 6 selected and review the destination before restoring. |
| Apex 6 or Pro switch or restore | Profile library (Apex 6) | Select the outgoing profile backup and restore it to the original slot. |
| Apex 6 or Pro device setting | `apex6/settings-recovery/` | Find the changed field under `setting`. Re-enter its old value from `settings` on **Device**. These records are for manual recovery. |
| GPA6 Vader profile, lighting, setting, switch or restore | `vader5/recovery/` | Select the original controller and slot, then use **Controller → Restore…**. This also restores global settings. |

An unchanged Apex device setting and the Apex settings CLI create no
automatic recovery file. If the app cannot verify a settings rollback,
reload the controller before editing again. The lock covers every slot.

## Vader 5 Pro

**Check the controller firmware in Devices or with `tools/flydigi-devices list`.**
The main chip version determines which driver to use. Unknown firmware
and device combinations stop at identification.

**On 7.2.2.8 (GPA6), DeviceType 130**, support is experimental. Use a spare
profile and keep a full backup. Selecting the pad reads only its active slot.

1. Open **Controller → Back up from pad…** and choose a new filename.
   This captures the active profile, including macros, lighting and motor
   data, plus controller-wide settings. It includes pending changes on the
   pad and the full controller ID. Keep the file private.
2. On **Controller**, select a profile and confirm the switch. Switching
   can save the outgoing profile and discards unapplied drafts in the app.
   Avoid remapping buttons on the pad during the switch. If the app
   reports a concurrent change, choose **Reload** and check the active
   slot. The outgoing profile may include a remap made after the backup.
   The editor follows a switch on the pad automatically when clean.
3. Edit the profile from the sidebar. C, Z and M1–M6 can trigger actions.
   They cannot be gamepad outputs. **Apply** writes and verifies RAM.
   **Apply and save** also requests persistence of the entire active profile
   and global settings. Use **Save** for changes already applied.
4. To copy a profile, use **Profile library → Back up active slot**,
   switch to the destination and choose **Restore selected profile…**.
   Importing a full backup into the library extracts only its profile.
5. For full recovery, return to the original controller, firmware and slot.
   Choose **Controller → Restore…**, review the source and confirm. This
   also replaces global settings. Use **Save** to request persistence.
   Check actual playback, reconnect and reload. A matching read alone
   cannot show that the firmware activated a mapping.

Leave the backup file in place until the restore finishes. If you edit or
replace the file, change the destination, or switch slots after opening the
preview, cancel it and review the current profile again. Check the scope in
the prompt. A library copy keeps the destination’s global settings, while a
full restore includes them.

**Start trigger zones at 6–250 with the default response.** Lower starts
can leave a button held after release. On an inverted Vader trigger,
place the zone below the resting output. With a response falling from
255 to 0, a 0–180 zone stays active at full squeeze and releases on
return. A 64–180 zone also releases at full squeeze.
Stick zones can start at 0–250. Select **8 directions**
to use diagonals. If a stored zone has a warning, edit the start value
or clear the zone and add a replacement.

If an older profile combines custom trigger curves and action zones,
the vendor migration rule requires a repair. In **Triggers**, clear
the affected zones or reset the corresponding response curves. Clear
zones that have equal start and end values or Shift targets. The app
keeps partial repairs in the draft and identifies any remaining side and
layer. Apply and Save become available once the profile can migrate.

The [Vader GPA6 CLI](../reference/vader5-cli.md) uses the same backup files
and numbers slots 1–4. **Devices → Save diagnostics…** remains available
even for some unsupported data. Its diagnostic snapshot cannot be restored.
[Issue #13](https://github.com/mkaliaha/openflydigi/issues/13) tracks
receiver, wired USB, physical playback and reconnect testing.

**On 7.1.x.x**, select the receiver in **Devices**. A profile read can
change the active slot. Lighting follows the open profile in the desktop
app. Save any changes you want to keep before switching profiles.
Use the desktop app or `backup --packed` to include the v3.2 macro
store. This [packed backup](../protocol/profiles.md#reading-editing-and-backups)
contains the 840-byte profile and, on firmware 7.1.5.4, a 1,660-byte
macro transfer. Both interfaces also accept older 2,460-byte packed backups.
Apex 5 and Vader 5 Pro backups use different profile formats, even when
both files are 840 bytes long. Restore a backup to a matching profile format.

Choose a fresh filename and the [same controller](setup.md#select-a-device)
for both commands. The first command activates slot 0 and saves a backup.
Run the second only to restore it, replacing the slot’s recordings and
saving the active profile to flash.

~~~bash
tools/flydigi-mapping --device uid:YOUR_UID backup 0 profile0.bin --packed
tools/flydigi-mapping --device uid:YOUR_UID restore 0 profile0.bin --save
~~~

Review the controller, slot and current and incoming macros. Type `replace`
to continue. Even an empty incoming store replaces all recordings. For
scripts, `--replace-macros` skips the prompt. Without `--save`, restore
only stages the changes in memory.

**A raw CLI backup has no separate macro store.** Without `--packed` the
CLI saves the 840-byte profile and keeps the slot’s live macros on restore.
If a Vader reports v3.1, the CLI warns that a profile-only backup may omit
[onboard recordings](../protocol/profiles.md#checking-an-empty-macros-page)
and refuses to label it a packed backup.

When you open a bare v3.2 file with **Restore from a file** in the
desktop app, choose how to prepare the draft.

- **Keep current macros** uses the recordings last read from the selected
  slot or verified after Apply. Any local macro edits you agreed to discard
  are excluded.
- **Clear macros** prepares an empty macro store. Applying this draft removes
  every recording in the slot, including any the editor cannot display.
- **Cancel** leaves the draft unchanged.

Both choices restore the button mappings from the file. A button assigned
to a missing recording may do nothing. Check **Buttons** and **Macros**
before applying the draft. A packed desktop backup supplies its own
recordings and skips this choice.
[Check receiver support](../../PROGRESS.md#vader-5-boundaries) before making changes.

**Use Apply and save for macro playback.** On [emulated firmware 7.1.5.4](../protocol/profiles.md#vader-5-pro-firmware-replay),
Apply alone stages the bytes in memory. Keep the edited profile active
until the save finishes. **Back up before re-recording a button on the
controller.** In an offline test, replacing the first of three recordings
on the controller made the third one unavailable. Replacing it in the
editor preserved both other recordings.

If the Macros page warns that recordings are read-only, save a desktop
backup before doing anything else. Some firmware-generated tables have
duplicate pointers. The app shows each readable recording once and blocks
edits that would rebuild the table and risk losing another recording.

Physical verification is still pending. Use a spare profile for this check.

1. Note the controller and receiver firmware, connection and active slot.
   Save a desktop backup before changing anything.
2. Use [Turbo button shortcuts](#turbo-button-shortcuts-on-apex-5-and-vader-5-pro)
   to record a short sequence on an unused paddle. Reload the slot and
   check the trigger in **Buttons** and the steps in **Macros**.
3. Build a different sequence on another free button. Use **Apply and save**,
   check both sequences in a gamepad tester and reload from the controller.
4. Switch away and back, then reconnect. Check both sequences, their timing
   and an unrelated binding. Keep the original backup for recovery.

The Vader 5 Pro has trigger motors instead of force triggers and has no display.
On legacy firmware, **Triggers** edits the [travel window](../protocol/profiles.md#trigger-travel-at-offset-123-j3)
in the profile. This uses the vendor layout and still needs a physical Vader test.
Only the GPA6 editor offers trigger vibration settings. Neither driver offers a DualSense relay.
[@zetlaska’s receiver measurements](https://github.com/mkaliaha/openflydigi/pull/3)
used controller firmware 7.1.4.4 and receiver firmware 0.4.6.7. A single-profile
restore previously stalled during macro transfer and needs a separate hardware retest.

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

These shortcuts have only been tested in emulation. The app still requires
a restorable backup before writing or switching profiles.

## Turbo button shortcuts on Apex 5 and Vader 5 Pro

For Vader, these instructions apply to legacy 7.1.x.x only.
Finish pending profile edits first. Turn on **Device → Turbo button shortcuts**
(called **Mapping switch** in beta 1, or `mapping-switch` in the CLI).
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

**Save pending edits before running `list`.** It activates each slot in turn
and tries to restore the initial selection. Selecting it again cannot recover
unsaved working data.

~~~bash
python3 tools/hid_probe.py
tools/flydigi-devices show
tools/flydigi-settings show
tools/flydigi-mapping list
~~~

Each profile read re-seats the Apex 5 trigger motors.
Use `flydigi-devices show` to inspect identity without switching slots.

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

For a Vader 5 Pro on 7.1.x.x, [check the backup limits](#vader-5-pro)
before using this CLI. `tools/flydigi-mapping apply SLOT` switches profiles
on both legacy models. It skips stored force-trigger engagement on Vader 5 Pro.

`flydigi-mapping to-switch SLOT` selects the source. Save your work before
using it. The desktop requires the reviewed source to be active already.
The copy may need temporary changes to the running profile. The tool checks
the original device, bank and bytes before undoing those changes. If source
verification fails, reload the source and compare it with your backup before
any Save. If the destination acknowledgement was lost, inspect the destination
separately. A failure during cleanup does not undo a destination write.

## Factory reset

These reset commands apply to Apex 5 and legacy Vader 5 Pro 7.1.x.x.
On GPA6 controllers use a [profile backup](#apex-6-and-vader-5-pro-in-the-desktop-app)
for recovery.

Restoring a backup writes your saved configuration. A factory reset replaces
it with defaults. Both reset commands ask for confirmation unless explicitly
bypassed.

To reset one slot to its factory profile, run `tools/flydigi-mapping reset 0`.
On Vader 5 Pro, this writes the v3.2 factory profile and clears that slot’s
separate macro store, even if the old profile was v3.1. **An 840-byte backup
omits that store.** If the controller plays macros missing from the desktop,
[check the backup](../protocol/profiles.md#checking-an-empty-macros-page)
before resetting. The reset also writes the edition's factory RGB preset
for profiles 1, 2, and 4 (CLI slots 0, 1, and 3).
Space Station 4.2.3.1 supplies no RGB preset for profile 3, so its lighting is
preserved. A single-slot Apex 5 reset also preserves the separate RGB settings.

**Resetting all slots cannot be undone.** The command
`tools/flydigi-mapping reset-all` sends command 175, resets all four XInput
profiles and removes their names.

## Apex 5 device settings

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

Encoding and preview require Pillow. Uploads take about 25 seconds per frame,
and the controller reboots after an upload. Keep animations short.

## CD2 charging dock

~~~bash
tools/flydigi-charger show
tools/flydigi-charger light pulse
tools/flydigi-charger light breath --colour ff0055 --brightness 80
tools/flydigi-charger lighting-sync on
tools/flydigi-charger list
~~~

With several docks connected, run `tools/flydigi-charger list` and select
one with `tools/flydigi-charger --device uid:YOUR_UID show`. Use the same
selector when changing lighting or a switch.

Each effect uploads a complete animation. Leave the dock connected until
the transfer finishes. The app and CLI read back the lighting header and
check the selected dock's UID. The dock cannot return the stored frames.
If a transfer stops partway through, select the dock again and upload the
whole effect to replace any partial animation.

Switch changes apply immediately. Turning on **Sleep while docked** makes
both devices go dark while charging. **Power display** controls the pad’s
light strip during the charging animation even with **Lighting sync** off.
Other dock effects need **Lighting sync** to appear on the pad.

After you turn off **Sleep while docked**, an **Apex 6 Pro** may return
to its own lighting effect. Toggle **Power display** off and back on for
the charging animation, or **Lighting sync** for other effects. The Apex 5
resumed syncing on its own in the same test.
