# Command reference

Examples use checkout paths. With an RPM or DEB, run installed commands by name,
such as `flydigi-devices list`. With the AppImage, use
`~/Applications/OpenFlydigi.AppImage flydigi-devices list`. The released name
of `tools/fetch-configs` is `openflydigi-fetch-configs`. For source installs,
run examples from the checkout root. Check [device selection](../guides/setup.md#select-a-device)
before using multiple pads. Run the AppImage with `--help` for its public
commands. The host helper starts through D-Bus. For examples see [Apex 5 and Vader](../guides/controllers.md),
[Apex 6 and Pro](apex6-cli.md), [game integration](../guides/gaming.md) and
[CD2](../guides/controllers.md#cd2-charging-dock).

For [Vader 5 Pro](../guides/controllers.md#vader-5-pro), check the main
firmware with `tools/flydigi-devices list`. The legacy commands require 7.1.x.x.
On GPA6 7.2.2.8, use [`tools/flydigi-vader5`](vader5-cli.md)
for active-slot configuration and restorable backups. Use
`tools/flydigi-devices vader5-snapshot FILE --device SELECTOR` to save a
private, read-only snapshot of the active slot. Choose a new file.
The Apex 6 CLI and backup format do not support Vader 5 Pro.

## Commands

| Command | Purpose |
|---|---|
| `tools/apex5-setup` | Check and manage udev rules, user service, autostart, and desktop entry |
| `tools/fetch-configs` | Fetch the current upstream game list and optional configs/mods |
| `tools/flydigi-devices` | List and inspect devices. Export active Vader GPA6 diagnostics. Set nicknames on Apex 5, legacy Vader 5 Pro and CD2. |
| [`tools/flydigi-vader5`](vader5-cli.md) | Experimental Vader GPA6 settings, profile editing, vibration test, backup and restore, local library and snapshots. |
| [`tools/flydigi-mapping`](#legacy-profiles) | Legacy profiles, backup and restore, remapping, macros, gyro mapping, slot resets and Switch-bank copy |
| `tools/flydigi-settings` | Read and write device settings |
| `tools/flydigi-screen` | Inspect the Apex 5 screen, convert and preview images, and upload content to a wired Apex 5 or an explicitly selected Apex 6 |
| `tools/flydigi-charger` | Read and configure the CD2 dock. [Fetch, check and send stock animations](../guides/controllers.md#restore-cd2-stock-lighting). |
| `tools/flydigid` / `tools/flydigi-auto` | Per-game detection, route policy, and automatic application |
| `tools/flydigi-run` | Apex-specific Steam launch wrapper for vibration presets |
| `tools/flydigi-forza` | [Apex 5 Forza Data Out](../guides/gaming.md#apex-5-per-game-routes) for adaptive triggers |
| `tools/flydigi-dsx` | DSX UDP listener |
| `tools/flydigi-monitor` | Game-memory route |
| `tools/flydigi-ds5` | [Virtual DualSense over USB/IP](../development/dualsense.md#usbip-options) with optional haptic audio. Requires `vhci-hcd` and authorization to attach. |
| `tools/flydigi-ds5-usbip` | Alias for `tools/flydigi-ds5` with the same options and checks. |
| `tools/flydigi-haptics` | Apex-specific bridge from a real DualSense audio sink to grip motors |
| `tools/flydigi-apex6` | Experimental Apex 6 settings, profile editing, backup/restore, local library, snapshots and waveform playback. Use [`forza-play`](../development/xhaptics.md#preview-and-test-horizon-playback) for Apex 6 Horizon UDP. |
| `tools/xhaptics-profiles` | [Manage local Apex 6 audio mixes](../development/xhaptics.md#save-and-restore-settings), per-game overrides and named profiles |
| `tools/flydigi_cmd.py` | Ungated manual vendor-command bench tool; raw node selection only |

Developer generators, simulators and hardware probes also live under `tools/`.
Check each tool's help before use. Some probes open the first available pad.

## Legacy profiles

**Reading a slot can activate it and discard unsaved changes.** On Apex 5 and
legacy Vader 5 Pro, `flydigi-mapping` verifies the controller identity before
selecting a slot. It checks the model's button names and macro syntax first.
Checking the live layout and remaining macro space requires a profile read.
Browsing tries to restore the previous selection. See [selection, Save and
Switch copy](../guides/controllers.md#back-up-and-edit-an-apex-5-profile).

| What the file contains | Back up slot 0 | Restore behavior |
|---|---|---|
| Profile with any inline macros | `flydigi-mapping backup 0 profile.bin` | The CLI keeps any separate recordings on the destination. Imported bindings can refer to missing recordings. |
| Profile and separate macro store | `flydigi-mapping backup 0 packed.bin --packed` | Restoring the packed file replaces the slot's entire macro store. Review the prompt or explicitly approve replacement with `--replace-macros`. |

## Exit status for scripts

Check the exit status even when a command prints a reply. After an
unconfirmed write, inspect the controller before issuing the command again.

| Command | Result |
|---|---|
| `flydigi-settings` | An unconfirmed write returns 1. Invalid arguments return 2. Sleep accepts `never` or 0–60 minutes, with 0 disabling the timeout. |
| `flydigi-screen` and `flydigi-charger` | Power, status bar, dock switches and dock lighting return 1 for unconfirmed readback. Dock lighting readback covers the header only. Interrupting a dock upload returns 130. Send the entire animation again to replace partial frames. |
| `flydigi-mapping` | An unreadable slot in `list` or an unconfirmed Apply, Save, reset or Switch copy returns 1. Check both the source and destination of an interrupted copy. |
| `flydigi-apex6` | Interrupting a configuration command returns 130. The controller may already have received Save. |
| `flydigi-apex6` and `flydigi-vader5` | [`factory-reset`](../guides/controllers.md#gpa6-factory-reset) returns 0 after acknowledgement and stable readback of a changed configuration on profile 1. Cancellation or an unverified outcome returns 1. Never retry automatically. |
