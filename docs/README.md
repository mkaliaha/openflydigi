# OpenFlydigi documentation

[Quick start](../README.md#quick-start) · [Hardware support](../PROGRESS.md#hardware-support) · [Known limitations](../PROGRESS.md#known-limitations) · [Protocol overview](../PROTOCOL.md)

## Guides

| What are you trying to do? | Start here |
|---|---|
| Install the desktop app or choose among several devices | [Setup and permissions](guides/setup.md) |
| Run an exact commit, use an immutable desktop or install on another distro | [Run from source](guides/from-source.md) |
| Inspect, back up or restore an Apex 5 | [Controller workflows](guides/controllers.md#back-up-and-edit-an-apex-5-profile) |
| Compare Apex 6, Apex 6 Pro and Vader 5 Pro | [Desktop controls and backup differences](guides/controllers.md#apex-6-and-vader-5-pro-in-the-desktop-app) |
| Check Vader 5 Pro firmware support or back up macros | [Firmware, receiver and backup limits](guides/controllers.md#vader-5-pro) |
| Edit an Apex 6 or Pro profile | [Desktop editors and profile library](guides/apex6.md) · [CLI recovery](reference/apex6-cli.md#back-up-and-restore) |
| Play Apex 6 xHaptics from game audio, rumble or Forza Horizon telemetry | [Set up xHaptics](guides/setup.md#apex-6-xhaptics) · [Play manually or enable Auto](guides/gaming.md#apex-6-xhaptics) |
| Set up adaptive triggers or a virtual DualSense | [Gaming](guides/gaming.md) · [Duplicate controllers](guides/gaming.md#masking-the-physical-pad-for-games) · [Missing feedback](development/dualsense.md#reconnection-behavior-and-status-counters) |
| Upload a screen image or recover an interrupted upload | [Apex 5](guides/screen.md) · [Apex 6 and Pro](guides/apex6.md#apex-6-screen-uploads) |
| Configure the CD2 dock | [Lighting and settings](guides/controllers.md#cd2-charging-dock) |

## Reference

- [Command directory](reference/commands.md) · [Vader 5 Pro GPA6 CLI](reference/vader5-cli.md) · [Apex 6 CLI](reference/apex6-cli.md)
- [NewXInput transport and dock commands](../PROTOCOL.md), [profile layout and macros](protocol/profiles.md), [device settings and lighting](protocol/settings.md)
- [GPA6 configuration, XMUL and LGHT](protocol/gpa6.md) · [Apex 6 screen uploads](protocol/screen.md) · [Motor waveforms and trigger presets](protocol/waveforms.md)
- [Third-party game mods and compatibility warnings](reference/third-party-mods.md)

## Development

| Task | Start here |
|---|---|
| Trace a command from the CLI or desktop to a device | [Architecture](development/architecture.md) · [Controller families](development/controller-families.md) |
| Work on the desktop | [Qt and QML](../gui/README.md) · [Desktop save behavior](development/desktop.md) · [Mock desktop](../AGENTS.md#mock-desktop) |
| Work on Apex 6 or Vader GPA6 profiles | [GPA6 editors](development/gpa6-desktop.md) · [GPA6 transactions](development/gpa6-session.md) · [Apex 6 integration](development/apex6.md) |
| Trace live game feedback | [Game detection and routes](development/game-detection.md) · [DualSense and USB/IP](development/dualsense.md) · [xHaptics rendering and playback](development/xhaptics.md) |
| Try an Orange Pi PC 2 as a USB gamepad adapter | [Temporary DualSense and receiver modes](development/orangepi-usb.md) |
| Verify a change | [Test suites](development/testing.md) · [Local firmware acceptance](development/testing.md#local-firmware-acceptance) |
| Install or release packages | [Host helper API](development/architecture.md#host-helper-api) · [Linux packaging and releases](development/distribution.md) |

## Research

- [Apex 5 DualSense trigger translation and motor replay](research/apex5-triggers.md)
- [Apex 6 firmware and physical measurements](research/apex6.md)
- [Vader 5 Pro GPA6 firmware replay and web Space Station comparison](research/vader5.md)
- [Device identification, capabilities and CD2 measurements](research/devices.md)
- [Steam, SDL and controller handover](research/steam.md)
- [xHaptics reference builds and signal processing](research/xhaptics.md)
- [Forza Horizon 4–6 effect audit, replay results and coverage limits](research/horizon-effects.md)

## Maintaining these pages

Keep user procedures in guides, command syntax in reference pages and wire
formats in protocol pages. Record the model, firmware, connection and method
alongside measurements. Update [project status](../PROGRESS.md) when coverage
changes. Link to that evidence from implementation notes and state any
side effects before commands that change a device.

The [license inventory](../LICENSE) covers each directory. Keep third-party
text and source code out of CC0 pages. Describe the behavior in your own words
and link to the source.
