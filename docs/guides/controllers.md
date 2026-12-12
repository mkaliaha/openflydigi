# Controller profiles, settings and accessories

[Apex 5 backup and recovery](#back-up-and-edit-an-apex-5-profile) · [Vader 5 Pro](#vader-5-pro) · [Compare GPA6 desktop controls](#apex-6-and-vader-5-pro-in-the-desktop-app) · [Apex 6 and Pro](apex6.md) · [CD2](#cd2-charging-dock)

## Common workflows

Use the selector from `tools/flydigi-devices list` when several pads are attached.
The settings and profile formats depend on the model.

| Workflow | Apex 5 | Apex 6 / Apex 6 Pro |
|---|---|---|
| Read settings | `tools/flydigi-settings --device uid:YOUR_UID show` | `tools/flydigi-apex6 --device uid:YOUR_UUID settings` |
| Back up a profile | `tools/flydigi-mapping --device uid:YOUR_UID backup 0 profile0.bin` activates and reads slot 0. Save pending edits first. | Controller → Apex 6 profile library → Back up active slot, or `tools/flydigi-apex6 --device uid:YOUR_UUID backup profile.json` |
| Try a profile change | Apply changes in working memory. Save to keep the edit after a slot switch or power loss. | An applied mapping survived both a slot switch and a restart on Pro firmware 9.0.6.8. To undo a trial, reapply the original values or restore the saved profile package to its original slot. |
| Display upload | Screen page or `tools/flydigi-screen`, over USB | Screen page over USB, or [CLI upload](apex6.md#apex-6-screen-uploads) with `--experimental-apex6 --device uid:YOUR_UUID` |

The [Apex 6 guide](apex6.md) covers native desktop editors, profile restoration
and the local profile library. See [Apex 6 DualSense setup](gaming.md#apex-6-and-apex-6-pro-virtual-dualsense)
for the experimental USB relay.

## Apex 6 and Vader 5 Pro in the desktop app

This comparison covers [Apex 6 and Apex 6 Pro](apex6.md) and **Vader 5 Pro
7.2.2.8, DeviceType 130**. For a Vader on 7.1.x.x, see the
[legacy instructions](#vader-5-pro).

All three share the button and Shift editors, manual macro editor, stick
and trigger response curves, action zones and gyro controls. They also
offer the same eight controller settings, six lighting effects, paired
grip strength and independent left and right trigger vibration.
Tilt to stick, stick to mouse and zone output suppression require mapping
protocol 110. The supported Vader firmware reports 110. On Apex, availability
depends on the firmware.

| Task | Apex 6 and Apex 6 Pro | Vader 5 Pro on GPA6 |
|---|---|---|
| Open an editor | Select the pad and choose a sidebar page such as **Buttons**. | Choose **Devices → Configure… → Read active profile**. Pick a section from **Edit** on the **Vader 5 Pro** page. |
| Change profiles | Choose one of four slots on **Controller**. | Switch on the pad, then **Reload**. The app only edits the active slot. |
| Apply edits | **Device** writes settings immediately. Lighting has its own Apply button. Mappings and feedback share the profile controls. | Settings, lighting and profile edits wait for one **Apply** or **Apply and save**. **Save** alone queues persistence of the current RAM. |
| Back up and restore | The local library stores named profiles without global settings. Compatible profiles can be reused in another slot. A restore that changes data creates a recovery entry. | JSON backups include global settings. Restore requires the original controller, firmware and slot. Every write first creates and verifies a recovery file. |
| Map extra buttons | **Buttons** offers M1–M4, LM and RM. On protocol 110, **Disabled** is available for ordinary gamepad actions. | **Buttons** offers C, Z and M1–M6. **Reset this button** restores default or inherited behavior. Disable is unavailable. |
| Create a macro | Enter steps or use **Record a macro** to capture input from the selected pad. | Enter steps manually. The app has no recorder for this firmware. |
| Configure feedback | Trigger scenes, travel and frequency controls, plus a ten-second vibration test. The base model uses rotary grips and the Pro uses linear grips. | Rotary grips and trigger vibration. The editor omits scenes and the live vibration test. |
| Customize lighting and display | **Vibration light effect** and wired **Screen** uploads on pads with a display. | The editor preserves the light sync flag without offering a switch. The controller has no display. |
| Use a virtual DualSense | [USB DualSense mode](gaming.md#apex-6-and-apex-6-pro-virtual-dualsense) is available. | The relay is unavailable. **Allow third-party control** only changes a permission on the pad. |

**Apply can persist without Save.** Back up before experimenting. Switching
slots can save pending edits on Vader. The [firmware replay](../research/vader5.md#guarded-configuration)
verified recovery on all four slots. Physical Vader testing is still pending.
See [Apex hardware coverage](../../PROGRESS.md#apex-6-validation) for results by model.

## Vader 5 Pro

**Check the controller firmware in Devices or with `tools/flydigi-devices list`.**
The main chip version determines which driver to use. Unknown firmware
and device combinations stop at identification.

**On 7.2.2.8 (GPA6), DeviceType 130**, support is experimental. We tested
the [firmware in emulation](../research/vader5.md) without a physical Vader.
Use a spare profile. Finish any pending changes before switching profiles
on the pad, since switching can save them. OpenFlydigi never switches
profiles in this editor.

1. Choose **Devices → Configure…** on the Vader. Use **Back up from pad…**
   with a new filename. This captures the active profile, including macros,
   lighting and motor data, plus controller-wide settings. It includes unsaved
   changes and the full controller ID. Keep the file private.
2. Choose **Read active profile**. Check the slot and use **Edit** to choose
   settings, buttons, macros, sticks, triggers, gyro, vibration or lighting.
   C, Z and M1–M6 can trigger actions. They cannot be gamepad outputs.
   Removing a button's final action restores its default or inherited behavior.
3. **Apply** writes and verifies RAM. **Apply and save** also queues a save
   of the whole active profile and global settings. Use **Save** for changes
   already applied. **Apply can persist without Save.** Each write first
   creates a verified [recovery backup](../reference/vader5-cli.md#preview-apply-save-and-recover).
4. Confirm actual playback, then reconnect and reload. A matching read alone
   cannot show that the firmware activated a mapping. To undo, reload and
   select **Restore…** on the same controller, firmware and original slot.
   Review the source and confirm. Restore also replaces global settings.
   Use **Save** to request persistence and verify again after reconnect.

The [Vader GPA6 CLI](../reference/vader5-cli.md) uses the same backup files
and numbers slots 1–4. **Devices → Save diagnostics…** remains available
even for some unsupported data. Its diagnostic snapshot cannot be restored.
[Issue #13](https://github.com/mkaliaha/openflydigi/issues/13) tracks
receiver, wired USB, physical playback and reconnect testing.

**On 7.1.x.x**, select the receiver in **Devices**. A profile read can
change the active slot. Lighting follows the open profile in the desktop
app. Save any changes you want to keep before switching profiles.
Use the desktop app for both backup and restore to include the v3.2 macro
store. Its [packed backup](../protocol/profiles.md#reading-editing-and-backups)
contains the 840-byte profile and, on firmware 7.1.5.4, a 1,660-byte
macro transfer. The app also accepts older 2,460-byte packed backups.
Apex 5 and Vader 5 Pro backups use different profile formats, even when
both files are 840 bytes long. Restore a backup to a matching profile format.

**Applying a raw CLI backup in the desktop app can clear the slot’s macros.**
The CLI saves only the 840-byte profile. CLI restore leaves the existing
macro store in place. The desktop app accepts that same file and prepares
an empty macro store for Apply. [Check receiver support](../../PROGRESS.md#vader-5-boundaries)
before making changes.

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
Only the GPA6 editor offers trigger vibration settings. Neither driver offers a DualSense relay.
[@zetlaska’s receiver measurements](https://github.com/mkaliaha/openflydigi/pull/3)
used controller firmware 7.1.4.4 and receiver firmware 0.4.6.7. A single-profile
restore previously stalled during macro transfer and needs a separate hardware retest.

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

**Save pending edits before running `list`.** It activates each slot in turn.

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

~~~bash
tools/flydigi-settings sleep 30
tools/flydigi-settings sleep never
tools/flydigi-settings show
~~~

Every settings write except `restart` is followed by a full read-back. The
`report-rate` and `xbox-home` commands require `--i-know` because their behavior
is unmeasured or ambiguous on the reference hardware.

## Apex 5 display

The Apex 5 display upload must be wired. A wireless upload can switch the
display chip into bootloader mode without exposing the serial device needed to
finish the transfer.

**Disconnect other screen bootloaders first.** The Apex 5 uploader refuses
to switch modes if a screen bootloader is already visible. For recovery, use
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

Dock lighting effects are generated as frame data and uploaded; they are not a
single firmware mode byte. Uploads therefore take several seconds.
