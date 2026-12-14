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
On GPA6 7.2.2.8, DeviceType 130, use [`tools/flydigi-vader5`](vader5-cli.md)
for active-slot configuration and restorable backups. Use
`tools/flydigi-devices vader5-snapshot FILE --device SELECTOR` to save a
private, read-only snapshot of the active slot. Choose a new file.
The Apex 6 CLI and backup format do not support Vader 5 Pro.

See the [migration notes](../development/architecture-changes.md) for updated
legacy selector and remap checks and the effects of reading a slot.

For scripts using `flydigi-settings`, check the exit code even if the
controller reported settings on stdout. An unconfirmed write returns 1.
Invalid arguments such as `sleep 61` return 2. Use `sleep never` or a value
from 0 to 60 minutes. After lost readback, check `show` before deciding
whether to send another command.

`flydigi-screen` power and status bar switches and `flydigi-charger`
switches also return 1 on an unconfirmed readback. Check the exit code
of `flydigi-mapping` for unreadable slots in `list` and unconfirmed
`apply`, `--save`, `reset`, `reset-all` or `to-switch`. For legacy profiles,
see [selection, Save and Switch copy](../guides/controllers.md#back-up-and-edit-an-apex-5-profile).

| Command | Purpose |
|---|---|
| `tools/apex5-setup` | Check and manage udev rules, user service, autostart, and desktop entry |
| `tools/fetch-configs` | Fetch the current upstream game list and optional configs/mods |
| `tools/flydigi-devices` | List and inspect devices. Export active Vader GPA6 diagnostics. Set nicknames on Apex 5, legacy Vader 5 Pro and CD2. |
| [`tools/flydigi-vader5`](vader5-cli.md) | Experimental Vader GPA6 settings, slot selection, portable profiles, backups, preview, Apply, Save and restore. |
| `tools/flydigi-mapping` | Profiles, backup/restore, remapping, macros, gyro mapping, single-slot reset, all-slot reset, and Switch-bank copy |
| `tools/flydigi-settings` | Read and write device settings |
| `tools/flydigi-screen` | Inspect the Apex 5 screen, convert and preview images, and upload content to a wired Apex 5 or an explicitly selected Apex 6 |
| `tools/flydigi-charger` | Read and configure the CD2 dock |
| `tools/flydigid` / `tools/flydigi-auto` | Per-game detection, route policy, and automatic application |
| `tools/flydigi-run` | Apex-specific Steam launch wrapper for vibration presets |
| `tools/flydigi-forza` | [Apex 5 Forza Data Out](../guides/gaming.md#apex-5-per-game-routes) for adaptive triggers |
| `tools/flydigi-dsx` | DSX UDP listener |
| `tools/flydigi-monitor` | Game-memory route |
| `tools/flydigi-ds5` | Virtual DualSense over uhid |
| `tools/flydigi-ds5-usbip` | Virtual USB DualSense with optional haptic audio |
| `tools/flydigi-haptics` | Apex-specific bridge from a real DualSense audio sink to grip motors |
| `tools/flydigi-apex6` | Experimental Apex 6 settings, profile editing, backup/restore, local library, snapshots and waveform playback. Use [`forza-play`](../development/xhaptics.md#preview-and-test-horizon-playback) for Apex 6 Horizon UDP. |
| `tools/xhaptics-profiles` | [Manage local Apex 6 audio mixes](../development/xhaptics.md#save-and-restore-settings), per-game overrides and named profiles |
| `tools/flydigi_cmd.py` | Ungated manual vendor-command bench tool; raw node selection only |

Developer generators, simulators, and hardware probes also live under `tools/`.
Their help text is the authoritative command reference; they are not part of
the normal setup path.
