# OpenFlydigi — Flydigi controller configuration for Linux

OpenFlydigi is an unofficial Linux alternative to Flydigi Space Station.
Use the desktop app or command-line tools to remap buttons, record macros,
adjust stick response and gyro controls, and back up controller profiles.

- **Apex 6 and Apex 6 Pro** (experimental) — Set up three Shift layers,
  assign different actions as you pull a trigger, and fine-tune stick and
  trigger response curves. On compatible firmware, you can also steer by
  tilting the controller or use a stick as a mouse.
- **Apex 5** — Tune ForceAdapt adaptive triggers and switch effects
  automatically when a game starts.

Both generations support custom screen images and GIFs over USB and can
emulate a DualSense in compatible games. The Apex 5 reproduces trigger
effects with resistance, while the Apex 6 models use vibration. The
**Apex 6 Pro** can also play the game's left and right haptic audio
channels through its linear grip motors.

[Quick start](#quick-start) · [Desktop app](#desktop-application) ·
[Profile backups](#common-workflows) · [DualSense setup](#masking-the-physical-pad-for-games) ·
[CLI reference](#command-reference) · [Documentation](#documentation)

## Supported hardware

| Device | Linux support | What to expect |
|---|---|---|
| [Flydigi Apex 5](#inspect-an-apex-5) | Hardware-tested | Profiles, lighting, vibration, adaptive triggers, [game integration](#apex-5-per-game-routes) and [DualSense emulation](#apex-5-virtual-dualsense). [Screen uploads](#apex-5-display) require a USB cable. |
| [Flydigi Apex 6 Pro](#experimental-apex-6--apex-6-pro) | Experimental, tested over USB and receiver | Profile editing, macros, response curves, gyro, lighting, vibration, wired screen uploads and [USB DualSense emulation](#apex-6-and-apex-6-pro-virtual-dualsense). Some settings and motor behavior still need testing. |
| [Flydigi Apex 6](#experimental-apex-6--apex-6-pro) | Experimental | Shares the Pro's configuration tools. Grip playback on the base model still needs hardware testing. |
| [Flydigi Vader 5 Pro](#vader-5-pro) | Experimental on the 2.4 GHz receiver (`37d7:2401`) | Profiles, remapping, sticks, gyro, vibration, lighting, settings and macros. A contributor verified reads on one receiver. Writes still need hardware testing. |
| [Flydigi CD2 charging dock](#cd2-charging-dock) | Hardware-tested | Configure dock settings and eight lighting effects, or sample images and GIFs onto 162 LEDs. Nickname writes are unverified. |

Other Flydigi devices may appear in the device list. Standard configuration
commands refuse unsupported models. Some developer tools can send raw commands
without checking the model. See [validation results and known limits](PROGRESS.md).

## Quick start

You need Linux with hidraw support, Git and Python 3.9 or newer.
The core CLI uses only the Python standard library. Run these commands
from a terminal to download OpenFlydigi and check your system.

~~~bash
git clone https://github.com/mkaliaha/openflydigi.git
cd openflydigi
tools/apex5-setup
~~~

If you need [device permissions](#base-requirements), run
`tools/apex5-setup install-rules`. This step asks for administrator access.
Connect or reconnect your controller, receiver or dock, then run

~~~bash
tools/flydigi-devices list
~~~

Look for your device name and any reported firmware and battery level. If you have several
devices, [select one by its UID or nickname](#select-a-device).

- **Desktop app** — Install the [Qt and Kirigami packages](#desktop-application)
  from your distribution, then run `python3 -m gui` from the checkout.
- **Command line** — [Read settings and back up a profile](#common-workflows)
  before editing. On Apex 6 models, applied changes can persist without saving.
- **Automatic game detection** — [Fetch the game data](#fetch-game-data)
  and [set up the background service](#optional-apex-5-game-detection) for Apex 5 adaptive triggers.

## Requirements

### Base requirements

- Linux with hidraw support.
- Python 3.9 or newer.
- Read and write access to the controller or dock's vendor hidraw node.
- On systems that restrict access, `udev/72-flydigi-apex5.rules` covers
  - the Vader 5 Pro receiver’s vendor interface (`37d7:2401`, interface 01);
  - the Apex 5 vendor interface (`37d7:2501`);
  - the experimental Apex 6 vendor interface (`37d7:2502`);
  - the CD2 dock (`37d7:6001`);
  - the display bootloader serial device (`ffaa:5555`);
  - `/dev/uhid`;
  - the virtual DualSense input sub-devices.

If you can already read and write the vendor hidraw node, ordinary configuration
needs no additional rule. DualSense emulation uses separate virtual devices.
Screen uploads need access to the bootloader’s `/dev/ttyACM*` port. To install
the rules, run

~~~bash
tools/apex5-setup install-rules
~~~

The command escalates through `pkexec` only for the system rules. The rule file
must sort before systemd's `73-seat-late.rules` so that `TAG+="uaccess"` is
acted on. The setup command also removes the obsolete
`99-flydigi-apex5.rules` and reloads udev.

### Feature-specific requirements

| Feature | Additional requirements |
|---|---|
| Desktop application | Distribution PySide6, Kirigami, Kirigami Addons, and the desktop Qt Quick Controls style |
| Host helper | A systemd user manager, session D-Bus, host Python with PyGObject (Gio and GLib), and `busctl` in the frontend environment |
| CLI image/GIF conversion and preview | Pillow |
| Memory-monitor game route | `kernel.yama.ptrace_scope = 0` and execution on the host, not inside a container |
| Apex 5 virtual DualSense over uhid | Writable `/dev/uhid` |
| Virtual DualSense with USB audio/haptics | The `vhci-hcd` kernel module and one authentication to attach the virtual USB device |
| Hide a physical pad during DualSense emulation | OpenFlydigi's bundled helper, started by the relay with desktop authentication or `sudo`. Works without InputPlumber. |
| Standalone haptic-audio bridge | `parec` and `pactl` from pulseaudio-utils |

Disable Steam Input for games that should use the virtual DualSense directly.

The current desktop runs from a checkout, either on the host or inside Distrobox.

## Optional Apex 5 game detection

After the [quick start](#quick-start), run these commands from the repository
root to enable automatic game detection for Apex 5. Before you start,
[fetch the game data](#fetch-game-data) and check the
[host helper requirements](#feature-specific-requirements).

~~~bash
tools/apex5-setup install-unit
tools/apex5-setup enable
tools/apex5-setup start
~~~

To add the [desktop app](#desktop-application) to your application menu, run
`tools/apex5-setup install-desktop`.

The source installer copies the helper, detector and driver tools to
`~/.local/lib/openflydigi/`. The menu entry points to the GUI checkout and
needs reinstalling if you move it or switch between a native and a
container launch. Run `tools/apex5-setup install-desktop` where you run
the GUI. The helper and game detector run on the host.

### Host helper

The GUI and CLI share one helper per user. D-Bus activates
`openflydigi-host.service` on demand. The separate `flydigid.service` watches
for games. `start` and `stop` control detection for this session. `enable` and
`disable` set the login preference. Reinstalling preserves that preference.

```bash
tools/apex5-setup stop
tools/apex5-setup sessions
tools/apex5-setup stop-relay "uid:<full-controller-uuid>"
```

Use the full selector printed by `sessions` in the last command. A relay gets
time to restore its controller and release its USB port. Other controllers
keep their sessions. Attaching a virtual USB device still uses the existing
authentication prompt.

In the desktop app, turn on **Setup → Desktop → Keep OpenFlydigi in the system
tray** to hide the window when you close it. Click the icon to reopen it. The
tray menu can stop game auto mode, stop DualSense emulation for one controller,
or stop everything and quit. It covers both USB and legacy HID-only relays.
If a stop fails, the window reopens with the details so you can retry. These
actions preserve your game detection preference for the next login.

The session bus name is `org.openflydigi.HostHelper` at
`/org/openflydigi/HostHelper`. `GetInfo` on the interface of the same name
returns the API version and the owner's update instructions. Version 1 uses
`org.openflydigi.HostHelper1` for `GetGameDetection`, `SetGameDetection`,
`SetStartAtLogin`, `ListRelays` and `StopRelay`. The tray uses the additional
`ListEmulationSessions` and `StopEmulation` methods for both relay types.
If the tray asks for a helper update, use **Setup → Host helper → Reinstall**
for a source installation.

## Fetch game data

The GUI, CLI and detector share the downloaded game list and configs under
`$XDG_DATA_HOME/openflydigi/` (normally `~/.local/share/openflydigi/`).
A checkout falls back to its local game list and configs when the shared
path is missing. `install-unit` copies only missing files into the shared
directory. Mod archives stay in the checkout under `mods/`. The downloads belong to Flydigi.
On a fresh clone, fetch the data before running the full [test suite](#tests)
or using the daemon, `flydigi-auto`, `flydigi-run`, the Forza route, or the
populated Games page.

~~~bash
# gamelist.json and configs/forza.json
tools/fetch-configs

# also extract the memory-monitor configs
tools/fetch-configs --monitor-configs

# optionally download every upstream mod archive
tools/fetch-configs --all-mods
~~~

The desktop Games page can fetch the current game list with **Update list**.
Counts in the upstream list are not project constants and may change whenever
the data is refreshed.

## Select a device

List the bus, then inspect one device in full:

~~~bash
tools/flydigi-devices list
tools/flydigi-devices show --device uid:1420
tools/flydigi-devices show --device Couch
~~~

`list` prints a stable key, node, display label, firmware, and battery state.
`show` prints the full model, UID, reported address, nickname, and selector.

The standard registry selector accepts a hidraw path, UID or UID prefix, MAC
address, or exact nickname. It is supported by the day-to-day multi-device
commands listed below.

- `flydigi-apex6` and `flydigi-charger`
- `flydigi-ds5` and `flydigi-ds5-usbip`
- `flydigi-dsx`, `flydigi-forza`, and `flydigi-monitor`
- `flydigi-mapping`, `flydigi-screen`, and `flydigi-settings`
- `flydigid`

Some Apex-specific tools do not yet select by compatible model:

- `flydigi-haptics` and `flydigi-run` open the first new-protocol controller
  node and apply their Apex capability gate only afterwards. If a Vader sorts
  first, it is refused and a later Apex is not tried. They do not support Vader.
- `flydigi_cmd.py --device` accepts a raw hidraw path only.
- `hid_probe.py` accepts optional positional hidraw paths.
- Bench probes vary and some are ungated; use each tool's `--help` before
  attaching multiple pads.

The desktop application selects pads and docks independently. Explicitly
choosing an Apex 5 or Vader 5 Pro also sets the daemon's preferred pad for
single-pad routes. Choosing an Apex 6 changes only the desktop selection.
The daemon applies game vibration presets to every compatible pad.

To exercise multi-device paths without hardware:

~~~bash
FLYDIGI_MOCK_BUS='pad=Desk,pad:f5=Couch,dock:1=Shelf' tools/flydigi-devices list
~~~

The short form adds simulated devices alongside any physical ones.
Use [a JSON mock bus with `hide_real`](AGENTS.md#mock-desktop) to hide
physical devices from enumeration. The CLI, daemon and app share this option.

## Common workflows

Use the selector from `tools/flydigi-devices list` when several pads are attached.
The settings and profile formats depend on the model.

| Workflow | Apex 5 | Apex 6 / Apex 6 Pro |
|---|---|---|
| Read settings | `tools/flydigi-settings --device uid:YOUR_UID show` | `tools/flydigi-apex6 --device uid:YOUR_UUID settings` |
| Back up a profile | `tools/flydigi-mapping --device uid:YOUR_UID backup 0 profile0.bin` activates and reads slot 0. Save pending edits first. | Controller → Apex 6 profile library → Back up active slot, or `tools/flydigi-apex6 --device uid:YOUR_UUID backup profile.json` |
| Try a profile change | Apply changes in working memory. Save to keep the edit after a slot switch or power loss. | An applied mapping survived both a slot switch and a restart on Pro firmware 9.0.6.8. To undo a trial, reapply the original values or restore the saved profile package to its original slot. |
| Display upload | Screen page or `tools/flydigi-screen`, over USB | Screen page over USB, or `tools/flydigi-screen` with `--experimental-apex6` |

The [Apex 6 guide](#experimental-apex-6--apex-6-pro) covers native desktop editors,
profile restoration, the local profile library, and the experimental USB DualSense relay.

### Inspect an Apex 5

~~~bash
python3 tools/hid_probe.py
tools/flydigi-devices show
tools/flydigi-settings show
tools/flydigi-mapping list
~~~

`flydigi-mapping list` reads each slot in turn. Each read activates that
profile and re-seats the Apex 5 trigger motors. Save pending edits first.
Use `flydigi-devices show` to inspect identity without switching slots.

### Back up and edit an Apex 5 profile

**Save any pending edits first.** Reading a slot activates it and can replay its
trigger effects. With multiple controllers, use the [device selector](#select-a-device)
on every command. This example backs up the first slot on an Apex 5.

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

The current CLI backup format is the raw 840-byte profile blob. On a Vader 5,
macros live in a separate v3.2 macro store, so CLI backup/restore does **not**
back up or restore those macros. Use the desktop application's packed profile
backup for the complete v3.2 profile until the CLI adopts the same format.

`tools/flydigi-mapping apply SLOT` switches profiles on both supported pad
models. On a Vader 5 it reports that stored force-trigger engagement was
skipped because the hardware has no adaptive triggers.

Safety-sensitive reset commands are deliberately separate:

~~~bash
# restore one slot by writing this model's factory profile
tools/flydigi-mapping reset 0

# command 175: reset every profile and every profile name
tools/flydigi-mapping reset-all
~~~

`reset-all` is destructive, resets all four XInput profiles, removes their
names, and cannot be undone. Both commands ask for confirmation unless their
explicit bypass option is supplied. A single-slot Vader 5 Pro reset also writes
the edition's factory RGB preset for profiles 1, 2, and 4 (CLI slots 0, 1, and 3).
Space Station 4.2.3.1 supplies no RGB preset for profile 3, so its lighting is
preserved. A single-slot Apex 5 reset also preserves the separate RGB settings.

### Apex 5 device settings

~~~bash
tools/flydigi-settings sleep 30
tools/flydigi-settings sleep never
tools/flydigi-settings show
~~~

Every settings write except `restart` is followed by a full read-back. The
`report-rate` and `xbox-home` commands require `--i-know` because their behavior
is unmeasured or ambiguous on the reference hardware.

### Apex 5 per-game routes

The [game detection service](docs/findings-games.md#automatic-daemon)
supervises the Apex 5 adaptive-trigger engine. It is the only registered
engine. Use `flydigid` in the foreground only when the service is stopped.

[Fetch the game data](#fetch-game-data) before using these commands.

~~~bash
# daemon and per-game policy
tools/flydigid
tools/flydigi-auto on "Death Stranding"

# Steam launch wrapper for vibration-preset games
/path/to/flydigi-run "DEATH STRANDING 2" -- %command%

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

The Forza parser has built-in layouts for 311-byte packets at offset 0 and
324-byte packets at offset 12. Use `--accept LEN:OFFSET` only after verifying a
newer packet layout.

Memory-monitor pointer chains are game-build-specific. Probe after a game
update before allowing the route to write effects.

### Masking the physical pad for games

Enable masking when you want a game to see a single DualSense for each Apex
you emulate. The setting defaults to off and is remembered per controller UUID.

1. Select the physical pad in **Devices** and open **DualSense**. Use XInput
   mode on the Apex 6 and Apex 6 Pro.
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
from the app gets its own inputs, feedback and USB audio device. Closing the app
window leaves emulation running. To restore access to one physical pad,
select it and turn off **Present as a DualSense**.

For terminal use, get the pad's `uid:…` selector from
`tools/flydigi-devices list` and use the masked command for its model below.
Wait for `Physical controller masked for new opens` before launching the
game. On the Apex 5 uhid route, also wait for `virtual DualSense created`.
Ctrl-C stops that relay and restores the pad.

### Apex 5 virtual DualSense

For input, triggers, rumble and game haptic audio, use USB/IP. The uhid
alternative carries input and HID effects. To start either relay with
masking enabled, substitute the selected controller's UUID.

~~~bash
# USB/IP + vhci-hcd, including haptic audio
sudo tools/flydigi-ds5-usbip --device uid:YOUR_UUID --hide-physical --motors

# uhid input/effects only, without haptic audio
sudo tools/flydigi-ds5 --device uid:YOUR_UUID --hide-physical
~~~

Omit `--hide-physical` to keep the physical pad visible. In that case the
uhid relay can run as your usual user with write access to `/dev/uhid`.

The Apex 5 translates DualSense effects into native force-trigger commands.
On USB/IP, `--motors` converts haptic audio to low- and high-frequency levels
for its two rotary grip motors. The uhid relay supports HID rumble and triggers.
If the Apex 5 sleeps, the virtual pad stays attached. On reconnect, the relay
reapplies the last trigger effect for each side.

### Apex 6 and Apex 6 Pro virtual DualSense

Use XInput mode. Select the physical pad in **Devices** and open **DualSense**.
For grip audio, turn on **Reproduce haptic audio on the pad's motors** before
enabling **Present as a DualSense (experimental)**. For a terminal launch with
those playback settings, use the UUID from `tools/flydigi-devices list`.

~~~bash
sudo tools/flydigi-ds5-usbip --experimental-apex6 --device uid:YOUR_UUID --hide-physical --motors
~~~

Both Apex 6 models use USB/IP. The command above enables per-pad masking.
Omit `--hide-physical` to keep the physical pad visible.
See [Masking the physical pad for games](#masking-the-physical-pad-for-games) for the desktop and Steam settings.

Both models approximate **11 DualSense trigger effect types** with vibration
gated by physical trigger travel. For example, a resistance zone produces a
buzz and a weapon break produces a short kick. Each side tracks its own effect
and both share one trigger waveform channel. [Effect list and routing](docs/findings-apex6.md#trigger-feedback)

| Model | What the grips play |
|---|---|
| Apex 6 | Rotary motors play HID rumble and, with `--motors`, the same low/high-band audio conversion as Apex 5. The relay needs write access to this pad's evdev gamepad node for grip output. |
| Apex 6 Pro | Linear motors play the game's left and right haptic audio channels with `--motors`. The relay also converts HID grip rumble to tones. |

Gyro and accelerometer input are enabled by default when the pad reports an
IMU. Use `--no-motion` to disable them. On reconnect, both Apex 6 models
release old effects and wait for fresh game output. Stop emulation before
editing the selected pad's settings. [Playback and diagnostics](docs/findings-haptics.md) · [Game results by model](docs/findings-games.md#dualsense-mode)

### SDL launch options when masking is off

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

### Apex 5 display

The Apex 5 display upload must be wired. A wireless upload can switch the
display chip into bootloader mode without exposing the serial device needed to
finish the transfer.

**Disconnect other screen bootloaders first.** The Apex 5 uploader refuses
to switch modes if a screen bootloader is already visible. For recovery, use
`--port /dev/ttyACM0` with the actual tty in place of `--device`. Both Apex
generations use `ffaa:5555`, and the bootloader cannot report the pad UUID.
Keep a copy of your image because the device offers no image read-back.

~~~bash
tools/flydigi-screen status
tools/flydigi-screen show photo.jpg
tools/flydigi-screen animate spin.gif
tools/flydigi-screen off
~~~

Encoding and preview require Pillow. Uploads take about 25 seconds per frame,
and the controller reboots after an upload. Keep animations short.

### CD2 charging dock

~~~bash
tools/flydigi-charger show
tools/flydigi-charger light pulse
tools/flydigi-charger light breath --colour ff0055 --brightness 80
tools/flydigi-charger lighting-sync on
tools/flydigi-charger list
~~~

Dock lighting effects are generated as frame data and uploaded; they are not a
single firmware mode byte. Uploads therefore take several seconds.

## Command reference

| Command | Purpose |
|---|---|
| `tools/apex5-setup` | Check and manage udev rules, user service, autostart, and desktop entry |
| `tools/fetch-configs` | Fetch the current upstream game list and optional configs/mods |
| `tools/flydigi-devices` | List, inspect, and nickname attached pads and docks |
| `tools/flydigi-mapping` | Profiles, backup/restore, remapping, macros, gyro mapping, single-slot reset, all-slot reset, and Switch-bank copy |
| `tools/flydigi-settings` | Read and write device settings |
| `tools/flydigi-screen` | Inspect the Apex 5 screen, convert and preview images, and upload content to a wired Apex 5 or an explicitly selected Apex 6 |
| `tools/flydigi-charger` | Read and configure the CD2 dock |
| `tools/flydigid` / `tools/flydigi-auto` | Per-game detection, route policy, and automatic application |
| `tools/flydigi-run` | Apex-specific Steam launch wrapper for vibration presets |
| `tools/flydigi-forza` | Forza Data Out telemetry route |
| `tools/flydigi-dsx` | DSX UDP listener |
| `tools/flydigi-monitor` | Game-memory route |
| `tools/flydigi-ds5` | Virtual DualSense over uhid |
| `tools/flydigi-ds5-usbip` | Virtual USB DualSense with optional haptic audio |
| `tools/flydigi-haptics` | Apex-specific bridge from a real DualSense audio sink to grip motors |
| `tools/flydigi-apex6` | Experimental Apex 6 settings, profile editing, backup/restore, local library, snapshots and grip-waveform playback |
| `tools/flydigi_cmd.py` | Ungated manual vendor-command bench tool; raw node selection only |

Developer generators, simulators, and hardware probes also live under `tools/`.
Their help text is the authoritative command reference; they are not part of
the normal setup path.

## Desktop application

Install PySide6 and Kirigami from the same distribution. Do not combine a PyPI
PySide6 wheel, which bundles its own Qt, with distribution Kirigami libraries.

Install the [desktop dependencies](#feature-specific-requirements) in
the environment where you want to run the GUI. From the checkout root,
run `python3 -m gui`. The same command works inside a Distrobox.
See [GUI setup](gui/README.md#runtime) for both workflows.

For example, on a Fedora KDE host or in a Fedora container, the desktop
packages are installed with

~~~bash
sudo dnf install python3-pyside6 kf6-kirigami kf6-kirigami-addons \
                 kf6-qqc2-desktop-style
~~~

For Apex 5, the application provides device selection, profiles, remapping, macros, sticks,
gyro, vibration, triggers, lighting, display, game routes, DualSense mode, dock
configuration, and system setup. Pages that require adaptive triggers or a
display are hidden on models without that capability.

### Vader 5 Pro

Use the desktop's packed profile backup to include the v3.2 macro store.
The CLI saves only the 840-byte profile. [Check receiver support](PROGRESS.md#vader-5-boundaries)
before making changes. Writes remain unverified.

The Vader 5 Pro has trigger motors instead of force triggers and has no display.
OpenFlydigi does not offer a trigger-motor editor or DualSense relay for this model.
[@zetlaska’s receiver measurements](https://github.com/mkaliaha/openflydigi/pull/3)
used controller firmware 7.1.4.4 and receiver firmware 0.4.6.7. Reading a profile
can activate that slot. A single-profile restore previously stalled during macro
transfer and still needs a hardware retest.

Development setup, QML architecture, type generation, and static checks are in
[gui/README.md](gui/README.md). The current `pyproject.toml` is PySide tooling
metadata, not a complete installable-package definition. Keep its explicit file list
in sync when adding or moving GUI modules and QML files.

## Experimental Apex 6 / Apex 6 Pro

The desktop and CLI support both models. Hardware checks cover the Pro over
USB and receiver on firmware 9.0.6.8, with additional receiver tests on 9.0.8.6.
Only pads that report `hapticGrip` qualify for linear grip playback. The app
distinguishes Apex 6, Apex 6 Pro and Pro Phantom Blade Zero. It refuses unknown
HID and motor-map layouts. [Hardware results and limits](docs/findings-apex6.md)

**Back up the active profile before editing.** On the tested Pro, an applied
mapping survived a slot change and a restart without an explicit save.
[Back up and restore](docs/apex6-cli.md#back-up-and-restore) ·
[CLI commands](#apex-6-command-line) · [Screen uploads](#apex-6-screen-uploads)

### Desktop profiles and settings

Use **Controller** to read the active profile, select one of four slots or
save the current slot. **Device** applies global settings immediately.
**Lighting** offers six effects and up to eight colours. Choose **Apply**
or **Apply and save**. Use **Apply / Save profile** for mappings and feedback.

In **Buttons**, assign up to five actions to a button in each of four layers
(Base and three Shift layers). Choose from seven press behaviors and set
long-press and double-press timing for the profile. Hold and toggle actions
can target existing Shift layers. Macro actions require a definition in the
same layer. Resetting a button clears any unrecognized actions on it.

### Sticks, triggers and feedback

Sticks and Triggers edit either side's exact 0–255 input/output endpoints and
zero, one or two interior points, with a preview of the stored curve. Stick
presets, circular range and axis inversion are supported. Response applies across
all layers; zone actions are edited separately in the base or three Shift layers.
Each trigger supports four travel zones; each stick supports eight direction/radius
zones and three direction modes. Zone outputs share the Buttons editor's typed
fields and existing layer/macro references. Unsupported response records or zones
remain preserved; clearing zones explicitly removes only the selected side/layer.
The response and zone controls are separate from trigger scenes on the same page.

Vibration controls paired grip enable/strength and each trigger's independent
rumble binding and strength, using five native levels. Grip strength selection
also enables the grips. Enabling trigger feedback replaces that trigger's scene;
changing strength alone keeps its mode. The Triggers page offers all 12 native
scenes, three travel levels and frequency levels for the four repeating scenes.
Selecting a scene clears its trigger-feedback strength curve. Returning from a
scene to Normal resets the selected trigger's response and Base-layer zones;
Shift-layer zones remain intact. A zero feedback curve is shown explicitly and
can be restored to level 1 without changing mode. Unknown non-restorable motor
settings remain read-only. These edits share **Apply / Save profile** with
mapping edits, including full prior-state checks, read-back and rollback.

### Macros

In **Macros**, create, copy or delete definitions by ID in each layer.
Choose one of four playback modes, set a repeat gap and add up to 32
press or release steps. Compatible profiles also support macro names. Steps can send gamepad, keyboard, mouse
or consumer buttons, trigger positions and stick movement. Edit delays and
outputs, add/remove or reorder steps, then choose **Update macro** to validate
the complete sequence. **Apply / Save profile** writes the updated profile.
Unfinished drafts survive page navigation and reconnect and block profile writes
until updated or discarded. Bind definitions on Buttons, Sticks or Triggers in
the same layer. Deleting a definition removes only its matching bindings in that
layer. Unsupported stored bodies remain readable and unchanged when renamed or
given a new repeat gap. **Record a macro** captures up to 30 seconds from the
selected controller. Press **Stop** to finish early. Buttons, D-pad directions
and trigger presses become an editable draft in the current layer. Choose
**Update macro**, then bind the macro and apply or save the profile.

### Profile library and reconnects

Before writing, the app checks the controller UUID, active slot and previously
read profile bytes. Reconnects retain unsent mapping, feedback
and lighting edits. Reload and slot selection ask before discarding pending edits or a macro draft.
Open **Apex 6 profile library** on Controller to back up the active slot under a local name
or restore a saved profile to the displayed controller and slot. The library is also
available from Devices while disconnected for import, export and removal.
Restores that change the slot create a recovery entry before writing.
On-device renaming, factory reset and Switch copying remain unavailable.
[Two-pad desktop tests](docs/findings-apex6.md#two-pad-desktop-acceptance)
cover selection, reconnects, slot changes and lighting on an Apex 5 and a Pro.

### Apex 6 Pro firmware 9.0.8.6

The pad’s advertised mapping protocol controls which features are available.
XMUL 1.10 adds **Gyro → Tilt to stick**, **Sticks → Stick to mouse** and
per-layer control of native stick and trigger output in action zones.
Saving the whole slot, even from Lighting, can convert an older mapping to
XMUL 1.10.
[See the firmware requirements and migration limits](docs/apex6-cli.md#xmul-110-mappings).

### Apex 6 command line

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

See the [Apex 6 CLI reference](docs/apex6-cli.md) for
[recovery copies](docs/apex6-cli.md#back-up-and-restore),
[button actions](docs/apex6-cli.md#button-actions-and-shift-layers),
[macros](docs/apex6-cli.md#macros), [XMUL 1.10 mappings](docs/apex6-cli.md#xmul-110-mappings),
[trigger scenes](docs/apex6-cli.md#vibration-and-trigger-scenes) and
[grip playback](docs/apex6-cli.md#grip-audio).

### Apex 6 haptics preview

The Go renderer converts a [recording](docs/xhaptics-engine.md#render-a-recording)
or a [live PipeWire game stream](docs/xhaptics-engine.md#preview-a-live-game)
into 1 kHz samples for the left and right grips. You can preview how holding
either trigger reduces grip intensity. The mixer and output routing matched
xHaptics 5.0.2.12 across 3,053 motor ticks, including changes in pressure and
controller activity. The preview writes samples to stdout. The separate
[experimental Fusion player](docs/xhaptics-engine.md#play-live-fusion)
streams to linear grips. Only the mock controller has exercised the full path.

### Apex 6 screen uploads

Select a wired controller and open **Screen**. Choose a picture or animation, adjust
its crop and timing, then choose **Send to the pad**. To restore a supplied stock
resource, choose **Choose stock file…**, preview it, then choose **Restore stock image**.
The CLI accepts the same inputs.

~~~bash
tools/flydigi-screen show picture.png --experimental-apex6 --device uid:YOUR_UUID
tools/flydigi-screen animate animation.gif --interval 100 --experimental-apex6 --device uid:YOUR_UUID
tools/flydigi-screen send default_screen_image_150.bin --restore-default --experimental-apex6 --device uid:YOUR_UUID
~~~

Connect by USB cable. This replaces the stored screen material; the current
image cannot be read back or automatically restored. Keep a copy of any custom
material you want to preserve. The Apex 6 route accepts 1–150 frames and frame
intervals of 1–2500 ms, rounded to the nearest 10 ms with a 10 ms minimum.
It checks identity and connection before switching the screen chip, binds the
bootloader to the selected USB port, and validates each erase/write reply.
After reset is acknowledged, leave the controller connected while it syncs.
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
Legacy Apex 5 commands refuse Apex 6 controllers. See [Apex 6 findings](docs/findings-apex6.md)
for input layouts, receiver timing, motor restoration limits and test fixtures.

## Tests

Run from the checkout root on Linux. The scripts use simulated devices.
Some have custom entry points, so unittest discovery alone misses checks.
Use a writable runtime directory and cache. Local sockets and a private
D-Bus session must be allowed. The host helper tests need PyGObject
(Gio and GLib), `dbus-daemon`, `busctl` and `systemd-analyze`. Run the
[Qt tests](gui/README.md#tests) where the desktop dependencies are installed.

On a fresh checkout, [fetch the game data](#fetch-game-data) first.

~~~bash
tools/fetch-configs
~~~

`test_daemon.py`, `test_games.py` and `test_prefs.py` require Flydigi's real
game list. The same command fetches rules for `test_forza.py`. If you set
`XDG_DATA_HOME`, use the same value for the download and the tests.

Run the backend scripts from the checkout root. The loop continues after
failures and returns a nonzero status if any script fails.

~~~bash
status=0
for t in tests/test_*.py; do
    case "$t" in
        tests/test_models.py|tests/test_qml.py|tests/test_shell.py|tests/test_apex6*_gui.py) continue ;;
    esac
    python3 "$t" || status=1
done
test "$status" -eq 0
~~~

Run the [Qt scripts](gui/README.md#tests) separately if they use a different
environment. If all dependencies are available together, omit the `case`
block to run every Python script. Check for skips. Qt scripts can exit
successfully when PySide6 is missing. Some monitor checks skip without
local research extracts in `work/monitor/`.

Run the offline audio tests separately with Go 1.24 or newer. The first run
downloads Gonum unless it is already cached. No vendor files are needed.

~~~bash
go -C xhaptics test -count=1 ./... && go -C xhaptics vet ./...
~~~

## Documentation

| Document | Contents |
|---|---|
| [Apex 6 CLI reference](docs/apex6-cli.md) | Native profiles, firmware limits, diagnostics and motor output |
| [GUI guide](gui/README.md) | Desktop setup, development and Qt tests |
| [AGENTS.md](AGENTS.md) | Contributor orientation, code boundaries and a mock desktop session |
| [xHaptics engine](docs/xhaptics-engine.md) | PipeWire capture, offline rendering, verification and remaining work |
| [PROGRESS.md](PROGRESS.md) | Current feature status, validation level, limitations, and roadmap |
| [PROTOCOL.md](PROTOCOL.md) | Wire protocol and hardware-verification results |
| [Apex 6 and Apex 6 Pro findings](docs/findings-apex6.md) | Firmware compatibility, profile formats, hardware tests and limitations |
| [docs/findings-profile-blob.md](docs/findings-profile-blob.md) | Profiles, mappings, sticks, gyro, trigger blocks, and macros |
| [docs/device-settings.md](docs/device-settings.md) | Device settings, battery, vibration bind, lighting config, and command inventory |
| [docs/findings-steam.md](docs/findings-steam.md) | Steam interaction, device takeover, and locking |
| [docs/findings-games.md](docs/findings-games.md) | Game detection, routes, and validation notes |
| [docs/findings-haptics.md](docs/findings-haptics.md) | Virtual DualSense, USB/IP, and haptic audio |
| [docs/findings-screen.md](docs/findings-screen.md) | Display upload paths, safeguards, and settings |
| [docs/findings-other-devices.md](docs/findings-other-devices.md) | Device codes, other Flydigi hardware, and dock findings |
| [docs/findings-desktop-app.md](docs/findings-desktop-app.md) | Apply/save behavior and desktop implementation findings |
| [docs/third-party-mods.md](docs/third-party-mods.md) | Unsupported third-party-mod route |

## Flydigi content not shipped by this repository

No decompiled source, extracted assemblies, game configs, mod binaries, or
Flydigi assets are tracked. The following paths are local and ignored:

- `gamelist.json`, `configs/`, and `mods/`, fetched on demand;
- `decompiled/`, `bundle/`, `asar/`, `bin/`,
  `installer-listing.txt`, and `work/`, produced during local protocol research.

These are not part of the public repository layout and are not required for
normal controller use, except for the fetched game data needed by game routes.

## Disclaimer

This is an independent project. It is **not affiliated with, authorized by, or
endorsed by Flydigi**. “Flydigi,” “Space Station,” and product names are used
only to identify interoperable hardware and software; their trademarks belong
to their respective owners.

The protocol was determined by reverse engineering for interoperability. Laws
vary by jurisdiction; check what applies where you are.

No Flydigi code, assembly, asset, game config, or mod binary is redistributed.
`tools/fetch-configs` contacts Flydigi's public API only when a user runs it and
stores the result locally.

The software is provided as-is, without warranty. Writing configuration or
factory data to a controller carries the ordinary risk of writing device flash.

## Licensing

Check each file’s SPDX header and [REUSE annotations](REUSE.toml) for its
license. The complete texts are in [LICENSES](LICENSES/). See the
[REUSE specification](https://reuse.software/) for the metadata format.

| Paths | License |
|---|---|
| `xhaptics/` source and most Python backend, tool and test files | MIT |
| `flydigi/factory_config.py`, `tools/gen-factory-config` and `tools/mapping_bean.py` | GPL-3.0-or-later |
| `gui/`, Qt-dependent tools/tests, QML tests, and `pyproject.toml` | GPL-3.0-or-later |
| `README.md`, `AGENTS.md`, `PROGRESS.md` and `docs/` | MIT |
| `PROTOCOL.md` | CC0-1.0 |
| `udev/` and `pipewire/` | CC0-1.0 |
| `tests/qml/four-frames.gif` and protocol fixtures listed in `REUSE.toml` | CC0-1.0 |
| Repository metadata listed in `REUSE.toml` | CC0-1.0 |

The GUI imports the backend. The backend stays independent of Qt.
`flydigi/mapping.py` imports the GPL-licensed factory profiles. See [LICENSE](LICENSE) for the
file inventory and [NOTICE](NOTICE) for third-party attribution.
