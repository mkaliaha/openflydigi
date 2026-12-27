# Installation and device selection

Start with the [quick start](../../README.md#quick-start). Source examples use paths relative to the checkout root.

[Run from source](from-source.md) · [Desktop application](#desktop-application) · [Device selectors](#select-a-device) · [Host helper](#host-helper)

## Fedora RPM

Use the binary RPM for your Fedora release and architecture. From its download
directory, run `sudo dnf install ./openflydigi-*.fc45.x86_64.rpm` with one version
present. On a later release, run the same command with the newer file. Check the
installed version with `rpm -q openflydigi`. Remove it with `sudo dnf remove openflydigi`.
Controller profiles and downloaded game data live in your home directory.

## openSUSE RPM

Download the x86_64 binary RPM for Leap 16.1 (`.lp161`) or Tumbleweed (`.tw`).
With one version in the download directory, run the command for your system.

~~~bash
# Leap 16.1
sudo zypper install ./openflydigi-*.lp161.x86_64.rpm
# Tumbleweed
sudo zypper install ./openflydigi-*.tw.x86_64.rpm
~~~

Zypper obtains dependencies from the standard distribution repositories. The local
RPM is unsigned, so Zypper may ask you to accept it for this transaction.
Install the newer RPM the same way to upgrade. Use `rpm -q openflydigi` to check
the version and `sudo zypper remove openflydigi` to uninstall.

## Debian and Ubuntu

The amd64 builds target **Debian 13 (trixie)** and **Ubuntu 26.04 LTS (resolute)**.
Use the package for your release. In the download directory, run the matching command
with one version of that file present:

~~~bash
# Debian 13
sudo apt install ./openflydigi_*+deb13_amd64.deb
# Ubuntu 26.04 LTS
sudo apt install ./openflydigi_*+ubuntu26.04_amd64.deb
~~~

APT resolves the dependencies from your distro (Ubuntu uses Universe). Install
the newer file to upgrade. Use `dpkg-query -W openflydigi` to see the installed
version and `sudo apt remove openflydigi` to uninstall.

## AppImage

Use the x86_64 AppImage on a glibc-based Linux desktop with FUSE. If your
system cannot mount AppImages, [run from a source checkout](from-source.md#get-the-checkout).

The build targets Debian 13’s glibc 2.41 and newer and uses the host’s
graphics drivers. Arch Linux is the cross-distro test target. An immutable
desktop can keep the file in the home directory. The image bundles Python,
PySide6, Qt, Kirigami, Pillow and the voice-enabled renderer.

1. Save the file in a permanent location, for example
   `~/Applications/OpenFlydigi.AppImage`. In file properties, allow execution
   and open it. From a terminal, `chmod +x ~/Applications/OpenFlydigi.AppImage`
   enables execution.
2. In **Devices**, check for the controller. If **Setup → Device access**
   requests rules, choose **Install (asks for your password)**, reconnect
   the device, and choose **Check again**. This uses the host’s Polkit agent,
   Python 3 and udev. On systems with managed device permissions, the same
   rules can be installed by the administrator.
3. In **Setup → Desktop → Menu entry**, choose **Add**. Moving or renaming
   the AppImage later requires adding the entry again from its new location.
4. For background features, use **Setup → Host helper → Install**.
   The helper uses the desktop’s systemd user session, D-Bus, `busctl`
   and host Python 3.9+ with PyGObject/Gio (`python-gobject` on Arch).
   The helper, game detector and renderer then run from
   `~/.local/lib/openflydigi/current` independently of the AppImage mount.
   Choose when to start detection under [Host helper](#host-helper).
   Live xHaptics capture uses the host’s `pw-dump` and `pw-record`.
   DualSense emulation uses the host kernel’s `vhci-hcd`.

For CLI commands, put the AppImage path in front of the command name.
For example, `~/Applications/OpenFlydigi.AppImage flydigi-devices list`.
Run it with `--help` for the bundled commands.

**Update.** Open **Setup → Desktop → Releases and changelog**. Close the app,
replace the file at the same path and allow execution again. Open the new
image and use **Host helper → Reinstall** if you previously installed the
per-user helper. The launcher continues to use the same path.

**Remove.** In Setup, remove the AppImage’s menu entry and optional per-user
helper. If no other installation needs the [local device rules](#removing-local-device-rules),
choose **Device access → Remove local rules…** before deleting the AppImage.
Profiles and downloads stay in your home directory.

## Using a packaged installation

Launch **OpenFlydigi** from the menu or run `openflydigi`. Reconnect devices
after installation to apply the udev rules. The package supplies the host helper
on demand and includes the xHaptics renderer with voice filtering. To enable
game detection now, turn on **Game detection** under **Setup → Host helper**.
Turn on **Detect games at app launch** for automatic detection. To launch the
app when you sign in, enable **Desktop → Start OpenFlydigi in the tray at login**.
For Apex 6, fetch the shared presets in **xHaptics → Downloads**.

For the CLI examples in these guides, omit `tools/` from installed commands.
Use `openflydigi-fetch-configs` for `tools/fetch-configs` and `xhaptics-render`
for `bin/xhaptics-render`. The package stores optional mod archives in
`$XDG_DATA_HOME/openflydigi/mods` (normally `~/.local/share/openflydigi/mods`).

**Moving from a checkout or AppImage.** Stop any active relay. In the old app’s **Setup**
page, turn off **Start OpenFlydigi in the tray at login** and remove any helper
or launcher you installed using **Host helper → Remove helper** and
**Desktop → Menu entry → Remove**. Close the app, then install the package.
Per-user files take precedence over packaged files. In the packaged app,
open **Setup**, re-enable desktop autostart if desired and
check for [local device rules](#updating-local-device-rules) that override the package.

**Updates.** Open **Setup → Desktop → Releases and changelog** to see published releases.
GitHub users can subscribe to release notifications using **Watch → Custom →
Releases** on the repository. Download a new package from the release page for each update. [OpenFlydigi releases](https://github.com/mkaliaha/openflydigi/releases)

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
  - the virtual DualSense input sub-devices.

If you can already read and write the vendor hidraw node, ordinary configuration
needs no additional rule. DualSense emulation uses separate virtual devices.
Screen uploads need access to the bootloader’s `/dev/ttyACM*` port. In the
source app, open **Setup → Device access**. If a check calls for udev rules,
choose **Install (asks for your password)**. Reconnect the controller or dock
and choose **Check again**. From the CLI, use `tools/apex5-setup install-rules`
on the host. Both paths use `pkexec` for administrator access when needed.
Native packages install the privileged helper as a system-owned file.
Checkouts and AppImages supply their own copy. Only approve operations from
a checkout or image you trust. No separate helper installation is required
for device access or DualSense attachment.

The rule file must sort before systemd's `73-seat-late.rules` so that `TAG+="uaccess"` is
acted on. The setup command also removes the obsolete
`99-flydigi-apex5.rules` and reloads udev.

### Removing local device rules

Rules installed from a checkout or AppImage apply to everyone on the host.
If other users or installations still need them, leave them in place.
If you are switching to an RPM or DEB, [use the packaged rules](#updating-local-device-rules)
to keep a backup.

To delete the local copy, choose **Setup → Device access → Remove local rules…**.
Check the filename, confirm removal and authenticate. From a terminal, run
`tools/apex5-setup remove-rules` from the checkout or
`~/Applications/OpenFlydigi.AppImage apex5-setup remove-rules` for the AppImage.

Setup removes only `/etc/udev/rules.d/72-flydigi-apex5.rules` when it matches
this installation’s file or the unmodified Beta 1–4 rules. It reloads udev
and leaves packaged rules in place. If no other rules provide access, Setup
will offer to install the rules again.

If the app is gone or the file is custom, review it first. To delete a copy
you no longer need, run `sudo rm -i -- /etc/udev/rules.d/72-flydigi-apex5.rules`.
Check any old `99-flydigi-apex5.rules` separately. Preserve intentional symlinks
and any local changes you need. Run `sudo udevadm control --reload` after
manual removal. Reconnect devices or reboot to clear old permissions.

### Updating local device rules

`flydigi-ds5` now uses USB/IP, including when grip audio and masking are off.
Stop any older relay before upgrading. Starting the relay as your user prompts through
Polkit. Existing `sudo` commands for the checkout and native packages still
work. Remove the retired debugging option `--stay-root` from any scripts.
Both `flydigi-ds5` and its alias `flydigi-ds5-usbip` need `vhci-hcd`. Update the desktop and host helper together. A Beta 4 tray
cannot list or stop relays through the updated helper.

Earlier OpenFlydigi rules granted the active user access to `/dev/uhid`.
Updating the app alone leaves copies in `/etc/udev/rules.d/` in place.
Check for `72-flydigi-apex5.rules` and the obsolete `99-flydigi-apex5.rules`
there. Save any local changes outside the rules directory before updating.

- **Checkout or AppImage** — Use **Setup → Device access → Install** in the
  updated app, or run `tools/apex5-setup install-rules` from the updated
  checkout on the host. This replaces the local `72-` file, removes the
  `99-` file and reloads the rules.
- **After switching to an RPM or DEB** — A local `72-` file takes precedence
  over `/usr/lib/udev/rules.d/72-flydigi-apex5.rules`, even if the two files
  match today. In the packaged app, choose **Setup → Device access → Use
  packaged rules** or run `apex5-setup use-packaged-rules`. After authentication,
  Setup moves an exact copy of the current or Beta 1–4 rules to a unique
  `.bak` file in the same directory, reloads udev and checks that the package
  now supplies the active file. Setup shows the backup path.

If Setup asks for manual review, check for custom edits, symlinks, obsolete
`99-` files and other overrides under `/run/udev/rules.d/` or
`/usr/local/lib/udev/rules.d/`. Keep intentional overrides. Move obsolete
copies outside the rules directories. If you maintain a custom copy, merge
your changes into the new rules and omit `KERNEL=="uhid", TAG+="uaccess"`.
Run `sudo udevadm control --reload` after manual edits.

Reboot to clear any access left on the existing device node. Other software
may grant its own access. Use **Setup → Check again** to check the installed rules.

### Optional packages

The native packages recommend the PipeWire capture tools and, where the distro
supplies it, ONNX Runtime. A normal install with recommendations enabled gives
you live xHaptics audio and speech filtering. A minimal install still runs the
desktop, CLI and host helper. Game profiles play without their speech filter
when the runtime is missing. To add a feature later, install the package below
with your usual software manager.

| Feature | Fedora 45 | openSUSE Leap 16.1 / Tumbleweed | Debian 13 / Ubuntu 26.04 |
|---|---|---|---|
| Live xHaptics audio capture | `pipewire-utils` | `pipewire-tools` | `pipewire-bin` |
| Speech filtering | `onnxruntime` | Included on Leap / `libonnxruntime1` on Tumbleweed | `libonnxruntime1.21` on Debian / `libonnxruntime1.23` on Ubuntu |
| CLI image conversion and preview | `python3-pillow` | `python3-Pillow` | `python3-pil` |
| Standalone `flydigi-haptics` audio bridge | `pulseaudio-utils` | `pulseaudio-utils` | `pulseaudio-utils` |

Pillow and PulseAudio tools are suggested for their respective CLI features.
The desktop's screen and dock image editors use Qt. If ONNX Runtime is missing,
the xHaptics page reports that speech filtering is unavailable and game profiles
continue without the filter. Without PipeWire tools, the audio stream picker
cannot list game audio. Horizon UDP uses the game's Data Out setting.

The AppImage includes Pillow and ONNX Runtime. Live audio and the standalone
bridge use the tools from the host running those features. For a checkout or
Distrobox, install each dependency where the corresponding command runs.

### Feature-specific requirements

| Feature | Additional requirements |
|---|---|
| Desktop application | RPM and DEB install the Qt dependencies. The AppImage bundles them. For a checkout, see [desktop dependencies](from-source.md#native-desktop-dependencies). |
| Host helper | A systemd user manager, session D-Bus, host Python with PyGObject (Gio and GLib), and `busctl` in the frontend environment |
| CLI image/GIF conversion and preview | Pillow |
| Macro recording and DualSense input | Read access to the selected controller’s physical gamepad event node (`/dev/input/event*`) |
| Memory-monitor game route | Run on the host with permission to read the game process. [Probe the game first](../development/game-detection.md#monitor-bring-up). |
| Virtual DualSense over USB/IP | The `vhci-hcd` kernel module and one authentication to attach the virtual USB device |
| Hide a physical pad during DualSense emulation | OpenFlydigi's bundled helper, started by the relay with desktop authentication or `sudo`. Works without InputPlumber. |
| [Optional xHaptics voice filtering](../development/xhaptics.md#voice-filtering) | Release builds include the voice-enabled renderer. See [optional packages](#optional-packages) for the runtime or [source build instructions](#build-the-renderer-from-a-checkout). |
| Standalone haptic-audio bridge | `parec` and `pactl` from pulseaudio-utils |
| [Apex 6 xHaptics renderer](#apex-6-xhaptics) | The RPM, DEB and AppImage include the renderer. Download shared presets in **xHaptics → Downloads**. Live game capture uses `pw-dump` and `pw-record`. |

Disable Steam Input for games that should use the virtual DualSense directly.

## Desktop application

With an RPM or DEB, launch **OpenFlydigi** from the application menu. With
an AppImage, open the executable image or its menu entry.

To run from a checkout, use the [native GUI dependency commands](from-source.md#native-desktop-dependencies)
or [create a Fedora Distrobox](from-source.md#immutable-desktops-and-distrobox).
The launch command in either environment is `python3 -m gui` from the checkout root.

For Apex 5, the application provides device selection, profiles, remapping, macros, sticks,
gyro, vibration, triggers, lighting, display, game routes, DualSense mode, dock
configuration, and system setup. Pages that require adaptive triggers or a
display are hidden on models without that capability.

In the source app, go to **Setup → Desktop → Menu entry** and choose **Add**.
**Runs** shows which checkout and, when applicable, which Distrobox the launcher
opens. After moving the checkout or switching environments, launch the app
there and add the entry again. The CLI equivalent in the same environment is
`tools/apex5-setup install-desktop`. The [host helper](#host-helper) has a separate
installation step.

### User settings and upgrades

The desktop, CLI and game detector use the same directories. If you set
`XDG_CONFIG_HOME`, `XDG_STATE_HOME` or `XDG_DATA_HOME`, each replaces the
corresponding base directory below.

| Default directory | Contents |
|---|---|
| `~/.config/openflydigi/` | Desktop preferences in `openflydigi.conf`, per-game choices in `games.json`, Apex 5 tuning in `apex5-triggers.json` and xHaptics settings in `xhaptics/` |
| `~/.local/state/openflydigi/` | DualSense relay logs and xHaptics diagnostics |
| `~/.local/share/openflydigi/` | Downloads, profile libraries and recovery files |

When upgrading from Beta 6 or earlier, stop game detection and quit the old
desktop before launching the new version. The old detector reads the previous
paths and can revert to defaults after the files move. For a checkout or
AppImage, [reinstall the host helper](#host-helper) before restarting detection.

On first use, OpenFlydigi moves its settings and relay logs from the sibling
`flydigi/` directories. If a file already exists under `openflydigi/`, that
file wins and the old copy stays in place. Unrelated files stay where they are.

## Select a device

In the desktop app, open **Devices** and select your controller or dock. Use
**Look again** to rescan. From the CLI, list the bus, then inspect one device in full.

~~~bash
tools/flydigi-devices list
tools/flydigi-devices show --device uid:1420
tools/flydigi-devices show --device Couch
~~~

`list` prints a stable key, node, display label, firmware, and battery state.
`show` prints the model, UID, selector and any reported address or nickname.
Use the full `uid:…` selector for Apex 6, Apex 6 Pro and Vader 5 Pro on
GPA6. Keep trailing zeros. Pass `--device` once. The registry does not
read or set nicknames on Apex 6 models.

The standard registry selector accepts a hidraw path, UID or UID prefix, MAC
address, or exact nickname. It is supported by the day-to-day multi-device
commands listed below.

- `flydigi-apex6`, `flydigi-vader5` and `flydigi-charger`
- `flydigi-ds5` and its alias `flydigi-ds5-usbip`
- `flydigi-dsx`, `flydigi-forza`, and `flydigi-monitor`
- `flydigi-mapping`, `flydigi-screen`, and `flydigi-settings`
- `flydigid`

`flydigi-haptics` and `flydigi-run` automatically choose the first available
Apex 5, including when a Vader sorts first. When several Apex 5 pads are
attached, these two commands use node order and have no `--device` option.

- `flydigi_cmd.py --device` accepts a raw hidraw path only.
- `hid_probe.py` accepts optional positional hidraw paths.
- Bench probes vary and some are ungated; use each tool's `--help` before
  attaching multiple pads.

### Which controller does the app use?

- **Desktop editor** remembers the last controller you explicitly chose in
  the sidebar or **Devices**, including Apex 6, Apex 6 Pro and GPA6 Vader.
  If that controller is absent at startup and only one compatible controller
  is attached, the app opens it for this session. Choosing it explicitly
  saves it for next time. Unplugging a controller during editing leaves the
  editor waiting for that controller to return. Docks have their own selection.
- **Devices → Game daemon controller** selects the Apex 5 used by monitor,
  Forza telemetry and DSX. Choose **Automatic** to use the first available
  Apex 5. Vibration presets apply to every compatible pad.
- **xHaptics → Auto on this controller** remembers the game and controller
  together. [Automatic playback](../development/xhaptics.md#automatic-playback)
  works independently of both selectors.
- **Setup** checks access to all detected controllers and docks. Use
  **Check again** after a connection change.

To exercise multi-device paths without hardware:

~~~bash
FLYDIGI_MOCK_BUS='pad=Desk,pad:f5=Couch,dock:1=Shelf' tools/flydigi-devices list
~~~

The short form adds simulated devices alongside any physical ones.
Use [a JSON mock bus with `hide_real`](../../AGENTS.md#mock-desktop) to hide
physical devices from enumeration. The CLI, daemon and app share this option.

## Apex 6 xHaptics

**RPM, DEB and AppImage.** Open **OpenFlydigi**, select the Apex 6 or Pro,
and choose **xHaptics → Downloads → Download shared presets**. The renderer
is included. To choose a game or enable Auto, see [playback setup](gaming.md#apex-6-xhaptics).
For audio capture and speech filtering, see [optional packages](#optional-packages).

**xHaptics → Audio** reports whether speech filtering is available.
If **Filter speech** is on but the log says `Speech filter off`, check
the renderer that started playback. Adjust the AppImage path as needed.

| How playback starts | Check speech support |
|---|---|
| RPM or DEB, manual or Auto | `xhaptics-render -check-voice` |
| AppImage, manual | `~/Applications/OpenFlydigi.AppImage xhaptics-render -check-voice` |
| Checkout, manual | `bin/xhaptics-render -check-voice` |
| AppImage or checkout, installed Auto service | `~/.local/lib/openflydigi/current/bin/xhaptics-render -check-voice` |

### Build the renderer from a checkout

For live playback on Fedora KDE, install the [desktop packages](#desktop-application)
and the following tools on the host. Skip `golang` if you already have Go 1.24
or newer on your PATH. Auto also needs `python3-gobject-base` for the host helper.

~~~bash
sudo dnf install make golang pipewire-utils python3-gobject-base
~~~

Choose one build from the checkout root. Both replace `bin/xhaptics-render`.

- **With [speech filtering](../development/xhaptics.md#voice-filtering)**,
  run `make -C xhaptics voice`. This requires a C compiler, curl, sha256sum
  and ONNX Runtime. If the runtime is outside the library search path,
  link its shared library as `bin/libonnxruntime.so.1`. Verify with
  `bin/xhaptics-render -check-voice`.
- **Without speech filtering**, run `make -C xhaptics`.

For audio playback, start some audio and check that
`bin/xhaptics-render -list` shows its PipeWire stream. Horizon UDP uses
the game's Data Out setting and the shared racing samples.

Restart manual playback to use the new binary. For the installed Auto
service, choose **Setup → Host helper → Reinstall** after a rebuild.
[Download the presets and try playback](gaming.md#apex-6-xhaptics).

## Host helper

For automatic game detection, open **Setup → Host helper**.

- **RPM or DEB.** The package installs the helper, renderer and user services
  together. Turn on **Game detection** to start watching now.
- **AppImage.** Choose **Install** to copy the bundled helper and renderer to
  your home directory. After replacing the image, choose **Reinstall** to update
  that copy. Then turn on **Game detection**.
- **Source or Distrobox checkout.** For Apex 6 Auto, [build the renderer in the
  checkout](#build-the-renderer-from-a-checkout) first. Choose **Install**, or
  **Reinstall** after a renderer, local speech library or daemon change. The
  checkout CLI equivalent is `tools/apex5-setup install-unit`.

**Detect games at app launch** starts the detector each time OpenFlydigi
launches, including a launch from desktop Autostart. It defaults to off.
Changing it leaves the current session alone.
[Game detection and per-game settings](gaming.md#optional-game-detection)

**Setup → Desktop → Start OpenFlydigi in the tray at login** adds OpenFlydigi
to your desktop's Autostart settings. It works without the host helper.
Enable both switches to start game detection and show the tray icon at login.
If the desktop has no tray after 30 seconds, the app opens its window.
After opening the window, **Keep OpenFlydigi in the system tray** controls
whether the icon stays and closing the window hides the app.

On the first launch after upgrading, OpenFlydigi moves the old **Detect
games at login** registration to desktop Autostart. Your **Detect games at
app launch** preference stays unchanged. If it was off, turn it on to
continue automatic detection at login.

To check audio capture, run the [installed renderer](#apex-6-xhaptics)
with `-list` while game audio is playing.

The desktop can start DualSense emulation directly from a checkout. When
D-Bus reports that the helper is missing, native and Distrobox sessions
can list and stop relays using local session records. This fallback needs
`busctl` and the session bus. Flatpak requires the helper for these actions.

The GUI and CLI share one helper per user. D-Bus activates
`openflydigi-host.service` on demand. The helper exits ten seconds after its
last request finishes. The separate `flydigid.service` watches
for games. `start` and `stop` control detection for this session. Run
`tools/apex5-setup enable` or `tools/apex5-setup disable` in the environment
where you run the GUI to add or remove the desktop Autostart entry.
After moving an AppImage or checkout, Setup flags the old login entry.
Turn the switch on again or run `enable` from the new location to update it.
If the desktop manages the entry, change it in the desktop’s Autostart settings.

```bash
tools/apex5-setup stop
tools/apex5-setup sessions
tools/apex5-setup stop-relay "uid:<full-controller-uuid>"
```

The CLI’s `sessions` and `stop-relay` commands cover USB relays.
Use the full selector printed by `sessions` in the last command. A relay gets
time to restore its controller and release its USB port. Other controllers
keep their sessions. Attaching a virtual USB device still uses the existing
authentication prompt.

Opening OpenFlydigi again from the applications menu brings the existing
window to the front at its previous size, even if it was minimized or
hidden in the tray.

By default, closing the window stops game detection and all your DualSense
sessions, including ones started from a terminal. Your login and app launch
preferences stay unchanged. If a service cannot stop, the window stays open
and shows the error. Finish any pending writes or authorization prompts
before trying again.

Turn on **Setup → Desktop → Keep OpenFlydigi in the system tray** to hide
the window instead. Hiding preserves drafts, game detection and emulation.
Click the icon to restore the window at its previous size. If your desktop
has no tray, closing the window still stops everything and quits.

The tray menu offers **Start game detection** or **Stop game detection** based
on the current service state. Both actions preserve your startup preferences
and leave DualSense sessions running. You can also stop DualSense emulation
for one controller or choose **Stop everything and quit**. With **Detect
games at app launch** on, the next launch starts detection again. Reopening
a hidden window leaves detection as you set it. If an action fails, the window
reopens with the details.

If the tray asks for a helper update, use **Setup → Host helper → Reinstall**
for a source installation.
