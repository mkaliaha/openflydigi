# Installation and device selection

Start with the [quick start](../../README.md#quick-start). Run all commands from the checkout root.

[Desktop application](#desktop-application) · [Device selectors](#select-a-device) · [Host helper](#host-helper)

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
| Macro recording and DualSense input | Read access to the selected controller’s physical gamepad event node (`/dev/input/event*`) |
| Memory-monitor game route | Run on the host with permission to read the game process. [Probe the game first](../development/game-detection.md#monitor-bring-up). |
| Apex 5 legacy DualSense via `tools/flydigi-ds5` (CLI only) | Read and write access to `/dev/uhid` |
| Virtual DualSense with USB audio/haptics | The `vhci-hcd` kernel module and one authentication to attach the virtual USB device |
| Hide a physical pad during DualSense emulation | OpenFlydigi's bundled helper, started by the relay with desktop authentication or `sudo`. Works without InputPlumber. |
| [Optional xHaptics voice filtering](../development/xhaptics.md#voice-filtering) | Build with `make -C xhaptics voice` using a C compiler, curl and sha256sum. Filtering loads ONNX Runtime 1.22 or newer. |
| Standalone haptic-audio bridge | `parec` and `pactl` from pulseaudio-utils |
| [Experimental xHaptics renderer](../development/xhaptics.md#build-the-renderer) | Make and Go 1.24 or newer to build with `make -C xhaptics`. [Fetch the presets](../development/xhaptics.md#fetch-renderer-presets) with `tools/fetch-configs --xhaptics`. Live game capture also uses `pw-dump` and `pw-record`. |

Disable Steam Input for games that should use the virtual DualSense directly.

The current desktop runs from a checkout, either on the host or inside Distrobox.

## Desktop application

Install PySide6 and Kirigami from the same distribution. Do not combine a PyPI
PySide6 wheel, which bundles its own Qt, with distribution Kirigami libraries.

Install the [desktop dependencies](#feature-specific-requirements) in
the environment where you want to run the GUI. From the checkout root,
run `python3 -m gui`. The same command works inside a Distrobox.
See [GUI setup](../../gui/README.md#runtime) for both workflows.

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

To add the desktop app to your application menu, run
`tools/apex5-setup install-desktop`.

Run this command where you run the GUI. It creates a menu entry pointing to
the checkout. Reinstall it if you move the checkout or switch between a
native and a container launch. The [host helper](#host-helper) has a separate
installation step.

## Select a device

List the bus, then inspect one device in full:

~~~bash
tools/flydigi-devices list
tools/flydigi-devices show --device uid:1420
tools/flydigi-devices show --device Couch
~~~

`list` prints a stable key, node, display label, firmware, and battery state.
`show` prints the model, UID, selector and any reported address or nickname.
Use the full `uid:…` selector for Apex 6 and Apex 6 Pro. The registry does
not read or set nicknames on those models.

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
Use [a JSON mock bus with `hide_real`](../../AGENTS.md#mock-desktop) to hide
physical devices from enumeration. The CLI, daemon and app share this option.

## Apex 6 xHaptics

For live playback on Fedora KDE, install the [desktop packages](#desktop-application)
and the following tools on the host. Skip `golang` if you already have Go 1.24
or newer on your PATH. Auto also needs `python3-gobject-base` for the host helper.

~~~bash
sudo dnf install make golang pipewire-utils python3-gobject-base
~~~

From the checkout root, build the renderer.

~~~bash
make -C xhaptics
~~~

For audio playback, start some audio and check that
`bin/xhaptics-render -list` shows its PipeWire stream. Horizon UDP uses
the game's Data Out setting and the shared racing samples.

For [speech filtering](../development/xhaptics.md#voice-filtering), use
`make -C xhaptics voice` in place of the first command. Both builds write
the same file. If you use a local ONNX Runtime, link its shared library as
`bin/libonnxruntime.so.1` and run `bin/xhaptics-render -check-voice`.

Next, [download the presets and try playback](gaming.md#apex-6-xhaptics).
Manual playback uses the checkout. Auto runs the copy installed by the
[host helper](#host-helper).

## Host helper

The desktop can start DualSense emulation directly from a checkout. When
D-Bus reports that the helper is missing, native and Distrobox sessions
can list and stop relays using local session records. This fallback needs
`busctl` and the session bus. Flatpak requires the helper for these actions.

To manage the game detection service, install the helper from
**Setup → Host helper → Install** or run this command from the checkout root.

~~~bash
tools/apex5-setup install-unit
~~~

This copies the helper, detector and driver tools to `~/.local/lib/openflydigi/`
and registers the user services and D-Bus activation on the host.
For Apex 6 Auto, [build the renderer](../development/xhaptics.md#build-the-renderer)
before installing. The installer copies `bin/xhaptics-render` and an adjacent
`bin/libonnxruntime.so.1` when present. Use **Reinstall** after changing the
renderer, local speech library or daemon code. To verify the installed copy,
play some audio and run

~~~bash
~/.local/lib/openflydigi/current/bin/xhaptics-render -list
# Voice build only
~/.local/lib/openflydigi/current/bin/xhaptics-render -check-voice
~~~

Then [start game detection](gaming.md#optional-game-detection).

The GUI and CLI share one helper per user. D-Bus activates
`openflydigi-host.service` on demand. The separate `flydigid.service` watches
for games. `start` and `stop` control detection for this session. `enable` and
`disable` set the login preference. Reinstalling preserves that preference.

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

In the desktop app, turn on **Setup → Desktop → Keep OpenFlydigi in the system
tray** to hide the window when you close it. Click the icon to reopen it. The
tray menu can stop game auto mode, stop DualSense emulation for one controller,
or stop everything and quit. It covers both USB and legacy HID-only relays.
If a stop fails, the window reopens with the details so you can retry. These
actions preserve your game detection preference for the next login.

If the tray asks for a helper update, use **Setup → Host helper → Reinstall**
for a source installation.
