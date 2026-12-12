# Controller profiles, settings and accessories

[Apex 5 backup and recovery](#back-up-and-edit-an-apex-5-profile) · [Vader 5 Pro limits](#vader-5-pro) · [Apex 6 and Pro](apex6.md) · [CD2](#cd2-charging-dock)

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

## Vader 5 Pro

**Check the controller firmware in Devices or with `tools/flydigi-devices list`.**
OpenFlydigi enables configuration only when the controller reports legacy
7.1.x.x firmware. The receiver’s own version does not determine support.
Unknown firmware and device combinations stop at identification.

**On 7.2.2.8 (GPA6), DeviceType 130**, choose **Devices → Save diagnostics…**
or use the selector printed by `list` with a new filename.

```sh
tools/flydigi-devices vader5-snapshot vader-active.json --device "$selector"
```

The JSON contains the controller ID, global settings, active lighting,
mapping with macros and motor data. Keep it private. This read leaves the
slot unchanged. The file may contain unsaved edits and **cannot be restored**.
Slot switching, configuration writes and the Apex 6 editor remain disabled.
The [firmware replay](../research/vader5.md) used simulated hardware.
[Issue #13](https://github.com/mkaliaha/openflydigi/issues/13) tracks the
remaining work.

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
OpenFlydigi does not offer a trigger-motor editor or DualSense relay for this model.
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

For Vader 5 Pro, [check the backup limits](#vader-5-pro) before using the CLI.
`tools/flydigi-mapping apply SLOT` switches profiles on both models. It skips
stored force-trigger engagement on Vader 5 Pro.

## Factory reset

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
