# Vader 5 Pro GPA6 command reference

**Experimental.** The configuration commands have [firmware emulation](../research/vader5.md)
coverage. Physical configuration and persistence on Linux still need testing.
Use `flydigi-vader5` for Vader 5 Pro editions with firmware 7.2.2.8,
feature flags `0x27` and formats 22/110/10. For 7.1.x.x use the
[legacy Vader tools](../guides/controllers.md#vader-5-pro). See the
[wireless input warning](../research/vader5.md#wireless-input) for RF 1.0.4.8.

## Read and back up

From a checkout, use the commands below. With a native package, omit
`tools/`. Copy the full selector from the device list, including trailing zeros.

~~~sh
tools/flydigi-devices list
selector=uid:YOUR_UUID
tools/flydigi-vader5 --device "$selector" show
tools/flydigi-vader5 --device "$selector" backup vader-before.json
~~~

`show` prints decoded JSON and the **active slot, numbered 1–4**. A backup
includes the raw mapping and its macros, lighting, motors and **global
settings shared by all slots**. It captures RAM, including pending edits.
Only the explicit `slot` command switches profiles. A switch can save pending changes.

Use `--from-slot 1..4` to verify the active slot. Each profile or setting change
requires this guard, `--device` and `--yes` (or `--experimental`). Put
`--device` before the command and the guard and consent after it. Spell
consent flags in full. For compatibility, `apply`, `save` and `restore`
accept `--slot` as a one-based alias. Specify the guard and optional
recovery path only once each. The older [Apex restore
option](apex6-cli.md#back-up-and-restore) uses zero-based `--slot`.

[Factory Reset](../guides/controllers.md#gpa6-factory-reset) erases all
four profiles, settings, user calibration and pairing. It has no slot
argument. Run `tools/flydigi-vader5 --device "$selector" factory-reset`
and check the warning before typing `RESET`. The automatic backup covers
only the running profile and global settings.

Keep backups private. They contain the full controller ID. Full restore requires
the same controller, firmware, formats and active slot. The tool checks the
backup digest and validates all four blocks. It refuses to overwrite a file
or change unsupported global or motor bytes. For an undecodable configuration
try `tools/flydigi-vader5 --device "$selector" snapshot diagnostic.json`.
The existing `flydigi-devices vader5-snapshot` command also works.
These diagnostic files cannot be restored.

If `show` reports a self-binding on XMUL 1.10, follow the
[local mapping recovery steps](../guides/controllers.md#local-mapping-on-vader-5-pro-7228)
and repeat `show` before restoring. On a readable older layout, remove all
incompatible overrides in the same edit. For example, to reset M1 and M2
in the base layer, use the following JSON.

~~~json
{"bindings":[{"source":"m1","activators":null},{"source":"m2","activators":null}]}
~~~

## Single commands

The [GPA6 command reference](apex6-cli.md) covers the shared options for
`info`, `settings`, `profile`, `set-setting`, `map`, `bind`, `layer-add`,
`timing`, `macros`, `macro`, `light`, `vibration` and `vibration-test`.
Vader also uses the same [zone](apex6-cli.md#action-zones),
[stick and trigger](apex6-cli.md#response-curves), [gyro](apex6-cli.md#gyro)
and [XMUL 1.10](apex6-cli.md#xmul-110-mappings) commands.

Use the Vader tool and selector. Add `--from-slot` and `--yes` after the
command for edits, Save and the vibration test. Check the active slot first.
Each edit takes effect immediately and can persist even without `--save`.
For a preview or several changes under one backup, use an [edit file](#edit-file).

~~~sh
tools/flydigi-vader5 --device "$selector" profile
tools/flydigi-vader5 --device "$selector" bind m1
tools/flydigi-vader5 --device "$selector" map m1 b --from-slot 1 --yes
tools/flydigi-vader5 --device "$selector" vibration grips --level 2 --from-slot 1 --yes
tools/flydigi-vader5 --device "$selector" vibration-test --duration 10 --from-slot 1 --yes
~~~

For the test, hold either trigger past 20% and release both to stop rumble.
The test uses the selected gamepad’s Linux input device and leaves the
profile unchanged. Firmware 7.2.2.8 fixes long press at 300 ms and has
[its own output limits](#buttons-and-macros). It supports rotary vibration.
Trigger scenes, audio playback and the `light --vibration` switch are Apex-only.

## Switch slots and copy a profile

To copy the first profile into slot 3, read the current slot with `show`
and check that it is 1. Run each command separately and check the result.

~~~sh
tools/flydigi-vader5 --device "$selector" backup profile.json --profile-only
tools/flydigi-vader5 --device "$selector" slot 3 --from-slot 1 --yes
tools/flydigi-vader5 --device "$selector" restore profile.json --profile-only --from-slot 3 --yes
~~~

`slot` checks the outgoing slot number and sends one selection request.
The controller reports the new active slot automatically. Selecting the
current slot does nothing. If the switch is unconfirmed, use `show` to
see which slot is active before continuing.

By default `slot` creates no backup. Add `--recovery NEW_FILE` to save
the outgoing profile first. The controller can persist an on-pad remap
made during the switch after the backup was taken.

`--profile-only` uses the desktop Vader library format. It includes mapping,
macros, lighting and vibration. It retains the full source ID. A compatible
destination may have a different ID or slot, but the firmware, formats,
features and simulated or physical status must match. A profile-only
restore can also extract the profile from a verified full backup. Both
paths keep the destination’s global settings and unknown motor bytes.
Use `--full` or omit the scope option to restore a full backup to its
original controller and slot, including global settings. This is the Vader
default. The Apex tool defaults to a portable profile.

Keep the selected JSON file in place until the restore finishes. OpenFlydigi
checks the file again before writing, including its scope and the proposed
bytes for this particular destination. A changed file or controller state
requires a fresh review.

## Profile library

Use `library backup` to capture a named portable profile and `library restore`
to apply it to the active slot. Portable profiles can move between editions
with matching firmware, formats and features. Even a full backup contributes only profile
bytes when imported into the library. Global settings stay with the
destination. Run individual examples as needed, replacing `ENTRY_ID` with
an ID from `library list`.
The `library restore` JSON result uses zero-based `restored_slot` (0..3).
The slot printed by `show` and the `--from-slot` guard use 1..4.

~~~sh
tools/flydigi-vader5 --device "$selector" library backup --name "Game preset"
tools/flydigi-vader5 library list
tools/flydigi-vader5 library show ENTRY_ID
tools/flydigi-vader5 library export ENTRY_ID portable.json
tools/flydigi-vader5 library import portable.json --name "Another copy"
tools/flydigi-vader5 --device "$selector" library restore ENTRY_ID --from-slot 1 --yes
tools/flydigi-vader5 library remove ENTRY_ID
~~~

`list`, `show`, `import`, `export` and `remove` work offline. The library lives
in `$XDG_DATA_HOME/openflydigi/vader5/profiles` (default
`~/.local/share/openflydigi/vader5/profiles`). Use `library --directory DIR`
before the action to choose a different location. Apex and Vader libraries
accept their own controller family’s packages.

## Preview, apply, save and recover

Save this example as `edits.json`. It replaces macro 1 in the base layer,
binds C to that macro and maps M6 to Y. Check the existing assignments first.

~~~json
{
  "macros": [{
    "macro_id": 1, "name": "Tap X", "macro_type": "press_once",
    "steps": [
      {"delay": 0, "event": 1, "key": "x"},
      {"delay": 17, "event": 0, "key": "x"}
    ]
  }],
  "bindings": [
    {"source": "c", "activators": [{"type": "simple", "target": {"type": "macro", "macro_id": 1}}]},
    {"source": "m6", "activators": [{"type": "simple", "target": "y"}]}
  ]
}
~~~

`show --preview EDITS` and `apply EDITS --preview` read the controller and
compute the result locally. Either preview can include `--from-slot`.
`apply` reads the configuration again and applies the file to that fresh
state. Use the slot number from `show` in place of 1 in these examples.

~~~sh
tools/flydigi-vader5 --device "$selector" show --preview edits.json
tools/flydigi-vader5 --device "$selector" apply edits.json --preview --from-slot 1
tools/flydigi-vader5 --device "$selector" apply edits.json --from-slot 1 --yes
tools/flydigi-vader5 --device "$selector" show
~~~

**Apply can persist even without Save.** The writer verifies RAM after each
change. Matching bytes alone cannot confirm that the onboard mapping loaded.
Check actual controls before relying on an edit. To request persistence, run
the following command or add `--save` to `apply` or `restore`.

~~~sh
tools/flydigi-vader5 --device "$selector" save --from-slot 1 --yes
~~~

A Save acknowledgment means the request was queued. Reconnect and use
`show` again to check the stored result. To undo the edit, restore the original
backup. This also restores its global settings.

~~~sh
tools/flydigi-vader5 --device "$selector" restore vader-before.json --full --from-slot 1 --yes --save
~~~

Edits, restores and Save first create and verify a recovery backup. Its path
is printed before writing. The default directory is
`$XDG_DATA_HOME/openflydigi/vader5/recovery` or
`~/.local/share/openflydigi/vader5/recovery`. Use `--recovery NEW_FILE` to
choose another path. A redundant apply or restore without `--save` skips
both the write and the recovery file. If a single edit times out, read the
current value before editing again. Automatic rollback of a multi-step
change requires an exact match to the expected state on the same controller
and slot.
If Save fails, persistence is uncertain. Check the controller again before
using a recovery file.

## Edit file

Supply one nonempty JSON object, up to 64 KiB. The [Apex 6
tool](apex6-cli.md#preview-and-apply-json-edits) uses the same keys and
preview commands. The button, timing and motor restrictions below apply
to Vader 5 Pro firmware 7.2.2.8.

Choose only the sections you need. Duplicate keys and repeated edits to
one destination are rejected. A mapping edit upgrades older layouts to
XMUL 1.10. Restoring a backup keeps
its original layout. The vendor migration rule requires an identity curve
on each trigger that has zones. To retain those zones, reset the curve
in the same edit. For example, to reset the left trigger, use

~~~json
{"curves":[{"control":"trigger","side":"left","start":[0,0],"end":[255,255],"points":[]}]}
~~~

To keep custom curves instead, clear the affected zones on each side and
layer. Always clear zero-width zones and zones with Shift targets before
conversion.
For example, this removes both base-layer trigger lists before conversion.

~~~json
{"zones": [
  {"control": "trigger", "side": "left", "zones": []},
  {"control": "trigger", "side": "right", "zones": []}
]}
~~~

### Settings, lighting and vibration

~~~json
{
  "settings": {"sleep_time": 15, "usb_report_rate_hz": 1000, "local_mapping": true},
  "lighting": {"mode": 1, "config": {"brightness": 50, "color": {"r": 30, "g": 60, "b": 255}}},
  "vibration": {"grips": {"level": 3}, "left": {"enabled": false}, "right": {"level": 4}}
}
~~~

| Section | Accepted fields |
|---|---|
| `settings` | `sleep_time` 0–255, `usb_report_rate_hz` 125/250/500/1000, `stick_resolution` 8–12. Switches take JSON booleans. They are `quick_switch`, `stick_center_auto_adjust`, `local_mapping`, `allow_third_party` and `xinput_home`. |
| `lighting` | Replace the whole base effect. Mode 0 turns it off and takes no config. Mode 1 takes `brightness` and `color`. Modes 2 and 3 take `brightness`, `speed` and `colors` (1–8 RGB objects). Modes 4 and 5 take `brightness` and `speed`. Brightness and speed range from 0 to 100 and RGB components from 0 to 255. The vibration-sync flag is preserved. |
| `vibration` | `grips` controls both rotary grips. `left` and `right` control individual triggers. Each accepts `enabled` (boolean), `level` (1–5) or both. Setting a grip level enables the grips unless explicitly disabled. Trigger strength alone preserves the binding. |

### Buttons and macros

- `bindings` replaces each listed source's activators. Choose `a`, `b`, `x`,
  `y`, `lb`, `rb`, `back`, `start`, `ls`, `rs`, `up`, `down`, `left`, `right`,
  `c`, `z` or `m1`–`m6`. **C, Z and M1–M6 are inputs only.** Gamepad outputs
  stop at `right`, including turbo actions, zones and macro steps. Set
  `"activators": null` to remove the override and restore the firmware default.
  Shift layers have their own remaps and zones. An empty Shift layer does
  not inherit them from Base. Empty lists and Disable (`none`) are refused.
- Each binding takes 1–5 activators with a `type` and a `target`. Types are
  `simple`, `timing_single`, `timing_long`, `timing_double`, `pulse_press`,
  `pulse_release` and `toggle`. Use a button name or a
  [GPA6 target object](../protocol/gpa6.md#richer-button-mappings).
  Turbo intervals are 1–6553 units of 10 ms. Keyboard usage 255 requires
  a nonzero modifier mask. Host keyboard and mouse output
  depend on the connection mode and remain unverified.
- Optional `layer` in a binding, macro or zone defaults to 0. Set
  `"add_layer": 3` to create Shift 3 and any missing intermediate layers
  before editing. Bind `layer_hold` and `layer_toggle` on Base to an
  existing Shift layer. Nested Shift actions have no effect.
- Use at most one `toggle` and one of each `timing_*` type per button
  and layer. A repeated Toggle can leave the first output held. Repeated
  timed actions play only the first target. The editor still accepts
  multiple `simple` and pulse actions. Existing profiles remain readable
  and restorable with playback warnings. Remove extra duplicates before
  changing the target or reordering the remaining actions.
- Use `simple` for Turbo or Hold Shift while a button is down. Turbo with
  `pulse_press`, `pulse_release` or `timing_single` can continue after release.
  The editor refuses those Turbo combinations. To alternate layers on
  every press use `simple` with `layer_toggle`. To alternate on release use
  `pulse_release` or `timing_single` with `layer_hold`. With `layer_toggle`,
  single taps can re-enter Shift on every release and the editor refuses
  `pulse_release`.
  Repeating `timing_long` or `timing_double` with `layer_toggle` can
  re-enter Shift. A single short tap returns to Base.
  Use consumer IDs 0–12 or 100–112
  and set a modifier when using keyboard usage 0.
- `timing` accepts `double_ms` in 1–65535. Firmware 7.2.2.8 uses **300 ms**
  for long press. `show` distinguishes the stored `long_press_ms` from
  `effective_long_press_ms`. Omit `long_ms` from edit files.
- `macros` updates definitions before bindings. Supply `macro_id` (0–255)
  plus any of `steps`, `name`, `macro_type` and `interval` (0–10000 ms).
  Use `press_once`, `press_loop_immediate`, `press_loop_wait` or `press_hold`.
  Each layer allows ten editor-created macros. Each macro takes up to 32
  steps, totaling at most 65535 ms. Use an empty name to clear its label.
  `{"macro_id":1,"delete":true}` deletes a macro and its same-layer bindings.
  A `pulse_press`, `pulse_release` or `timing_single` binding lasts 19 ms.
  It can interrupt `press_hold` and `press_loop_immediate` before the
  first step plays. Use `simple` to follow a physical hold.
- Each step has `delay` in milliseconds before the step, `event` (1 press,
  0 release) and either `key` or a [macro target](../protocol/gpa6.md#macro-editor).
  Pair presses with releases. Leave time between pressing and releasing the
  same key or the tap can disappear. Leave a gap before pressing it again
  or adjacent taps can merge. Hold excludes stick movement and keeps each
  output active until its release step or the end of activation. Warnings
  about missing final releases or repeated Hold presses in full 32-event
  recordings allow saving. Use Press for nonzero stick coordinates and return
  to center with zero coordinates. Release always centers the stick. Choose a nonzero
  trigger position on Press to pull it. Release ignores the position.
  Allow for two Turbo buttons, four macros, three keyboard usages and one
  consumer key at once, counting direct actions and overlapping macro
  steps together. No standalone recording gesture has been
  confirmed on 7.2.2.8.

### Analog and motion controls

~~~json
{
  "curves": [{"control": "stick", "side": "right", "start": [8, 0]}],
  "zones": [{"control": "trigger", "side": "left", "zones": [{"start": 80, "stop": 255, "target": "a"}]}],
  "gyro": {"target": "right stick", "keys": "z", "enable_type": "hold", "invert_y": true}
}
~~~

- `curves` patches `stick` or `trigger` on side `left` or `right`. Use
  `start`, `end` and/or `points` (up to two midpoints). Each point is an
  `[input, output]` pair in 0–255, ordered by input. An empty list clears
  midpoints. For an increasing response, a zone starting at 64 needs a
  resting output of 58 or less and a peak of at least 69. A decreasing
  response can enter from above. For a 64–180 zone, start at 186 or
  higher and pass through 175. Resting at 255 permits a zone ending at
  250. Curve edits check both travel directions across all layers. A
  steep segment can skip a zone. Widen it or reduce the jump in the response.
- `zones` replaces the listed control's zones. Each needs `start`, `stop`
  and `target`. Use starts of 6–250 on triggers and 0–250 on sticks.
  A trigger zone that releases above its stop can also start at 0–5
  to stay active at full squeeze on an inverted response.
  Stop must be greater than start and at most 255. Triggers allow four
  zones. Sticks allow eight and require `dir`, such as `up`, `left`
  or `up_right`. Set `angle_mode` on a stick entry to `4way`, `8way` or
  `4way_overlap`. Diagonals require `8way`.
  Use `"zones": []` to clear. Shift actions are refused in
  zones. Optional `suspend_native_output` accepts true, false or null
  (firmware default). Suppression takes effect when the control has at least
  one zone in that layer and covers the entire travel, including gaps.
- `gyro` accepts `target` (`off`, `left stick`, `right stick` or `mouse`),
  `enable_type` (`hold` or `click`), `keys` (a button or a pair), `invert_x`,
  `invert_y`, `mouse_window_radius` (0–255) and a `curve` object. Off and
  the current target preserve the curve and axes. Switching to another
  enabled target sets the default curve and axes before any requested
  edits. The right stick retains horizontal Roll (`imu_z`).
- `tilt_stick` and `stick_mouse` accept an object to enable or edit, or null
  to remove. Both take a `curve`. Tilt requires gyro off and accepts
  `axis_x` and `axis_y` (`acc_x`, `acc_y`, `acc_z`), `invert_x`, `invert_y`,
  `output` (`left_joystick` or `right_joystick`) and `activation_slots`
  (up to two entries such as `{"activation":"hold","button":"lt"}` or
  `{"activation":"toggle","button":"m1"}`). New tilt mappings use firmware
  default activation. Use `null` to restore that default, or `[]` to leave
  tilt configured with no way to activate it. Stick mouse accepts `source`
  (`left_stick` or `right_stick`) and a boolean `suspend_native_output`.
