# Apex 6 and Apex 6 Pro

**Experimental support.** See the [validation matrix](../../PROGRESS.md#apex-6-validation) for results by model and firmware.

The desktop and CLI support both models. Hardware checks cover the Pro over
USB and receiver on firmware 9.0.6.8, with additional receiver tests on 9.0.8.6.
Only pads that report `hapticGrip` qualify for linear grip playback. The app
distinguishes Apex 6, Apex 6 Pro and Pro Phantom Blade Zero. It refuses unknown
HID report layouts. The desktop profile editor requires a known motor-map layout.
[Grip playback](../reference/apex6-cli.md#grip-audio) can start before
the cleanup routine checks the motor map. [Hardware results and limits](../../PROGRESS.md#apex-6-validation)

**Back up the active profile before editing.** On the tested Pro, an applied
mapping survived a slot change and a restart without an explicit save.
[Back up and restore](../reference/apex6-cli.md#back-up-and-restore) ·
[CLI commands](#apex-6-command-line) · [Game haptics](#game-haptics) · [Screen uploads](#apex-6-screen-uploads)

## Desktop profiles and settings

[Compare the Apex and Vader GPA6 editors](controllers.md#apex-6-and-vader-5-pro-in-the-desktop-app)
before moving profiles. Each family uses its own backup format.

Use **Controller** to read the active profile, select one of four slots or
save the current slot. **Device** applies global settings immediately.
**Lighting** offers six effects and up to eight colours. Choose **Apply**
or **Apply and save**. Use **Apply / Save profile** for mappings and feedback.
Review the controller and profile number before confirming. The desktop
verifies a [recovery copy](controllers.md#gpa6-recovery-files) before writing.
Lighting Apply leaves the mapping alone. Saving can also update its format
when the firmware requires a conversion.

In **Buttons**, assign up to five actions to a button in each of four layers
(Base and three Shift layers). Choose from seven press behaviors and set
long-press and double-press timing for the profile. Hold and toggle actions
can target existing Shift layers. Macro actions require a definition in the
same layer. Resetting a button clears any unrecognized actions on it.

### Turbo button shortcuts on Apex 6 Pro

Enable **Device → Local mapping and Turbo**. These shortcuts were
[tested on Pro firmware 9.0.8.6](../research/apex6.md#turbo-button-shortcuts-on-pro-firmware-9086).

- Press **Turbo + B** to toggle rapid fire. Holding B produced 10 presses
  per second. The displayed 50 ms interval applied to each press and each gap.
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

Sticks and Triggers edit either side's exact 0–255 input/output endpoints and
zero, one or two interior points, with a preview of the stored curve. Stick
presets, circular range and axis inversion are supported. Response applies across
all layers; zone actions are edited separately in the base or three Shift layers.
Each trigger supports four travel zones; each stick supports eight direction/radius
zones and three direction modes. Zones can call macros in their own layer.
XMUL 1.8 and 1.9 also allow zones to activate a Shift layer. On
[XMUL 1.10](../reference/apex6-cli.md#xmul-110-mappings), bind Shift to a
button instead. Clearing zones removes only the selected side and layer.
The editor preserves unsupported records where the format allows it.
The response and zone controls are separate from trigger scenes on the same page.

Vibration controls paired grip enable/strength and each trigger's independent
rumble binding and strength, using five native levels. Grip strength selection
also enables the grips. Changing grip settings replaces both grip curves
with a shared preset. Enabling trigger feedback replaces that trigger's scene;
changing strength alone keeps its mode. The Triggers page offers all 12 native
scenes, three travel levels and frequency levels for the four repeating scenes.
Selecting a scene clears its trigger-feedback strength curve. Returning from a
scene to Normal resets that trigger’s response and clears its Base-layer
zones. Shift-layer zones remain intact. The [CLI defaults to both sides](../reference/apex6-cli.md#vibration-and-trigger-scenes).
A zero feedback curve is shown explicitly and
can be restored to level 1 without changing mode. Unknown non-restorable motor
settings remain read-only. These edits share **Apply / Save profile** with
mapping edits, including full prior-state checks, read-back and rollback.

## Macros

In **Macros**, create, copy or delete definitions by ID in each layer.
Choose one of four playback modes, set a repeat gap and add up to 32
press or release steps. Compatible profiles also support macro names. Steps can send gamepad, keyboard, mouse
or consumer buttons, trigger positions and stick movement. Edit delays and
outputs, add/remove or reorder steps, then choose **Update macro** to validate
the complete sequence. **Apply / Save profile** writes the updated profile.
Unfinished drafts survive page navigation and reconnect. They block **Apply**
and **Save profile** in the profile footer until updated or discarded.
**Lighting → Apply and save** can still save the active slot without the draft.

Bind definitions on Buttons, Sticks or Triggers in
the same layer. Deleting a definition removes only its matching bindings in that
layer. Unsupported stored bodies remain readable and unchanged when renamed or
given a new repeat gap. **Record a macro** captures up to 30 seconds from the
selected controller. Choose a free **New macro ID** before recording.
Press **Stop** to finish early. Buttons, D-pad directions
and trigger presses become an editable draft in the current layer. Choose
**Update macro**, then bind the macro and apply or save the profile.

## Profile library and reconnects

Before writing, the app checks the controller UUID, active slot and previously
read profile bytes. Reconnects retain unsent mapping, feedback
and lighting edits. Reload and slot selection ask before discarding pending edits or a macro draft.
The app follows [profile switches on the pad](controllers.md#apex-6-and-vader-5-pro-in-the-desktop-app)
when the editor is clean. For switches in the app, it verifies the outgoing
profile against the last read and creates a **Before switch** recovery
entry in the library. It refuses to switch if either check fails.
Open **Profile library** on Controller to back up the active slot under a local name
or restore a saved profile to the displayed controller and slot. The library is also
available from Devices while disconnected. Choose **Apex 6** to import, export or remove saved profiles.
Before restoring, check the selected profile, any mapping conversion and
the playback warnings in the prompt. If the file or the destination changes
during the review, reload the profile and open the library again. A restore
that changes RAM first creates and verifies a recovery entry. The entry
contains mapping, lighting and motor data. Controller-wide settings stay
with the destination.
On-device renaming, factory reset and Switch copying remain unavailable.
[Two-pad desktop tests](../research/apex6.md#two-pad-desktop-acceptance)
cover selection, reconnects, slot changes and lighting on an Apex 5 and a Pro.

## Apex 6 Pro firmware 9.0.8.6

The pad’s advertised mapping protocol controls which features are available.
XMUL 1.10 adds **Gyro → Tilt to stick**, **Sticks → Stick to mouse** and
per-layer control of native stick and trigger output in action zones.
Saving the whole slot, even from Lighting, can convert an older mapping to
XMUL 1.10.
[See the firmware requirements and migration limits](../reference/apex6-cli.md#xmul-110-mappings).

## Apex 6 command line

Start with a read and a restorable backup. Replace `uid:YOUR_UUID` with the
selector from the first command.

~~~bash
tools/flydigi-devices list
tools/flydigi-apex6 --device uid:YOUR_UUID info
tools/flydigi-apex6 --device uid:YOUR_UUID settings
tools/flydigi-apex6 --device uid:YOUR_UUID backup profile.json
~~~

A backup contains the active profile’s mappings, lighting and motor settings.
Record global settings separately. A diagnostic `snapshot` cannot be restored.
**Slot numbers differ** — `slot 1` selects the first profile, while
`restore --slot 0` checks that it is active before writing.

See the [Apex 6 CLI reference](../reference/apex6-cli.md) for
[recovery copies](../reference/apex6-cli.md#back-up-and-restore),
[button actions](../reference/apex6-cli.md#button-actions-and-shift-layers),
[macros](../reference/apex6-cli.md#macros), [XMUL 1.10 mappings](../reference/apex6-cli.md#xmul-110-mappings),
[trigger scenes](../reference/apex6-cli.md#vibration-and-trigger-scenes) and
[grip playback](../reference/apex6-cli.md#grip-audio).

## Game haptics

Open **xHaptics** to combine a game's PipeWire audio and rumble. For Forza
Horizon 4, 5 and 6 you can also select **Balanced (UDP)** or **Enhanced (UDP)**
to drive haptics from the game's Data Out telemetry. Both models support
trigger waveforms in software. The Pro also supports linear grip waveforms.
For manual playback and per-game Auto, follow the [xHaptics setup and playback
guide](gaming.md#apex-6-xhaptics).

On the Pro, Onimusha audio and Horizon 6 UDP produced feedback in both Manual
and Auto. The base model's trigger playback and ordinary rotary grip rumble
still need hardware tests. For titles with native DualSense feedback, use
[USB DualSense emulation](gaming.md#apex-6-and-apex-6-pro-virtual-dualsense).

### Apex 6 haptics preview

To inspect the generated samples, render a [recording](../development/xhaptics.md#render-a-recording)
or [preview a live stream](../development/xhaptics.md#preview-a-live-game).
See the [hardware results](../../PROGRESS.md#apex-6-game-audio-synthesis) for
trigger response, grip attenuation and recovery after playback.

## Apex 6 screen uploads

Select a wired controller and open **Screen**. Choose a picture or animation, adjust
its crop and timing, then choose **Send to the pad**. To restore a supplied stock
resource, choose **Choose stock file…**, preview it, then choose **Restore stock image**.
Both models use the same [Flydigi stock animation](https://space_station.flydigi.com/assets/default_screen_image_149-CKZaevgU.bin).
The [screen protocol reference](../protocol/waveforms.md#screen-upload-compatibility-with-apex-5)
records its checksum. The CLI examples below assume the files are in the current directory.

~~~bash
tools/flydigi-screen show picture.png --experimental-apex6 --device uid:YOUR_UUID
tools/flydigi-screen animate animation.gif --interval 100 --experimental-apex6 --device uid:YOUR_UUID
tools/flydigi-screen send default_screen_image_149-CKZaevgU.bin --restore-default --experimental-apex6 --device uid:YOUR_UUID
~~~

Connect by USB cable. This replaces the stored screen material; the current
image cannot be read back or automatically restored. Keep a copy of any custom
material you want to preserve. The Apex 6 route accepts 1–150 frames and frame
intervals of 1–2500 ms, rounded to the nearest 10 ms with a 10 ms minimum.
It checks identity and connection before switching the screen chip, binds the
bootloader to the selected USB port, and validates each erase/write reply.
Keep the pad connected throughout writing, reset and synchronization.

**If bootloader detection times out before writing**, unplug the USB cable
and reconnect the pad to the same port. If the bootloader appears, verify its
tty and follow the recovery instructions below. If the controller returns
in normal mode, try another port or hub. A wired Apex 6 Pro switched
automatically on a port where an [Apex 5](screen.md#safety-requirements)
took longer than the detection timeout. Cable recovery remains unverified
on the Apex 6 and Apex 6 Pro.

An interrupted upload can be restarted with the complete source file and
`--experimental-apex6 --port /dev/ttyACM0` (use the actual bootloader port),
instead of `--device`. Recovery accepts only an FFAA:5555 bootloader; that mode
cannot report the controller UUID. `--restore-default` marks the supplied file
as stock; it does not download or locate that file.

Still-image, two-frame animation and stock-restore uploads were verified on
Apex 6 Pro firmware 9.0.6.8, with display output confirmed and the original
configuration preserved. The 137-frame stock upload took about four minutes,
followed by synchronization/restart. Other variants remain experimental.

The app does not edit LCD animation or status-bar flags or Apex 6 nicknames.
Legacy Apex 5 commands refuse Apex 6 controllers. See [Apex 6 findings](../research/apex6.md)
for input layouts, receiver timing, motor restoration limits and test fixtures.
