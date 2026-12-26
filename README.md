# OpenFlydigi — Flydigi controller configuration for Linux

OpenFlydigi is an unofficial Linux alternative to Flydigi Space Station.
Use the desktop app or command-line tools to remap buttons, record macros,
adjust stick response and gyro controls, and back up controller profiles.

- **Apex 6 and Apex 6 Pro** (experimental) — **xHaptics** turns game audio
  and rumble into trigger vibration. On the Pro it also drives the linear
  grip motors. Forza Horizon 4, 5 and 6 can drive xHaptics from race telemetry.
  [Set up xHaptics](docs/guides/gaming.md#apex-6-xhaptics)

  Set up three Shift layers, assign different actions as you pull a trigger,
  and fine-tune stick and trigger response curves. On compatible firmware,
  you can also steer by tilting the controller or use a stick as a mouse.
- **Apex 5** — Tune ForceAdapt adaptive triggers and switch effects
  automatically when a game starts.

Both generations support custom screen images and GIFs over USB and can
emulate a DualSense in compatible games. The Apex 5 reproduces trigger
effects with resistance, while the Apex 6 models use vibration. The
**Apex 6 Pro** can also play the game's left and right haptic audio
channels through its linear grip motors.

[Quick start](#quick-start) · [Desktop app](docs/guides/setup.md#desktop-application) ·
[Profile backups](docs/guides/controllers.md#common-workflows) · [DualSense setup](docs/guides/gaming.md#masking-the-physical-pad-for-games) ·
[CLI reference](docs/reference/commands.md#command-reference) · [Documentation](#documentation)

## Supported hardware

| Device | Linux support | What to expect |
|---|---|---|
| [Flydigi Apex 5](docs/guides/controllers.md#inspect-an-apex-5) | Hardware-tested | Profiles, lighting, vibration, adaptive triggers, [game integration](docs/guides/gaming.md#apex-5-per-game-routes) and [DualSense emulation](docs/guides/gaming.md#apex-5-virtual-dualsense). [Screen uploads](docs/guides/controllers.md#apex-5-display) require a USB cable. |
| [Flydigi Apex 6 Pro](docs/guides/apex6.md) | Experimental, tested over USB and receiver | Profile editing, macros, response curves, gyro, lighting, vibration, wired screen uploads and [USB DualSense emulation](docs/guides/gaming.md#apex-6-and-apex-6-pro-virtual-dualsense). [xHaptics](docs/guides/gaming.md#apex-6-xhaptics) played game audio and rumble in Onimusha and Horizon 6 UDP telemetry through the triggers and linear grips. |
| [Flydigi Apex 6](docs/guides/apex6.md) | Experimental, software-tested | Shares the Pro's configuration tools. xHaptics sends waveforms to the triggers. The base model's triggers and ordinary rotary grip rumble still need [physical testing](PROGRESS.md#apex-6-game-audio-synthesis). |
| [Flydigi Vader 5 Pro](docs/guides/controllers.md#vader-5-pro) | Experimental, legacy 7.1.x.x | Receiver reads verified on 7.1.4.4. To include separate macro recordings, use the desktop or [`flydigi-mapping backup --packed`](docs/reference/commands.md#legacy-profiles). |
| [Flydigi Vader 5 Pro](docs/reference/vader5-cli.md) | Experimental, GPA6 7.2.2.8 | Four slots, editing, portable profiles and recovery tested in [firmware emulation](docs/research/vader5.md). See the wireless warning below. |
| [Flydigi CD2 charging dock](docs/guides/controllers.md#cd2-charging-dock) | Standard dock hardware-tested | Configure four switches and eight effects, sample pictures and GIFs onto 162 LEDs, or [restore stock lighting](docs/guides/controllers.md#restore-cd2-stock-lighting). Stock uploads have offline coverage only. Nickname writes are unverified. |

> [!WARNING]
> **Vader 5 Pro on GPA6 7.2.2.8** can have unstable 2.4 GHz input with
> [controller RF firmware 1.0.4.8](https://github.com/mkaliaha/openflydigi/issues/13#issuecomment-7683838797).
> A held button can briefly register as released and pressed again.
> Try a USB cable. The [wired test in #13](https://github.com/mkaliaha/openflydigi/issues/13#issuecomment-7683096150)
> showed no malformed reports of this kind.

New editions of Apex 5, Apex 6, Vader 5 Pro and the CD2 dock can use the
[family driver](docs/research/devices.md#discovery-and-write-guards) before
their retail names are listed. OpenFlydigi checks USB identity and protocol,
then shows the family and reported DeviceType. Compatible profiles transfer
between editions of the same controller. Apex [factory screen downloads](docs/guides/screen.md#restore-the-apex-5-stock-animation)
require a verified file for the selected edition.

Other Flydigi devices may appear in the device list. Standard configuration
commands refuse unsupported models. Some developer tools can send raw commands
without checking the model. See [validation results and known limits](PROGRESS.md).

## Quick start

Choose your native package below, use the [AppImage](#appimage) on a recent
x86_64 desktop with FUSE, or [start from source](#from-source).

### Fedora 45 KDE

With the Fedora 45 binary RPM downloaded, run the following command in its directory.

~~~bash
sudo dnf install ./openflydigi-*.fc45.x86_64.rpm
~~~

Open **OpenFlydigi** from the application menu. Reconnect your controller and
open **Devices** to check that it appears. The package includes the desktop,
CLI, device rules, host helper and voice-enabled xHaptics renderer. Game data
downloads and automatic game detection are opt-in. See the [package guide](docs/guides/setup.md#fedora-rpm)
for upgrades and migration from a checkout. To make a local RPM from this branch,
run `packaging/fedora/build-rpm dist` with Podman installed.

### openSUSE Leap 16.1 and Tumbleweed

Download the x86_64 RPM for your system. Run the matching command in its directory.

~~~bash
# Leap 16.1
sudo zypper install ./openflydigi-*.lp161.x86_64.rpm
# Tumbleweed
sudo zypper install ./openflydigi-*.tw.x86_64.rpm
~~~

Open **OpenFlydigi** from the menu and reconnect the controller.
[Package setup and upgrades](docs/guides/setup.md#opensuse-rpm)

### Debian 13 and Ubuntu 26.04 LTS

Download the amd64 `.deb` for your release from [GitHub Releases](https://github.com/mkaliaha/openflydigi/releases).
Choose the file containing `+deb13` for Debian 13 or `+ubuntu26.04` for Ubuntu
26.04 LTS. In the directory containing the chosen file, run:

~~~bash
sudo apt install ./openflydigi_*_amd64.deb
~~~

Open **OpenFlydigi** from the menu and reconnect the controller. To upgrade,
install the newer file the same way. [Package setup](docs/guides/setup.md#debian-and-ubuntu) ·
[Build and test locally with Podman](docs/development/distribution.md#debian-and-ubuntu)

### AppImage

OpenFlydigi supports AppImage launches through FUSE. If your system cannot
mount AppImages, [run from a source checkout](docs/guides/from-source.md#get-the-checkout).

Download the x86_64 AppImage from [GitHub Releases](https://github.com/mkaliaha/openflydigi/releases)
and save it somewhere permanent, such as
`~/Applications/OpenFlydigi.AppImage`. In your file manager’s properties,
allow execution and open the file. Open **Devices** to find your controller.
**Setup** lets you add the menu entry, install device rules and set up optional
game detection. The image includes Python, Qt, Kirigami and the xHaptics renderer.
[Host requirements, updates and removal](docs/guides/setup.md#appimage)

### From source

The core CLI needs Linux with hidraw and Python 3.9 or newer. For a tagged
version, download **Source code (tar.gz)** from [GitHub Releases](https://github.com/mkaliaha/openflydigi/releases)
and extract it. For development or an exact commit, clone the repository.

~~~bash
git clone https://github.com/mkaliaha/openflydigi.git ~/openflydigi
cd ~/openflydigi
~~~

For the desktop, install the matching Qt and Kirigami packages and run
`python3 -m gui` in the checkout. On an immutable desktop, you can run the
same checkout in a Fedora Distrobox. [Exact commit](docs/guides/from-source.md#get-the-checkout) ·
[Immutable desktops](docs/guides/from-source.md#immutable-desktops-and-distrobox) ·
[GUI dependencies by distro](docs/guides/from-source.md#native-desktop-dependencies)

Once the desktop opens, connect your controller and open **Devices**. **Setup**
lets you check device access, add a menu entry, and enable optional game
detection. CLI users can list controllers with `tools/flydigi-devices list`.
[First launch](docs/guides/from-source.md#first-launch) · [Optional features, updates and removal](docs/guides/from-source.md#optional-features-updates-and-removal)

[Read settings and back up a profile](docs/guides/controllers.md#common-workflows)
before editing. On Apex 6 models, applied changes can persist without saving.

## Documentation

Start with the [documentation index](docs/README.md) or go directly to a task.

| I want to… | Read |
|---|---|
| Run the desktop app or select a specific controller | [Installation and device selection](docs/guides/setup.md) |
| Save or restore a profile | [Apex 5](docs/guides/controllers.md#back-up-and-edit-an-apex-5-profile) · [Vader 5 Pro](docs/guides/controllers.md#vader-5-pro) · [Apex 6 and Pro](docs/reference/apex6-cli.md#back-up-and-restore) |
| Set up a game | [Apex 5 game routes](docs/guides/gaming.md#apex-5-per-game-routes) · [Apex 6 xHaptics and Horizon UDP](docs/guides/gaming.md#apex-6-xhaptics) · [DualSense](docs/guides/gaming.md#masking-the-physical-pad-for-games) |
| Check what works on my firmware | [Hardware validation and limitations](PROGRESS.md) |
| Implement a controller client | [Protocol families and packet layouts](PROTOCOL.md) |
| Contribute | [Architecture](docs/development/architecture.md) · [Tests](docs/development/testing.md) · [Working on OpenFlydigi](AGENTS.md) |

## Flydigi content not shipped by this repository

The project excludes decompiled source, extracted assemblies, game configs,
mod binaries and Flydigi artwork. See [NOTICE](NOTICE) for the provenance
of the factory profile data. The following paths are local and ignored:

- `gamelist.json` and `configs/` as checkout fallbacks. [Game downloads](docs/guides/gaming.md#fetch-game-data)
  normally go to `$XDG_DATA_HOME/openflydigi/` (default `~/.local/share/openflydigi/`).
- [Stock screen animations](docs/guides/screen.md#restore-the-apex-5-stock-animation)
  downloaded from Flydigi on request go to `$XDG_DATA_HOME/openflydigi/screen/`.
- [Stock CD2 lighting](docs/guides/controllers.md#restore-cd2-stock-lighting)
  downloads go to `$XDG_DATA_HOME/openflydigi/dock/cd2/` on request.
- `mods/` for optional mod archives downloaded into the checkout.
- `decompiled/`, `bundle/`, `asar/`, `bin/SpaceStationService.exe`,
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

To download game catalogs, presets or configs from Flydigi, use the desktop
download controls or `tools/fetch-configs`. All online downloads, including
stock screen and dock animations, use the host's `curl` command. Cached files and
local imports work offline without curl.

The software is provided as-is, without warranty. Writing configuration or
factory data to a controller carries the ordinary risk of writing device flash.

## Licensing

Check each file’s SPDX header and [REUSE annotations](REUSE.toml) for its
license. The complete texts are in [LICENSES](LICENSES). See the
[REUSE specification](https://reuse.software/) for the metadata format.

| Paths | License |
|---|---|
| `xhaptics/` source and most Python backend, tool and test files | MIT |
| `.github/workflows/`, `debian/`, CI runners and dependency setup under `ci/`, and most of `packaging/` (including `packaging/test-stage`) | MIT |
| `flydigi/factory_config.py`, `tools/gen-factory-config` and `tools/mapping_bean.py` | GPL-3.0-or-later |
| `gui/`, `pyproject.toml`, `tools/generate-qmltypes`, Qt test scripts under `tests/` and QML test sources | GPL-3.0-or-later |
| `ci/check-qt.py` and `packaging/appimage/desktop.py` | GPL-3.0-or-later |
| `README.md`, `AGENTS.md`, `PROGRESS.md`, docs index, guides, CLI reference and development docs | MIT |
| `PROTOCOL.md`, `docs/protocol/` and `docs/research/` | CC0-1.0 |
| `udev/` and `pipewire/` | CC0-1.0 |
| `tests/qml/four-frames.gif` and the protocol, synthetic game catalog and Forza fixtures listed in `REUSE.toml` | CC0-1.0 |
| Repository metadata listed in `REUSE.toml`, including `packaging/onnxruntime/SHA256SUMS` | CC0-1.0 |

The GUI imports the backend. The backend stays independent of Qt.
The desktop and mapping CLI supply GPL-licensed factory profiles for single-slot
resets. See [LICENSE](LICENSE) for the file inventory and [NOTICE](NOTICE)
for third-party attribution.
