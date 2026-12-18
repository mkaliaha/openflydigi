# Third-party game mods

OpenFlydigi implements the local [DSX listener](#listener-reference).
External mods are unsupported. The project does not bundle, install or
maintain them. Review the [security warning](#security-and-compatibility-warning)
before downloading any archive. See [game routes](../development/game-detection.md)
and [protocol details](../../PROTOCOL.md) §4.

## Inventory

The August 23, 2026 snapshot contains 94 games, 46 with a mod download URL.

| Implementation | Games |
|---|---:|
| XGameMonitor config | 31 |
| Forza telemetry helper | 4 |
| Third-party/bespoke mod | 11 |

The 11 bespoke entries use five frameworks.

| Framework | Games |
|---|---|
| REFramework/Lua | Monste Hunter Rise, Devil May Cry 5, Resident Evil 2, Resident Evil 3, Resident Evil 7 Biohazard |
| ScriptHookV | Grand Theft Auto V |
| F4SE | Fallout 4 |
| Bannerlord native module | Mount & Blade II Bannerlord |
| Standalone F1 telemetry process | F1® 23, F1® 24, F1® 25 |

Names are reproduced from Flydigi's list, including `Monste Hunter Rise`.
Fallout 4 is the only bespoke entry that also offers a vibration-preset route.

## Security and compatibility warning

Most in-game mods inject code into the game process. The REFramework and GTA V
packages use a `dinput8.dll` proxy. Fallout 4 loads through F4SE. Such loaders
can break after game updates, require Proton-specific setup, and conflict with
anti-cheat software. The GTA V archive from the verified snapshot expects
BattlEye to be disabled.

Do not install an archive without reviewing its origin and contents. Do not
disable anti-cheat or use injected mods in protected online play. The project
does not verify the current safety or compatibility of externally hosted
archives.

The Bannerlord module and standalone F1 processes do not use the same DLL-proxy
injection path, but they remain third-party executables.

## DSX messages

Eight mods run inside their game and send DSX-style JSON datagrams to
`127.0.0.1:7878`. The three F1 helpers read their own game's telemetry and emit
the same protocol from a sidecar process.

The observed parameter order is controller index, side, opcode 19, effect
mode and up to five effect bytes. The [parser](../../flydigi/dsx.py) requires
at least four parameters. It ignores the controller index and opcode, checks
that side is 1 (left) or 2 (right), and validates the mode and every supplied
effect value as exact bytes (0–255). Integers, numeric strings and integral
JSON floats work. Booleans, fractional values and nonnumeric strings fail.
The instruction `type` accepts integers, integer strings or names such as
`TriggerUpdate`. It rejects JSON floats.

The table shows common mode values. The listener passes the mode byte
through. The [desktop labels](../../flydigi/effects.py) for modes 2 and 3
follow the physical effect, so they differ from the enum names.

| DSX mode | Project mode | Desktop label |
|---:|---|---|
| 0 | `MODE_NORMAL` | General |
| 1 | `MODE_RACE` | Racing |
| 2 | `MODE_SNIPER` | Recoil |
| 3 | `MODE_RECOIL` | Sniper |

The listener sends command 81 per changed side and normalizes the parameter
block to five bytes. Identical consecutive effects are suppressed.

The Lua clients send deltas rather than complete state. An unchanged side may
be omitted or represented by instruction type 0, and no datagram is sent when
neither side changes. Socket silence while a held effect remains active is
therefore normal.

Only trigger-update instructions are supported. Lightbar and other DSX
instruction types are ignored without decoding their parameters.

## Listener reference

Start the listener before or with the game:

```bash
tools/flydigi-dsx [--device SELECTOR]
```

The selected device must advertise adaptive triggers and must be accessible to
the current user. A selector may be a node path, UID or UID prefix, MAC address,
or nickname.

| Option | Behavior |
|---|---|
| `--device SELECTOR` | Select the adaptive-trigger pad to drive. |
| `--port PORT` | Listen on a different loopback UDP port. Default: 7878. |
| `--quiet` | Suppress per-effect lines. |
| `--dump` | Decode datagrams without opening or writing a controller. |
| `--forward PORT` | Forward raw datagrams to another loopback UDP port. |

The CLI binds only to `127.0.0.1`.
Proton games on the same host can reach it, while a VM or another host cannot
without an external relay.

If no packet arrives within 45 seconds, the listener prints one reminder to
check that the game-side mod is installed and targets the selected port. Ctrl+C
clears both trigger effects before exit.

### Dump and forwarding limitation

`--dump` logs each packet without invoking the forwarding handler. Therefore,
`--dump --forward PORT` reports the forwarding destination but sends no
datagrams. Use forwarding without `--dump`, or capture the destination listener
separately.

`tools/flydigid` starts `flydigi-dsx --quiet` for a bespoke route and passes its
primary pad through `--device` when one is configured. Bespoke Auto mode defaults to off and
must be enabled explicitly.

## Testing

The parser and listener can be tested without a controller or game:

```bash
python3 tests/test_dsx.py
```

The suite covers numeric and named instruction types, mixed numeric parameter
representations, rejection of booleans and fractional values, ignored
instructions, repeat suppression, and command-81 payload construction.

## Download utility

Flydigi's public game-list response provides the archive URLs. Fetch a fresh
snapshot instead of relying on a URL copied into documentation:

```bash
tools/fetch-configs --all-mods
```

Before any network request, the command warns about unverified third-party
executables. Type **yes** to continue. Pressing Enter or Ctrl+C at the
prompt cancels the entire command, including any requested config updates.

After confirmation, the command refreshes the game list and Forza rules, then downloads all
listed mod archives to the checkout’s ignored `mods/` directory. Packaged
builds use the shared game data directory. Each filename contains the
game ID and English title.

```text
<three-digit-id>_<normalized-English-name>.zip
```

Spaces and slashes become underscores and the full base name is truncated to
48 characters before `.zip` is appended. The command skips existing files
recognized as ZIPs. It retries empty or unrecognized files and reports a
nonzero exit status if a download fails.

The [archive reader](../../flydigi/game_mods.py) accepts known paths on
`api-web.cdn.flydigi.com` and `tencent-android.cdn.flydigi.com`. It upgrades
older HTTP links on the first host to HTTPS and refuses redirects. The limits
are 32 MiB per download, 1,024 entries and 128 MiB of declared expanded data.
The desktop list supplies no trusted archive hash. A ZIP check cannot verify
the software inside. OpenFlydigi never runs it.

Use `tools/fetch-configs --monitor-configs` to extract XGameMonitor JSON files
to `configs/monitor/` under the [game data directory](../development/game-detection.md#route-inventory).
This option keeps only one JSON file matching the game's process per archive.
Both monitor and Forza configs must fit within 4 MiB. Before replacing
existing rules, the downloader checks timing, filters and trigger parameters
as well as monitor offsets and Forza trigger sides.
Combining `--monitor-configs` and `--all-mods` uses each download for both
the config and the saved ZIP.
