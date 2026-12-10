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

[Quick start](#quick-start) · [Desktop app](docs/guides/setup.md#desktop-application) ·
[Profile backups](docs/guides/controllers.md#common-workflows) · [DualSense setup](docs/guides/gaming.md#masking-the-physical-pad-for-games) ·
[CLI reference](docs/reference/commands.md#command-reference) · [Documentation](#documentation)

## Supported hardware

| Device | Linux support | What to expect |
|---|---|---|
| [Flydigi Apex 5](docs/guides/controllers.md#inspect-an-apex-5) | Hardware-tested | Profiles, lighting, vibration, adaptive triggers, [game integration](docs/guides/gaming.md#apex-5-per-game-routes) and [DualSense emulation](docs/guides/gaming.md#apex-5-virtual-dualsense). [Screen uploads](docs/guides/controllers.md#apex-5-display) require a USB cable. |
| [Flydigi Apex 6 Pro](docs/guides/apex6.md) | Experimental, tested over USB and receiver | Profile editing, macros, response curves, gyro, lighting, vibration, wired screen uploads and [USB DualSense emulation](docs/guides/gaming.md#apex-6-and-apex-6-pro-virtual-dualsense). Some settings and motor behavior still need testing. |
| [Flydigi Apex 6](docs/guides/apex6.md) | Experimental | Shares the Pro's configuration tools. Grip playback on the base model still needs hardware testing. |
| [Flydigi Vader 5 Pro](docs/guides/controllers.md#vader-5-pro) | Experimental on the 2.4 GHz receiver (`37d7:2401`) | Profiles, remapping, sticks, gyro, vibration, lighting, settings and macros. A contributor verified reads on one receiver. Writes still need hardware testing. |
| [Flydigi CD2 charging dock](docs/guides/controllers.md#cd2-charging-dock) | Hardware-tested | Configure dock settings and eight lighting effects, or sample images and GIFs onto 162 LEDs. Nickname writes are unverified. |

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

If you need [device permissions](docs/guides/setup.md#base-requirements), run
`tools/apex5-setup install-rules`. This step asks for administrator access.
Connect or reconnect your controller, receiver or dock, then run

~~~bash
tools/flydigi-devices list
~~~

Look for your device name and any reported firmware and battery level. If you have several
devices, [select one by its UID](docs/guides/setup.md#select-a-device).
Apex 5, Vader 5 Pro and CD2 also support nickname selection.

- **Desktop app** — Install the [Qt and Kirigami packages](docs/guides/setup.md#desktop-application)
  from your distribution, then run `python3 -m gui` from the checkout.
- **Command line** — [Read settings and back up a profile](docs/guides/controllers.md#common-workflows)
  before editing. On Apex 6 models, applied changes can persist without saving.
- **Automatic game detection** — [Fetch the game data](docs/guides/gaming.md#fetch-game-data)
  and [set up the background service](docs/guides/gaming.md#optional-apex-5-game-detection) for Apex 5 adaptive triggers.
- **Experimental xHaptics** — With Make and Go 1.24 or newer, run
  `make -C xhaptics` to build `bin/xhaptics-render`. Run `tools/fetch-configs --xhaptics`
  to [fetch the renderer presets](docs/development/xhaptics.md#fetch-renderer-presets) from Flydigi.
  For [voice filtering](docs/development/xhaptics.md#voice-filtering), build with `make -C xhaptics voice` instead.

## Documentation

Start with the [documentation index](docs/README.md) or go directly to a task.

| I want to… | Read |
|---|---|
| Run the desktop app or select a specific controller | [Installation and device selection](docs/guides/setup.md) |
| Save or restore a profile | [Apex 5](docs/guides/controllers.md#back-up-and-edit-an-apex-5-profile) · [Vader 5 Pro](docs/guides/controllers.md#vader-5-pro) · [Apex 6 and Pro](docs/reference/apex6-cli.md#back-up-and-restore) |
| Set up a game | [DualSense and game detection](docs/guides/gaming.md) |
| Check what works on my firmware | [Hardware validation and limitations](PROGRESS.md) |
| Implement a controller client | [Protocol families and packet layouts](PROTOCOL.md) |
| Contribute | [Architecture](docs/development/architecture.md) · [Tests](docs/development/testing.md) · [Working on OpenFlydigi](AGENTS.md) |

## Flydigi content not shipped by this repository

The project excludes decompiled source, extracted assemblies, game configs,
mod binaries and Flydigi artwork. See [NOTICE](NOTICE) for the provenance
of the factory profile data. The following paths are local and ignored:

- `gamelist.json` and `configs/` as checkout fallbacks. [Game downloads](docs/guides/gaming.md#fetch-game-data)
  normally go to `$XDG_DATA_HOME/openflydigi/` (default `~/.local/share/openflydigi/`).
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

`tools/fetch-configs` contacts Flydigi only when a user runs it and
stores the result locally.

The software is provided as-is, without warranty. Writing configuration or
factory data to a controller carries the ordinary risk of writing device flash.

## Licensing

Check each file’s SPDX header and [REUSE annotations](REUSE.toml) for its
license. The complete texts are in [LICENSES](LICENSES). See the
[REUSE specification](https://reuse.software/) for the metadata format.

| Paths | License |
|---|---|
| `xhaptics/` source and most Python backend, tool and test files | MIT |
| `flydigi/factory_config.py`, `tools/gen-factory-config` and `tools/mapping_bean.py` | GPL-3.0-or-later |
| `gui/`, Qt-dependent tools/tests, QML tests, and `pyproject.toml` | GPL-3.0-or-later |
| `README.md`, `AGENTS.md`, `PROGRESS.md`, docs index, guides, CLI reference and development docs | MIT |
| `PROTOCOL.md`, `docs/protocol/` and `docs/research/` | CC0-1.0 |
| `udev/` and `pipewire/` | CC0-1.0 |
| `tests/qml/four-frames.gif` and protocol fixtures listed in `REUSE.toml` | CC0-1.0 |
| Repository metadata listed in `REUSE.toml` | CC0-1.0 |

The GUI imports the backend. The backend stays independent of Qt.
`flydigi/mapping.py` imports the GPL-licensed factory profiles. See [LICENSE](LICENSE) for the
file inventory and [NOTICE](NOTICE) for third-party attribution.
