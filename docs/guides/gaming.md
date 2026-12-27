# Game detection and DualSense emulation

Choose the path your game supports. For native DualSense effects, start
[emulation](#masking-the-physical-pad-for-games) before launching the game.
See the [Apex 5](#apex-5-virtual-dualsense) or [Apex 6 and Pro](#apex-6-and-apex-6-pro-virtual-dualsense)
commands. Vader 5 Pro cannot emulate a DualSense.

On Apex 6 and Apex 6 Pro, [xHaptics](#apex-6-xhaptics) uses game audio
and rumble, or UDP telemetry from Forza Horizon 4, 5 and 6.

For Apex 5 vibration presets, telemetry or mods, use [per-game routes](#apex-5-per-game-routes).
Only the automatic detector needs the service below. Ordinary controller
configuration and the DualSense relay work independently of it.

## Optional game detection

Check the [host helper requirements](setup.md#feature-specific-requirements).
For Apex 5, [fetch the game data](#fetch-game-data). For Apex 6, [choose a game](#apex-6-xhaptics).
Open **Setup → Host helper**. RPM and DEB installations supply the helper.
With the AppImage, choose **Install** to install its bundled helper.
With a source checkout, [build the renderer](setup.md#build-the-renderer-from-a-checkout)
for Apex 6 Auto before choosing **Install**.

Turn on **Game detection** to start watching for games now. Turn it off to
stop. **Detect games at app launch** starts detection when you launch
OpenFlydigi, including after **Stop everything and quit**. To launch the app
when you sign in, turn on **Desktop → Start OpenFlydigi in the tray at login**.
Enable both options for automatic detection at login.

From the source CLI, `tools/apex5-setup install-unit` installs the helper.
Use `tools/apex5-setup start` or `tools/apex5-setup stop` for the current
session and `tools/apex5-setup enable` or `tools/apex5-setup disable` for
desktop autostart.

## Fetch game data

On Apex 5, use **Games → Update list** to fetch the current game list. On
Apex 6, open **xHaptics → Downloads** for **Update game list** and
**Download shared presets (61 MB)**.

The desktop and CLI use `curl` and warn before downloading from Flydigi.
Install curl on the host if it is missing, including when using the AppImage.
Flydigi supplies both the xHaptics game packages and their checksums.
A match confirms that the downloaded bytes agree with the catalog.
OpenFlydigi cannot establish that the contents are safe.

The GUI, CLI and detector share two
[separate game lists](../development/game-detection.md#catalog-downloads) and their configs under
`$XDG_DATA_HOME/openflydigi/` (normally `~/.local/share/openflydigi/`).
Each update refreshes only the selected list. Both work offline after download.
If you used Beta 4, choose **Update game list** in **xHaptics** once to
include games missing from the old download. Your shared presets still work.

A checkout falls back to its local Apex 5 game list and configs when the shared
path is missing. `install-unit` copies only missing files into the shared
directory. Source installs keep mod archives under `mods/` in the checkout.
Native packages use the shared data directory. The downloads belong to Flydigi.
Fetch the Apex 5 data for the Games page, game detection, `flydigi-auto`,
`flydigi-run`, the Forza route or [downloaded-data integration checks](../development/testing.md#downloaded-game-data).
Review the [third-party mod warning](../reference/third-party-mods.md#security-and-compatibility-warning)
before using `--all-mods`.

~~~bash
# gamelist.json and configs/forza.json
tools/fetch-configs

# also extract the memory-monitor configs
tools/fetch-configs --monitor-configs

# Only run this if you want every listed mod archive.
tools/fetch-configs --all-mods
~~~

For the experimental Apex 6 renderer, run `tools/fetch-configs --xhaptics`
separately. It downloads [shared DSP presets](../development/xhaptics.md#fetch-renderer-presets)
without refreshing the game list or downloading mods. The default works
with unlisted games too. Use [`tools/fetch-configs --xhaptics-list`](../development/xhaptics.md#check-for-game-specific-tuning)
for the optional Apex 6 catalog.

Use **Games → Update list** or `tools/fetch-configs` to refresh the Apex 5
catalog. On its next poll the running detector checks existing processes
against the new executable names and aliases. An active game that still
matches its catalog ID keeps its session. If the detector cannot read the
update, it keeps using its last usable list. Counts in the upstream list
may change whenever the data is refreshed.

## Apex 6 xHaptics

On the selected Apex 6 or Pro, **xHaptics** and **DualSense** stay visible
while either session is active. Only one can run on that pad. Before
switching modes or editing the controller, stop the active session and
wait for the app to read the pad again.

| Running session | How to stop it |
|---|---|
| Manual playback started in this window | **xHaptics → Stop** |
| Auto | Turn off **Auto on this controller** for the game, or exit the game. |
| USB DualSense | Turn off **DualSense → Present as a DualSense (experimental)**. |

### Start playback

1. RPM, DEB and AppImage releases include the renderer. If running from a
   checkout, [build it first](setup.md#build-the-renderer-from-a-checkout).
   Select the controller and open **xHaptics → Downloads**. Choose **Download shared presets**
   and **Update game list**.
2. For **Forza Horizon 4, 5 or 6**, select the game, then choose
   **Downloads → Download racing presets**. This installs **Balanced (UDP)**
   and **Enhanced (UDP)** for the selected game. All three games use the
   same racing samples from the shared presets. Choose a UDP preset and
   use the button below **Start** if a warning asks you to install or
   update either download. In the game's HUD and Gameplay settings, enable
   **Data Out** at `127.0.0.1:5300`. One listener can use that port at a time.
3. Press **Start** and drive. Active effects fade in menus. Driving resumes feedback.
   For **Audio and rumble** or another audio game, start game audio, choose
   its PipeWire stream and press **Start**. Select trigger output on either
   model or linear grip output on the Pro. Adjust the audio mix live.
   [Diagnostics](../development/xhaptics.md#diagnostics)
   shows levels, packet counters and the latest session log.
4. Stop manual playback. Select a game with an executable and turn on **Auto on
   this controller**. [Turn on game detection in Setup](#optional-game-detection).
   Launch the game without pressing **Start**. UDP Auto starts listening when
   the game process appears. Audio Auto waits for matching sound.
   Check **Diagnostics** for **Auto**, the game title and the selected source.
   Try a scene with effects and squeeze each trigger. Quiet scenes can show
   input activity with no motor output.

### Audio mix and speech filtering

Select a game in **xHaptics**. Choose **Triggers → Audio preset** and, on
the Pro, **Grips → Audio preset** independently. Onimusha defaults to
`hpss-balanced` for grips and `hpss-punch` for triggers. **Audio gain**
adjusts feedback from sounds such as footsteps. **Fusion gain** adjusts the
game-rumble contribution on the same tab. Manual and Auto use the saved
choices for that game.

**Audio → Filter speech** reduces the audio contribution during dialogue.
Game rumble bypasses the filter. If Diagnostics shows `Speech filter off`
with the switch enabled, [check the renderer used by that session](setup.md#apex-6-xhaptics)
and restart playback after fixing the build or runtime.

### If Auto does not start

Auto waits while manual playback or DualSense owns the pad. If the game is
still running when the pad becomes available, UDP Auto can start immediately.
If nothing starts, check the [installed renderer](setup.md#host-helper) and
run `journalctl --user -u flydigid.service -b` for detection errors.
An unreadable catalog update keeps the last usable list. Duplicate
controller UUIDs in [`auto.json` or `racing.json`](../development/xhaptics.md#automatic-playback)
pause Auto until corrected. UUID matching ignores letter case.

## Apex 5 per-game routes

The [game detection service](../development/game-detection.md#automatic-daemon)
supervises the Apex 5 adaptive-trigger and Apex 6 xHaptics engines. Use `flydigid` in the foreground only when the service is stopped.

[Fetch the game data](#fetch-game-data), then run `tools/flydigi-auto list`
to check the title and route. An exact English title takes precedence.
Otherwise the first substring match wins. For example, “Death Stranding”
can select Director’s Cut and its memory monitor. If the sequel is listed
with the vibration route, enable its preset with the full title.

~~~bash
tools/flydigi-auto on "DEATH STRANDING 2 : ON THE BEACH"
~~~

Enabling or disabling Auto or changing a game’s route takes effect on the
next poll. The detector stops the previous helper before starting another.
If the [preferences file](../development/game-detection.md#shared-game-preferences)
is unreadable or damaged, Apex 5 Auto pauses until it can read the file.

Monitor, Forza telemetry and DSX each drive one Apex 5. Choose it under
**Devices → Game daemon controller**. Changing this choice affects the
next route. **Automatic** uses the first available Apex 5. An explicit
`--device` takes precedence. If the saved controller is
missing or incompatible, the helper reports the problem. Vibration presets
apply to every attached compatible pad. The [desktop picker and xHaptics
Auto](setup.md#which-controller-does-the-app-use) have independent selections.

Alternatively, set this Steam launch option for the vibration preset,
substituting the absolute path to the wrapper.

~~~text
/path/to/flydigi-run "DEATH STRANDING 2 : ON THE BEACH" -- %command%
~~~

For a standalone game route, run only the example that matches the game.

~~~bash
# Forza Data Out: configure 127.0.0.1:5300 in the game
tools/flydigi-forza

# a DualSenseX-compatible mod
tools/flydigi-dsx

# game-memory route; probe offsets before enabling writes
tools/fetch-configs --monitor-configs
monitor_dir="${XDG_DATA_HOME:-$HOME/.local/share}/openflydigi/configs/monitor"
ls "$monitor_dir"
# Replace GAME.json with the matching filename from the listing.
tools/flydigi-monitor --probe "$monitor_dir/GAME.json"
tools/flydigi-monitor "$monitor_dir/GAME.json"
~~~

On Apex 5, Forza returns both triggers to Normal when you enter a menu or
when 500 ms pass without valid telemetry. The listener stays open and resumes
effects when driving data returns. This works in Auto and standalone mode.

The Forza parser has built-in layouts for 311-byte packets at offset 0 and
324-byte packets at offset 12. Use `--accept LEN:OFFSET` only after verifying a
newer packet layout.

Memory-monitor pointer chains are game-build-specific. Probe after a game
update before allowing the route to write effects.

## Masking the physical pad for games

Enable masking when you want a game to see a single DualSense for each Apex
you emulate. The setting defaults to off and is remembered per controller UUID.
A checkout can run the relay without installing the [host helper](setup.md#host-helper).
One authorization covers attachment and optional masking. Without masking
the privileged helper exits after attachment. With masking it stays available
to restore the pad and handle reconnects until that relay stops.

1. Select the physical pad in **Devices**. On Apex 5, turn off **Let other
   software take the pad over** on the Controller page. On Apex 6 and Apex 6
   Pro, use XInput mode. Then open **DualSense**.
2. With emulation stopped, enable **Hide this physical controller during
   emulation**. Turn on **Present as a DualSense** (labelled **experimental**
   on Apex 6 models) and authenticate when prompted.
3. Wait for **Hidden. You can start the game.** For a Steam game with native
   DualSense support, disable Steam Input for that title. Remove
   `SDL_GAMECONTROLLER_IGNORE_DEVICES` and `SDL_JOYSTICK_IGNORE_DEVICES`
   from its launch options if you added them for the Apex. Preserve any
   unrelated launch options. Repeat the pad setup now for a second player
   using DualSense emulation.
4. Launch the game, or restart it if it was already open. Masking applies
   when a process opens the controller.

Other physical controllers stay available. Each virtual DualSense created
from the app gets its own inputs, feedback and USB audio device. To keep
emulation running during a game, leave the window open, minimize it or
enable **Keep OpenFlydigi in the system tray** before closing it. Quitting
stops all sessions. To restore access to just one physical pad, select it
and turn off **Present as a DualSense**.

For terminal use, get the pad's `uid:…` selector from
`tools/flydigi-devices list` and use the masked command for its model below.
Wait for `Physical controller masked for new opens` before launching the
game. Ctrl-C stops that relay and restores the pad.

Both `flydigi-ds5` and its alias `flydigi-ds5-usbip` use USB/IP. The host
needs `vhci-hcd` and administrator access for the initial attachment.
You can run the checkout and installed commands as your user and approve
the Polkit prompt, or keep using `sudo` as shown below. Both paths run the
relay as your user. For the AppImage, replace `sudo tools/flydigi-ds5` in the examples with
`~/Applications/OpenFlydigi.AppImage flydigi-ds5` and approve the Polkit prompt.
See [updating local device rules](setup.md#updating-local-device-rules) when upgrading.

## Changing feedback during a game

On **DualSense**, change **Reproduce haptic audio on the pad's motors**
or choose the trigger renderer. Apex 5 offers **OpenFlydigi adjustable
triggers (experimental)**. Apex 6 and Pro offer **Use shared Fusion triggers**.
Choose **Apply** to restart the controller client with both settings. The game keeps its
USB controller and audio device. Input briefly returns to neutral, and
feedback resumes with the next game output. Turning off grip audio still
allows HID rumble and adaptive triggers.

Apply is available for clients started by the desktop. For a terminal or
custom renderer, restart that client with the desired settings. Changing
the physical mask requires stopping emulation and starting it again.

### Running the proxy and controller separately

Normal startup launches both processes. For testing another renderer,
start the USB/IP proxy once in a terminal. Use a full UUID from
`tools/flydigi-devices list`. Omit `--hide-physical` if you want to keep
the physical pad visible.

~~~bash
tools/flydigi-ds5 --proxy-only --device uid:YOUR_UUID --hide-physical
~~~

Start the controller in a second terminal. The example uses the default
Apex 5 renderer. Add `--adjustable-triggers` to try the adjustable renderer.
Add `--experimental-apex6` for Apex 6 or Pro.

~~~bash
tools/flydigi-ds5 --attach --device uid:YOUR_UUID --motors
~~~

Press Ctrl-C in the **controller terminal** and start another client with
the same UUID. The game keeps its USB device and receives neutral input
in the gap. A [custom renderer](../development/dualsense.md#connecting-a-new-renderer)
can connect directly to the socket printed by the proxy. Only one client
can be attached at once. `tools/apex5-setup sessions` shows the controller
PID or reports that the proxy is waiting. Press Ctrl-C in the **proxy
terminal** or use Stop in the desktop app to end emulation and restore the
physical controller.

## Apex 5 virtual DualSense

Before starting the relay, turn off **Controller → Let other software
take the pad over**. The app blocks startup while this setting is on.
The CLI can still start with [working motion but unresponsive sticks and buttons](../research/steam.md#feature-availability-with-third-party-control).

For input, triggers, rumble and game haptic audio, substitute the selected
controller's UUID.

~~~bash
sudo tools/flydigi-ds5 --device uid:YOUR_UUID --hide-physical --motors
~~~

Omit `--hide-physical` to keep the physical pad visible. The Apex 5 translates
DualSense effects into native force-trigger commands. The relay forwards
both trigger inputs without adding a delay. `--motors` converts
haptic audio to low- and high-frequency levels for its two rotary grip
motors. Omit it to keep input, triggers and HID rumble without grip audio.

The default **Flydigi Space Station** renderer sends L2 feedback immediately
and delays R2 feedback by 100 ms. Turn on **OpenFlydigi adjustable triggers
(experimental)** or add `--adjustable-triggers` for independent delays,
both set to 0 ms by default. The adjustable renderer translates eleven
effect types using the game's zones, strength and vibration rate. You can
[change renderers during a game](#changing-feedback-during-a-game).

The adjustable renderer filters rapid repeats of the same Weapon effect
and matching aim feedback. It can temporarily release the motor after
breakthrough and use strength changes on the next pull. A change to the
other trigger can still drive both motors. See the [firmware tests](../research/apex5-triggers.md#held-weapon-updates).

If the Apex 5 sleeps, the virtual pad stays attached. On reconnect, the relay
reapplies the last trigger effect for each side. If the controller process
fails, the proxy keeps the virtual pad and physical mask active. Check the
error and [reattach a controller](#running-the-proxy-and-controller-separately)
with `--attach`.

### Fine-tune Apex 5 triggers

Turn on **OpenFlydigi adjustable triggers (experimental)** on the DualSense
page. Under **Feedback delay**, set L2 and R2 independently from 0 to 100 ms
in 1 ms steps. Each delay applies to all game-requested changes on that side,
including Off. To match the previous timing, set L2 to 0 and R2 to 100.
Local release and re-engagement still follow trigger travel immediately.

Choose an effect by name or hex code to tune it separately.

- With a desktop client running, **Apply** saves tuning and restarts the
  selected controller client once with the new tuning, renderer and grip
  settings. This saves any tuning edits even when switching back to
  Space Station. The virtual pad and physical mask stay active.
- Before emulation starts, **Save tuning** saves your edits for the next
  launch. Starting emulation with adjustable triggers also saves the draft.
- If you started a client in a terminal, save your tuning and restart that
  client to pick it up.

Use the arrow beside a slider or switch to reset just that setting.
Hover over the arrow to see the default value.
**Reset effect** restores just the selected effect and keeps both delays.
**Reset all** restores all eleven effects and sets both delays to zero.
Resets change the draft. **Reload saved** discards the draft.
Both sides and all Apex 5 controllers for this user share the saved file.
Other running clients keep their current settings until their next launch.
Tuning leaves stored controller profiles, reported input, Space Station
and Apex 6 unchanged.

| Effect | Controls |
|---|---|
| Simple Feedback (01), Limited Feedback (11), Feedback (21) | Start offset and strength |
| Simple Weapon (02), Limited Weapon (12), Bow (22), Weapon (25) | Start and break offsets, strength, release after breakthrough, release margin and re-engagement gap |
| Simple Vibration (06), Gallop (23), Vibration (26), Machine (27) | Start offset, strength, rate and pressure |

Offsets use counts on the 0–255 axis. Positive values move the point
deeper into the pull. Strength and rate scale the game's translated
effect. At 100% its value stays unchanged. Set strength to 0% to disable
one effect. The firmware limits the available range. Several low strength
values can feel identical, especially for Weapon. Strength changes the
load before breakthrough. The initial kick follows a fixed motor sequence.

**Gallop (23)** and **Machine (27)** default to 10% strength. All other
effects default to 100%. Existing saved values take precedence. To try
the new defaults, reset **Strength** for each of those two effects.

For Gallop and Machine, vibration stops after the last zone requested
by the game. Ease back five counts to resume. For example,
an effect ending in zone 8 stops at 231 and resumes at 226. Zone 9 includes
full travel. You may feel a single pulse as the motor switches to Normal.

For **Weapon (25)** the game chooses the start and end zones and strength.
With zones 2–3 the estimated break is 77. The adjustable renderer switches
the motor to Normal 25 counts later at 102, then restores resistance
5 counts below the break at 72. If a Weapon effect is due when the trigger
is already at or past 102, the motor stays in Normal until the same return
point. This can skip a late first kick. Increase **Re-engagement gap** to require more release.
Zero can cause a kick on the return stroke. Increase **Release margin** if
the first kick feels cut short. Turn off **Release after breakthrough**
to leave the motor in its native mode. The switch defaults to on for
Weapon only. Other zones use the same offsets from their own break.
These settings do not control when a game accepts another shot.

The desktop and CLI use `$XDG_CONFIG_HOME/openflydigi/apex5-triggers.json`,
normally `~/.config/openflydigi/apex5-triggers.json`. A partial file is valid.
Set `l2_delay_ms` and `r2_delay_ms` at the top level. An omitted delay
defaults to zero, including in files saved before delay controls were added.
This example delays R2 by 8 ms, moves the re-engagement point from 72 to 67
for zones 2–3 and increases Feedback strength by 10%.

~~~json
{
  "version": 1,
  "l2_delay_ms": 0,
  "r2_delay_ms": 8,
  "effects": {
    "25": {"rearm_gap": 10},
    "21": {"strength_percent": 110}
  }
}
~~~

| JSON field | Range | Default |
|---|---|---|
| `l2_delay_ms`, `r2_delay_ms` (top level) | 0–100 ms | 0 |
| `start_offset`, `end_offset` (break) | −255 to 255 | 0 |
| `strength_percent` | 0–200 | 10 for 23 and 27, otherwise 100 |
| `frequency_percent` | 1–400 | 100 |
| `pressure` | 1–255 | 1 |
| `release_after_break` | true or false | true for 25 only |
| `release_margin` | 1–255 | 25 |
| `rearm_gap` | 0–255 | 5 |

Use two-digit hex effect keys and integer values except for the switch.
Omitted fields use defaults. Each adjustable client reads the file once
at startup and uses defaults if the file is missing or invalid. Invalid files
also produce a log message. See the [firmware limitations](../research/apex5-triggers.md#intent-and-approximation)
for the effects that lose detail in translation.

## Apex 6 and Apex 6 Pro virtual DualSense

Use XInput mode. Select the physical pad in **Devices** and open **DualSense**.
Enable **Present as a DualSense (experimental)** and **Reproduce haptic
audio on the pad's motors**. For a terminal launch with
those playback settings, use the UUID from `tools/flydigi-devices list`.

~~~bash
sudo tools/flydigi-ds5 --experimental-apex6 --device uid:YOUR_UUID --hide-physical --motors
~~~

Both Apex 6 models use USB/IP. The command above enables per-pad masking.
Omit `--hide-physical` to keep the physical pad visible.
See [Masking the physical pad for games](#masking-the-physical-pad-for-games) for the desktop and Steam settings.

Both models approximate **11 DualSense trigger effect types** with vibration.
You can [change modes while playing](#changing-feedback-during-a-game).
The desktop remembers the trigger choice per controller.

| Trigger mode | How to select it | What you feel |
|---|---|---|
| Independent motors (Mode 4) | Default. Leave **Use shared Fusion triggers** off. | Each trigger plays its own preset. In Deathloop, the light aiming buzz on LT can continue through the kick on RT. |
| Shared Fusion (Mode 3) | Turn on **Use shared Fusion triggers** or add `--fusion-triggers` to the command above. | The relay mixes the two effects into one waveform. Both held triggers can feel the mix, including changes in strength and timing. |

**Analog travel with independent motors.** While a preset is armed,
the pad can report only released or fully pressed over XInput. The relay
recovers analog travel from the same raw stream that supplies gyro input.
With `--no-motion`, the relay still reads raw travel and leaves gyro and
accelerometer input disabled. If the stream stops or carries mapped values,
an affected trigger can act like an on/off button until raw readings resume.
For games that depend on partial pulls, choose shared Fusion if you need
normal XInput travel throughout. [Effect mappings and limits](../development/apex6.md#trigger-feedback)

The trigger choice leaves grip playback unchanged.

| Model | What the grips play |
|---|---|
| Apex 6 | Rotary motors play HID rumble and, with `--motors`, the same low/high-band audio conversion as Apex 5. The relay needs write access to this pad's evdev gamepad node for grip output. |
| Apex 6 Pro | Linear motors play the game's left and right haptic audio channels with `--motors`. The relay also converts HID grip rumble to tones. |

Gyro and accelerometer input are enabled by default when the pad reports an
IMU. Use `--no-motion` to disable them. On reconnect, both Apex 6 models
release old effects and wait for fresh game output. Stop emulation before
editing the selected pad's settings. [Playback and diagnostics](../development/dualsense.md) · [Game results by model](../development/game-detection.md#dualsense-mode)

## SDL launch options when masking is off

To filter physical pads for just one SDL game, use the matching Steam launch
option below. SDL filters by USB vendor and product ID, so every pad with a
listed ID is hidden from that game, including a second player's matching pad.

Apex 5 (`37d7:2501`)

~~~text
SDL_GAMECONTROLLER_IGNORE_DEVICES=0x37d7/0x2501 SDL_JOYSTICK_IGNORE_DEVICES=0x37d7/0x2501 %command%
~~~

Apex 6 and Apex 6 Pro (`37d7:2501` and `37d7:2502`, also matches Apex 5)

~~~text
SDL_GAMECONTROLLER_IGNORE_DEVICES=0x37d7/0x2501,0x37d7/0x2502 SDL_JOYSTICK_IGNORE_DEVICES=0x37d7/0x2501,0x37d7/0x2502 %command%
~~~
