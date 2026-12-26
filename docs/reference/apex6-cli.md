# Apex 6 and Apex 6 Pro command reference

These examples use checkout paths. With an RPM or DEB, run `flydigi-apex6`
by name. With an AppImage, use `~/Applications/OpenFlydigi.AppImage flydigi-apex6`.
For a source install, run the commands from the checkout root. Replace `uid:YOUR_UUID` with the
selector from `tools/flydigi-devices list`. Use [the desktop app](../guides/apex6.md)
for the same profile controls. For screen images or game haptics, see
[USB screen uploads](../guides/apex6.md#apex-6-screen-uploads) or
[DualSense emulation](../guides/gaming.md#apex-6-and-apex-6-pro-virtual-dualsense).

**Back up before editing.** Use `backup --full` to include global settings.
On Pro firmware 9.0.6.8 an applied mapping survived a slot change and a
controller and receiver restart without `save`. For configuration writes or
live motor output, put `--experimental` or `--yes` before the command.
Configuration commands also accept either flag after the command name.
Spell consent flags in full and specify each guard and recovery path only once.
The controller-wide `factory-reset` requires `--device` and
typed confirmation. Consent flags cannot bypass its warning.

The [Vader 5 Pro GPA6 tool](vader5-cli.md#single-commands) shares these
profile commands. Follow its selector and slot requirements, backup defaults
and firmware limits. Trigger scenes, lighting sync and playback require Apex.

| Task | Commands |
|---|---|
| [Inspect a controller](#inspect-a-controller) | `show`, `info`, `settings`, `profile` |
| [Change a global setting](#edit-the-active-profile) | `set-setting` |
| [Back up and restore](#back-up-and-restore) | `backup`, `restore`, `library` |
| [Erase all four profiles, settings, user calibration and pairing](../guides/controllers.md#gpa6-factory-reset) | `factory-reset` |
| [Capture diagnostics](#capture-diagnostics) | `snapshot` |
| [Preview and apply JSON edits](#preview-and-apply-json-edits) | `apply` |
| [Edit the active profile](#edit-the-active-profile) | `slot`, `map`, `timing`, `light`, `save` |
| [Set button actions](#button-actions-and-shift-layers) | `bind`, `layer-add` |
| [Create macros](#macros) | `macros`, `macro` |
| [Set action zones](#action-zones) | `trigger-zones`, `stick-zones` |
| [Adjust response](#response-curves) | `stick`, `trigger` |
| [Configure motion](#gyro) | `gyro` |
| [Use XMUL 1.10 features](#xmul-110-mappings) | `tilt-stick`, `stick-mouse`, `zone-output` |
| [Configure feedback](#vibration-and-trigger-scenes) | `vibration`, `trigger-scene`, `vibration-test` |
| [Test Horizon UDP playback](../development/xhaptics.md#preview-and-test-horizon-playback) | `forza-play` |
| [Play grip audio](#grip-audio) | `tone`, `play`, `fusion-preview`, `fusion-play` |

## Inspect a controller

To try the commands without a controller, target the simulated pad explicitly.

~~~bash
FLYDIGI_MOCK_BUS=pad:k6 tools/flydigi-apex6 --device mock:pad0 info
FLYDIGI_MOCK_BUS=pad:k6 tools/flydigi-apex6 --device mock:pad0 snapshot apex6-mock.json
FLYDIGI_MOCK_BUS=pad:k6 tools/flydigi-apex6 --device mock:pad0 --experimental tone --duration 2
~~~

For a physical pad, list devices first, then select its UUID.

~~~bash
tools/flydigi-devices list
tools/flydigi-apex6 --device uid:YOUR_UUID info
tools/flydigi-apex6 --device uid:YOUR_UUID show
tools/flydigi-apex6 --device uid:YOUR_UUID snapshot apex6-active.json
tools/flydigi-apex6 --device uid:YOUR_UUID settings
tools/flydigi-apex6 --device uid:YOUR_UUID profile
~~~

`show` reads the active slot and decodes its settings, lighting, mapping
and vibration. Use the displayed slot number for `--from-slot`. For the
shorter inspection commands, such as `bind a`, `light` or `gyro`, omit
write options. Use `show --from-slot 1` for a guarded read.

## Back up and restore

**Use `--from-slot 1..4` to guard an edit, restore, Save or switch.** This
optional check requires the specified profile to be active. Only `slot`
selects another profile. For example, `slot 2 --from-slot 1` switches to
the second only if the first is running. For compatibility, `restore` and
`library restore` also accept the older **zero-based** `--slot 0..3`.
Specify the guard only once. In both commands `--slot 0` means `--from-slot 1`.
The `library restore` JSON result uses zero-based `restored_slot` (0..3).
The slot printed by `show` and the `--from-slot` guard use 1..4.

A profile package contains mappings, macros, layers, zones, gyro settings,
curves, lighting and the complete motor block. Choose the [package](../development/apex6.md#restorable-profile-packages-and-library)
that fits your goal.

| Scope | Backup and restore options | Destination |
|---|---|---|
| Portable profile, Apex default | `--profile-only` | Active slot on a compatible controller. Global settings stay unchanged. |
| Full backup | `--full` | Original controller, firmware, formats, capabilities and slot. Includes global settings shared by all profiles. |

Keep the files private. They include the source UUID. Use `restore --profile-only`
to extract a portable profile from a full backup. An entry in the selected
library also restores as a portable profile when given by its file path.
Only `--full` authorizes changes to controller-wide settings. A full restore refuses
unsupported global or motor changes and any required layout conversion.
The [Vader 5 Pro GPA6 tool](vader5-cli.md) defaults to a full backup and restore.
The tools share edit syntax and library commands, but their packages are
controller-specific. Run only the examples you need and replace `ENTRY_ID`
with an ID from `library list`.

~~~bash
tools/flydigi-apex6 --device uid:YOUR_UUID backup profile.json --name "My profile"
tools/flydigi-apex6 --device uid:YOUR_UUID backup original.json --full
tools/flydigi-apex6 --device uid:YOUR_UUID restore profile.json --from-slot 1 --yes --save
tools/flydigi-apex6 --device uid:YOUR_UUID restore original.json --full --from-slot 1 --yes
tools/flydigi-apex6 --device uid:YOUR_UUID library backup --name "Game preset"
tools/flydigi-apex6 library list
tools/flydigi-apex6 library show ENTRY_ID
tools/flydigi-apex6 library export ENTRY_ID exported.json
tools/flydigi-apex6 library import exported.json --name "Another copy"
tools/flydigi-apex6 --device uid:YOUR_UUID library restore ENTRY_ID --from-slot 1 --yes
tools/flydigi-apex6 library remove ENTRY_ID
~~~

A portable profile can move between any Apex 6 and Apex 6 Pro editions,
including ones without a catalog name. The IMU, lighting and trigger
capabilities must match. When grip technology differs, the destination
keeps its own grip motor records.
Formats must match, with one verified forward migration from `22/19/10`
to `25/110/10`. The tool rejects diagnostic snapshots, legacy binary
backups and vendor browser exports.

The library stores immutable entries in `$XDG_DATA_HOME/openflydigi/apex6/profiles`
(default `~/.local/share/openflydigi/apex6/profiles`). Use
`library --directory DIR ...` to choose another location. The offline
`list`, `show`, `import`, `export` and `remove` commands need no controller.
Library imports, exports and restores use the portable profile even when
the source includes globals. To recover globals from an automatic backup,
use `restore PATH --full` with the original file. Existing export files are
never overwritten. Keep restore inputs in place until the command finishes.
If the file changes, check its new contents before trying again.

**Automatic recovery.** Before applying edits, restoring a profile or
sending Save, the CLI writes and verifies a full backup and prints its path.
Edits and Save use `$XDG_DATA_HOME/openflydigi/apex6/recovery` (default
`~/.local/share/openflydigi/apex6/recovery`). Restores keep their recovery
files in the local library. Use `--recovery NEW_FILE` on the write command
to choose a different path. If the backup fails, the tool stops before
writing to the controller.

A restore verifies the package and destination before writing. It applies
any global edits, stops affected trigger modes, writes lighting and mapping,
then restores the selected trigger modes. It checks the UUID and formats
when opening the controller and verifies the slot and RAM blocks between
steps. Rollback of a multi-step restore requires a complete state matching
this operation. The tool refuses changes to grip mode and reserved motor
bytes and leaves concurrent edits alone. A failed Save leaves persistence
uncertain and the already applied RAM in place. See the
[backup findings](../development/apex6.md#restorable-profile-packages-and-library).

## Capture diagnostics

`snapshot` reads global settings and the active slot's mapping, lighting and
motor RAM into a new JSON file. It works with rotary and linear grips and needs
no output opt-in. It verifies transfer lengths, checksums, UUID and configuration
fingerprints, then publishes the complete file without overwriting an existing
path. Another session holding the controller claim prevents the read.

The snapshot retains every raw byte, with decoded global settings, XMUL v1.8–v1.10
headers, LGHT v2 lighting and known grip modes where available. Unknown formats
are retained with a `decode_error`. This captures **active RAM**, including any
unsaved changes; it does not switch slots, read all flash profiles, or support
restoration. Blocks above 4096 bytes are refused because chunk indices are one
byte. Changes detected during capture abort without creating an output file.

## Preview and apply JSON edits

Use the [GPA6 edit file format](vader5-cli.md#edit-file) to change several
settings or profile fields together. Save this example as `edits.json`.
It changes the global sleep timer and replaces M2’s binding in the base layer.

~~~json
{
  "settings": {"sleep_time": 15},
  "bindings": [{"source": "m2", "activators": [{"type": "simple", "target": "x"}]}]
}
~~~

~~~sh
tools/flydigi-apex6 --device uid:YOUR_UUID show --preview edits.json
tools/flydigi-apex6 --device uid:YOUR_UUID apply edits.json --preview --from-slot 1
tools/flydigi-apex6 --device uid:YOUR_UUID apply edits.json --from-slot 1 --yes --recovery before.json
~~~

The two preview forms show the proposed configuration without writing.
Check the UUID, slot and playback warnings. Apply reads the file and
controller again. It validates the whole edit before the first write and
uses one recovery file. Add `--save` to request persistence after readback.
An unchanged edit without Save skips both the write and the recovery file.

Controller and firmware rules still apply. Apex has no physical C or Z.
Use [XMUL 1.10 features](#xmul-110-mappings) only on protocol 110.
Apex 6 firmware 9.0.8.6 fixes long press at 300 ms. The batch preserves
lighting vibration sync and uses the controller’s grip type for strength
levels. Use `trigger-scene` for adaptive trigger scenes.

## Edit the active profile

Choose the edits you need. Each new M1 binding replaces the previous one.
Create Shift layer 1 before using it as a target or editing its buttons.
`set-setting` changes a global value. A portable restore leaves that change in place.

~~~bash
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental set-setting sleep_time 15
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental map m1 b
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental timing --double-ms 350
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental light --mode solid --color 0030FF --brightness 25
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental save
~~~

Use `--experimental slot 1` through `--experimental slot 4` to select a resident
profile. The optional `--from-slot 1..4` guard checks the outgoing slot even if
the requested profile is already active. Switching can save pending changes.
By default `slot` creates no backup. Add `--directory DIR` to back up the
outgoing profile in that library or `--recovery NEW_FILE` to save a file.
The controller reports the new slot automatically.
If the switch is unconfirmed, read the active profile before deciding
what to do next. The CLI never
repeats a switch or automatically switches back.

The `save` command or an edit’s `--save` flag sends an explicit save request
for the active slot.
`map m1 default` removes the M1 override. Use `--layer` to select an existing
layer (0–3). Remapping replaces all activators for that button and preserves
the other mappings, macros, zones, curves and metadata.

An interrupted configuration command exits with status 130. The controller
may have received the last request. Inspect the active configuration before
trying again. Interrupting live playback still requests a normal stop.

Adding `--save` to a mapping query such as `bind m1` or `gyro` saves the
active profile using the same [conversion rules](#xmul-110-mappings) as
`save`. A missing layer stops the command before any write.

For `light`, choose a mode that uses the options you supply. Solid takes
one colour. Breathing and Gradient take up to eight. Switching to Solid
without `--color` uses the first colour of the current palette. Off has
no brightness or speed, and Solid has no speed. Incompatible options
fail before applying or saving.

The tool checks the model, UUID, format and active slot, stages the data
in chunks and reads it back after commit. If the commit reply is lost,
read the current lighting before deciding whether to write again.
If the controller fails to acknowledge a save, the tool reports an error.
Restore the original values explicitly after a trial.

## Button actions and Shift layers

~~~bash
tools/flydigi-apex6 --device uid:YOUR_UUID bind m1
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental bind m1 --action timing_single a --action timing_long b --action timing_double x
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental layer-add 1
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental bind m1 --action simple layer-hold:1
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental bind a --layer 1 --action simple x
~~~

`bind BUTTON` reads its explicit activators; add repeated `--action TYPE TARGET`
to replace the complete list (up to five). Types are `simple`, `timing_single`,
`timing_long`, `timing_double`, `pulse_press`, `pulse_release` and `toggle`.
Use the three `timing_*` actions for single, long and double presses.
On **Apex 6 firmware 9.0.8.6**, the editor uses a fixed 300 ms long
press for [all Apex 6 editions](../research/apex6.md#what-the-new-haptics-expose).
Use `timing --double-ms` to adjust the double-press window. The CLI
refuses `--long-ms` and preserves the stored long-press value. This
firmware also limits each button in a layer to one working Toggle and
one of each timed type. Repeated Toggle can leave the first output held.
Use multiple `simple` actions for a held chord.

On this firmware use `simple` to hold Turbo or Shift. The editor refuses
Turbo with `pulse_press`, `pulse_release` or `timing_single` because it can
keep firing. Use `--action simple layer-toggle:1` to alternate between Base
and Shift 1 on every press. To alternate on release, use `layer-hold:1`
with `pulse_release` or `timing_single`. With `layer-toggle:1`, single taps
can re-enter Shift on every release and the editor refuses `pulse_release`.
Shift layers have their own overrides and zones. An unassigned button
uses its firmware default.
Use consumer IDs 0–12 or 100–112. Keyboard usage 0
needs a modifier. Bind Shift from Base to another layer. Keep simultaneous
outputs within three keyboard usages and one consumer key, including
pulses and macro chords. See the [playback checks](../research/vader5.md#onboard-inputs-and-outputs).

`--clear` removes the override. A `none` target
instead writes an explicit no-button action. Reads need no experimental opt-in.

Targets accept button names, `layer-hold:N`, `layer-toggle:N`, or a quoted JSON
object using the [GPA6 action fields](../protocol/gpa6.md#richer-button-mappings).
For example, `--action simple '{"type":"btn_keyboard","key_id":4,"modifier":2}'`
encodes a HID keyboard target; firmware/connection-mode support for host keyboard
and mouse output is not established by encoding it. `layer-add 1/2/3` creates an
empty Shift layer without changing existing layers; layer references must already
exist. Macro targets must refer to an existing macro in the selected layer.
The desktop Buttons page uses the same Apex 6 backend for these controls.

## Macros

`macros` lists definitions in the selected `--layer` (default 0). `macro ID`
reads one definition; editing flags create or update it. IDs are 0–255, with
up to ten definitions per layer and 32 steps per definition in OpenFlydigi.
The [XMUL 1.10 format](../protocol/gpa6.md#xmul-110-on-pro-firmware-9086)
permits 16 definitions per layer. Macros and their bindings are separate; `--bind BUTTON` replaces that
button's activators with this macro in the same verified write.

~~~bash
tools/flydigi-apex6 --device uid:YOUR_UUID macros
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental macro 5 --name 'A then B' --step 0 press a --step 80 release a --step 100 press b --step 80 release b --bind m4
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental macro 5 --mode press_loop_wait --interval 250
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental macro 6 --copy-from 5 --name 'Copy'
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental macro 5 --clear
~~~

Each `--step` specifies the delay **before** the step in milliseconds, then
`press`/`release` and a button name or GPA6 target JSON. The shared recorder
format is also accepted through `--steps-file`: a JSON list of
`{"delay":0,"event":1,"key":"a"}` entries, where event 1 means press and 0 means
release. Use `target` instead of `key` for keyboard, mouse, consumer, trigger
or stick targets. `select`/`thl`/`thr` retain their existing recorder meanings;
`lt`/`rt` become trigger targets. Home has no supported GPA6 target ID
and is refused. Total duration must fit 65,535 ms; delays are not quantized.

Playback modes are `press_once`, `press_loop_immediate`, `press_loop_wait` and
`press_hold`. These GPA6 modes are separate from the legacy playback enums.
On Apex 6 firmware 9.0.8.6, a 19 ms pulse can interrupt `press_hold` or
`press_loop_immediate` before a delayed step plays. For stick movement,
send a press with nonzero coordinates. A release always centers the stick.
The repeat interval accepts 0–10,000 ms. Normal sequences pair presses
with releases and return sticks to center. Hold excludes stick movement
and keeps each output active until its release step or the end of activation.
On Apex 6 firmware 9.0.8.6, warnings about missing final releases or repeated Hold presses
in full 32-event recordings allow saving. Changing modes does not rewrite
the steps. With the mode and steps unchanged, `--copy-from` retains the
stored events, including a leading release from a Space Station recording.
Editing the timeline still checks the pairing of presses and releases.
`--empty` creates an empty definition or clears its steps.
`--clear` removes the definition and matching button/trigger/stick-zone
references in that layer, preserving unrelated actions. Names require XMUL
v1.9 or later. All profile and macro labels share a 255-byte metadata value.

The macro editor has independent vendor fixtures, fake-pad failure tests,
eight hardware storage/restoration checks and six guided playback checks on Pro
9.0.6.8. Selected checks verified all four playback modes, Shift-layer trigger
and stick output, and deletion preserving an unrelated button action. Each
check restored the original settings. The desktop Macros page supports manual
authoring and live recording. Physical checks for other typed targets remain open. See the
[macro interface and validation](../protocol/gpa6.md#macro-editor).

## Action zones

On **Apex 6 firmware 9.0.8.6**, use trigger starts of 6–250,
stick starts of 0–250 and `--mode 8way` for diagonal zones. Lower trigger
starts can leave an output held after release. The peak of the trigger
response must reach at least five above the zone start. A zone starting
at 64 needs an output of at least 69. A raised output at rest still
released the button on this Pro firmware. See the
[firmware replay](../research/vader5.md#analog-zone-playback).

~~~bash
tools/flydigi-apex6 --device uid:YOUR_UUID trigger-zones left
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental trigger-zones left --zone 64 159 b --zone 160 255 x
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental stick-zones right --mode 8way --zone up 128 255 a --zone right 128 255 b
~~~

`trigger-zones left/right` and `stick-zones left/right` read action zones in
`--layer 0/1/2/3` (default 0). Repeated `--zone START STOP TARGET` replaces all
zones for a trigger (up to four). A stick uses `--zone DIR START STOP TARGET`
(up to eight total). Travel and radius range from 0 to 255. Direction
names are `up`, `down`, `left`, `right`, `up_left`, `up_right`, `down_left` and
`down_right`. Targets use the button names and JSON syntax from `bind`.
On XMUL 1.8 and 1.9, zones also accept `layer-hold:N` and `layer-toggle:N`.
[XMUL 1.10](#xmul-110-mappings) rejects those two targets in zones. Zone
actions have no separate press, hold or toggle activators.

Stick `--mode 4way/8way/4way_overlap` selects the angular partition, retaining
the existing mode if omitted and using `4way` for a new section. A mode-only edit
requires existing stick zones. `--clear` removes the selected side/layer's zone
section. Zones may overlap and repeat directions; their supplied order is kept.
Edits preserve the response curves, other sections and inactive stick records.
`--save` is optional. All writes require explicit consent. See the
[zone findings](../protocol/gpa6.md#trigger-and-stick-action-zone-editor) for
validation scope and the reusable backend interface.
Guided physical checks verified trigger ranges, stick direction/radius modes
and selected Shift-zone configurations, with original settings restored after
every phase. The findings retain an initial ambiguous Shift event and the
successful focused follow-ups; exact physical cutoffs and every target type
are not covered by this acceptance round.

## Response curves

**Back up custom curves first.** Changing either trigger travel bound with
`--zero` or `--end` resets the output range to 0–255 and removes midpoints.
An unchanged travel window preserves the curve. Stick presets other than
`custom` reset both endpoints and replace the curve before applying any
deadzones. Moving a stick deadzone rescales midpoint inputs within the new
range and keeps their outputs.

~~~bash
tools/flydigi-apex6 --device uid:YOUR_UUID stick left
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental stick left --center 10 --edge 5 --circular on --invert-y off
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental trigger right --zero 30 --end 200
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental trigger right --curve-start 0 0 --curve-end 255 255 --point 50 230
~~~

`stick left/right` and `trigger left/right` read or edit response settings.
Stick deadzones use percentages; `--preset default/instant/delay/custom` reuses
the existing application's curve choices. Stick `--circular`, `--invert-x` and
`--invert-y` take `on/off`. Trigger `--zero/--end` selects a linear travel window
on the 0–255 scale. For either control, `--curve-start X Y`, `--curve-end X Y`
and repeated `--point X Y` edit exact 0–255 input/output coordinates, with up to
two midpoints. `--clear-points` removes the midpoints. Choose either exact
coordinates or the preset/deadzone/travel controls in one command. Flags may be
combined with either. Exact coordinate edits preserve omitted endpoints and
the existing midpoint list unless you supply `--point` or `--clear-points`.
Retained points must stay within the new input range. Unrelated profile
bytes are preserved.
These response edits are verified against independent vendor-encoder fixtures,
fake-pad transactions and hardware write/read-back/restoration. Guided physical
sweeps also verified left-stick inversion, output limits, custom midpoints,
circular output and inner/outer deadzones, plus left-trigger output limits,
custom midpoints and travel windows, with the right side as an unchanged
reference. Exact deadzone percentages were not calibrated against physical
stick position. Original settings were restored and verified after each test.
See the
[response editor reference](../protocol/gpa6.md#stick-and-trigger-response-editor).

## Gyro

Omitting the target, selecting `off` or reselecting the current target
preserves both axes. Switching to another enabled target sets `imu_x` and
`imu_y`, except that the right stick retains horizontal Roll (`imu_z`).
`--key` and `--key2` edit the first two activation buttons. `--enable`
changes the activation mode for all populated slots, including slots 3 and 4.

```bash
tools/flydigi-apex6 --device uid:YOUR_UUID gyro
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID gyro right --key m4 --enable hold
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID gyro --key2 lt --enable toggle
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID gyro --curve-end 200 240 --point 100 120
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID gyro --invert-x on
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID gyro mouse --mouse-window-radius 32
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID gyro off
```

Targets are `off`, `left`, `right` and `mouse`. `--enable hold` activates while
an assigned button is held; `toggle`/`click` toggles with a press. `--key2 none`
clears the secondary button. LT/RT can activate gyro. Settings are profile-wide.
Curves and mouse radius range from 0 to 255. `--clear-points` removes active
midpoints. A target change selects the web's default curve for that target;
explicit curve options in the same command override it. Selecting off or the
same target retains the curve. The web's separate remembered-curve cache is not
implemented. Read-only queries need no opt-in. Edits require explicit consent.
Original settings must be explicitly restored for a temporary test because
writes may persist without `--save`. The desktop Gyro page edits activation
keys, targets, inversion, mouse radius and response curves. See the
[gyro findings](../protocol/gpa6.md#gyro-configuration).

## XMUL 1.10 mappings

The controller advertises the mapping protocol. Versions 18, 19 and 110
correspond to XMUL 1.8, 1.9 and 1.10. Reading or exporting an older profile
preserves its bytes. Editing a mapping on protocol 110 converts it to XMUL
1.10. A whole-slot save, including one from Lighting, normally does the same.

On **Apex 6 and Pro 9.0.8.6**, a save that leaves the mapping unchanged keeps
the existing XMUL 1.9 bytes. Restoring a backup to its original controller
and slot with matching firmware and formats also retains that layout.
Clearing an extra button with Turbo can leave a self-binding that loads in
1.9 but fails in 1.10. Clear or remap that button before editing the mapping.

Conversion fails if a trigger has both action
zones in any layer and a non-identity response curve. The same thresholds
could otherwise produce different actions after conversion. For compatible
older profiles the curve and zone editors convert the layout before adding
new settings. Existing conflicts still require a repair.

During conversion OpenFlydigi validates every active zone against the new
format. A zone must start below its stop value.
Move Shift hold and toggle actions to buttons before migration.

On Apex 6 and Apex 6 Pro, XMUL 1.10 writes check every binding, macro
and zone. Use standard gamepad outputs A through D-pad Right (IDs 0–13).
The extra buttons remain available as inputs. Use `--clear` to remove an
empty override. Apex accepts `none` for a disabled gamepad output. Turbo
requires an actual output and an interval of 1–6553 units of 10 ms.
Keyboard usage 255 requires a nonzero modifier mask.
See the [loader comparison](../research/vader5.md#onboard-inputs-and-outputs)
and [format restrictions](../protocol/gpa6.md#xmul-110-on-pro-firmware-9086).

| Desktop control | Scope |
|---|---|
| Gyro → Tilt to stick | Map two accelerometer axes to a stick. Choose inversion, a response curve and up to two hold or toggle buttons. Turn off an active gyro target before enabling tilt. |
| Sticks → Stick to mouse | Choose the source stick and response curve. Optionally suppress its normal stick output. |
| Sticks or Triggers → Zone actions → Native output for this control | Choose firmware default, keep or suppress independently for each side in each layer. |

On Apex 6 firmware 9.0.8.6 suppression takes effect once the control has a
zone in that layer. It then covers the whole travel, including gaps.

The same settings are available from the CLI. Omit the edit arguments to read
the current setting. Use `off` to remove a tilt or mouse mapping.

```bash
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental tilt-stick on --axis-x acc_x --axis-y acc_z --activation hold lt
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental stick-mouse on --source right_stick --suspend-native-output on
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental zone-output trigger left suppress --layer 0
```

For mouse drift, open **Sticks → Stick to mouse**. In the response curve’s
**Start** row, set input to **2** and output to **0**, or use
`tools/flydigi-apex6 --device uid:YOUR_UUID --experimental stick-mouse --curve-start 2 0`.
This sets the deadzone to about 0.8% of stick travel. On the tested Pro,
that was enough to stop idle mouse movement during a six-second capture. The CLI applies the edit
to the active slot. The desktop stages it until you choose **Save profile**.

Receiver tests on a Pro running 9.0.8.6 verified LB-activated tilt to the left
stick, right-stick mouse movement and an LT zone mapped to B. The mouse and
zone bindings continued to work with native output suppressed. All trials
restored the original profile bytes. [Hardware results](../protocol/gpa6.md#xmul-110-on-pro-firmware-9086)

## Vibration and trigger scenes

**Specify `left` or `right` to change just one trigger.** `trigger-scene`
defaults to `both`. If either selected trigger is in scene mode, `--scene normal`
turns off feedback on every selected side, resets each response to full-range
linear and clears its Base-layer action zones. This can erase the other
trigger’s custom curve and zones even when it was using vibration.
Shift-layer zones remain intact.

```bash
tools/flydigi-apex6 --device uid:YOUR_UUID vibration
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID vibration grips --enabled on --level 2
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID vibration left --enabled on --level 3
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID vibration right --enabled off
tools/flydigi-apex6 --device uid:YOUR_UUID trigger-scene
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID trigger-scene both --scene rifle --travel 2 --frequency 3
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID trigger-scene left --travel 1
tools/flydigi-apex6 --experimental --device uid:YOUR_UUID vibration-test --duration 60
```

Changing grip enable or strength replaces both grip curves with a shared
preset. Setting a grip level enables both grips unless you also specify
`--enabled off`. Each trigger has its own enable and strength controls for
trigger-bound grip feedback. Strength uses levels 1–5, with grip presets
that depend on the controller’s capabilities. A trigger strength edit alone preserves its current mode. Enabling
trigger vibration replaces a haptic scene; selecting a scene disables the
selected trigger's conflicting vibration curve. Setting both `--enabled on`
and `--level` restores vibration strength after leaving a scene.

The twelve scenes are `machine-gun`, `rifle`, `submachine-gun`,
`light-machine-gun`, `pistol`, `shotgun`, `sniper-rifle`, `sword`, `blade`,
`dagger`, `axe` and `club`. Travel uses levels 1–3. Only the first four looping
scenes expose frequency levels 1–3. Omitting `--scene` adjusts the selected
existing scene(s).

The `vibration-test` command uses ordinary Linux game rumble on the selected controller's input
node. With feedback enabled, hold either trigger beyond 20% to request rumble. To feel trigger feedback,
pull the trigger being tested. On the tested Pro, feedback followed that trigger's
own movement even with a constant rumble request. Release both to stop the output,
and press Ctrl-C to end the test early. The test uses the settings it read
at startup. It checks the slot and UUID before each hold and watches the
open device for disconnects during a hold. Restart it after changing profiles.
It erases its effect on exit and
does not change configuration or enter waveform streaming mode. Read-only
settings need no opt-in. Writes and tests require explicit consent.

The backend and CLI have independent encoder comparisons, fake-pad failure coverage
and Pro 9.0.6.8 hardware write/read-back/restoration checks. Guided physical checks
also covered grip output, trigger binding, selected scene travel/frequency and
mode transitions, with original settings restored. The desktop Vibration page
edits grip and trigger feedback, and the Triggers page edits scenes. See the
[GPA6 feedback findings](../development/apex6.md#gpa6-vibration-and-trigger-scenes).

## Grip audio

The `tone` and `play` commands require linear grips. Stop any active relay first.
Playback checks the grip capability at startup. It reads the current motor
map only during cleanup, after disabling streaming. An unsupported layout
or mode can prevent replay even if the grips played successfully.

~~~bash
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental tone --duration 2
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental play recording.wav
~~~

`play` accepts 48 kHz signed 16-bit PCM WAV: two channels for left/right grips,
or four channels from a DualSense capture (only channels 2/3 are used). Output
preserves stereo, filters before resampling to 1 kHz, and sends eight samples
per packet. The queue holds at most 40 ms; scheduler stalls discard stale
samples and underruns emit neutral samples. The filter adds 8 ms of delay.

For live game rumble and audio, choose **xHaptics → Downloads → Download shared
presets**. The RPM, DEB and AppImage include the renderer. For a source checkout,
[build it first](../guides/setup.md#build-the-renderer-from-a-checkout).
Find the game's PipeWire serial with `xhaptics-render -list` (native package),
`~/Applications/OpenFlydigi.AppImage xhaptics-render -list` (AppImage), or
`bin/xhaptics-render -list` (checkout). Set `serial` to that number, then run

~~~bash
tools/flydigi-apex6 --device uid:YOUR_UUID --experimental fusion-play \
  --profile default --stream "$serial" --duration 30s
~~~

The [game profile](../development/xhaptics.md#load-a-game-profile) can also
be a local JSON path or a [catalog game ID or name](../development/xhaptics.md#check-for-game-specific-tuning).
Use [`tools/xhaptics-profiles`](../development/xhaptics.md#save-and-restore-settings)
to register custom games and save global or per-game settings.
Add [`--watch`](../development/xhaptics.md#reload-settings-during-playback)
to reload edits during playback. Use `--no-voice` to skip speech filtering.
Add `--diagnostics Manual` to save [session statistics and rotating logs](../development/xhaptics.md#diagnostics).
See [Fusion playback](../development/xhaptics.md#play-live-fusion) for manual renderer options.

The helper waits up to 15 seconds for the first complete Fusion record and
2 seconds for subsequent records. A stalled producer releases the output
and fails the session. Horizon uses its own one-second stall limit and
acknowledges each complete record after handling it. Diagnostics are
optional. An Auto capture failure can count as a normal game exit only
after successful capture and confirmation that both stream and game exited.
See [renderer compatibility](../development/xhaptics.md#renderer-listing-and-control-records).


`fusion-play` defaults to [live triggers](../development/xhaptics.md#play-live-triggers)
and any available linear grips. All playback modes read the selected pad’s
gamepad input node. Controller activity wakes audio-driven grips and starts
the profile’s idle timer on release. The timer only affects grips.
Use `--no-grips` or `--no-triggers` before the renderer path to disable one
pair. On Pro firmware 9.0.8.6, `--no-triggers` also silenced
[firmware-bound RT rumble](../research/xhaptics.md#rt-binding-during-grip-only-fusion)
until normal exit. Use `--triggers PRESET` to override the game profile’s trigger preset.
On the base Apex 6 the player skips rotary grip commands. Trigger playback
and rotary rumble still need physical testing on that model. `fusion-preview` leaves
streaming off and writes samples to stdout. Both require `--experimental` or `--yes`
for temporary rumble reporting and neither supports automatic reconnection.

For grip-only playback, the tool holds an exclusive session claim and follows xHaptics Engine 5.0.1.4's
grip-only motor lifecycle. Setup disables trigger output and enables grip
streaming. On exit, including Ctrl-C and SIGTERM, it disables triggers and grips,
then reads the current motor RAM and replays both trigger entries followed by
both grip entries. All mode writes use no ACK waits; transport write failures
and restoration-read failures are reported. A disconnected device cannot receive
cleanup. `--reconnect` resumes only the same full UUID within the remaining
playback time and drops audio missed during the absence. During playback,
the session checks the open hidraw descriptor for disconnects and handles
failed writes. It verifies the UUID on open, reconnect and before cleanup.
Cleanup reads the current profile's motor map. Switching profiles on the pad
can interrupt feedback without disconnecting USB. Restart playback after a
manual switch. The [receiver pairs one-to-one](../development/controller-families.md#receiver-pairing-and-connection-lifetime).
Do not infer physical motor behavior or USB/receiver timing from the emulator.

On the tested Pro firmware, left-only, right-only and stereo waveforms were felt
and neutral/disable stopped them. Restoring mode 1 still returned firmware error
1. Ordinary game rumble worked and stopped both before and after waveform
playback over direct USB; this does not establish exact motor-mode restoration.
The same replay rejection was reported on the Phantom Blade Zero variant with
firmware 9.0.4.1. Successful cleanup means the stop and replay writes completed,
not that firmware accepted the replay. No profile selection or configuration
write is used as a substitute. See the
[native-engine comparison](../research/apex6.md#native-engine-restoration-investigation).
