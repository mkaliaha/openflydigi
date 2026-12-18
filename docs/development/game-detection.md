# Game detection and adaptive-trigger routes

[Auto mode](#automatic-daemon) runs the Apex 5 and Apex 6 engines. The Apex 5 vibration
route affects every compatible pad. Monitor, telemetry and DSX each drive
one selected pad. [DualSense emulation](#dualsense-mode) is a separate,
per-pad option for Apex 5, Apex 6 and Apex 6 Pro. The [Apex 6 catalog](#apex-6-xhaptics-catalog)
describes Flydigi's data for the [audio renderer](xhaptics.md).

## Catalog downloads

The [shared downloader](../../flydigi/games.py) requests two views of
[Flydigi's game list](https://api.flydigi.com/pc/adapter_trigger/list).
The query and headers follow the [desktop and Engine clients](../research/apex6.md#evidence-and-versions).
OpenFlydigi's desktop app and CLI use the same files under `$XDG_DATA_HOME/openflydigi/`.

| Consumer | Query | `appVersion` | `language` | Cache |
|---|---|---|---|---|
| Adaptive triggers | `version=0` | `4.2.3.1` | `en` | `gamelist.json` |
| xHaptics | `version=5.0.2.12` | `5.0.2.12` | `en-US` | `xhaptics/5.0.2.12/catalog.json` |

On December 18, 2026 the desktop request returned 95 games and the Engine
request returned 81. Only 43 game IDs (`gid`) overlapped. Without `appVersion`,
both the bare URL and the Engine query returned the same desktop data,
with 39 enabled audio games. Sending the Engine version in `appVersion`
gave 76 enabled audio games and three Horizon telemetry packages.

Both replies include mod URLs and audio metadata. The desktop list enabled
`isMod` on 80 entries. The Engine list enabled it on none. On refresh the
downloader checks that distinction before replacing a cache. If Flydigi
changes these flags, recheck both requests. Existing files, including older
xHaptics lists fetched without headers, remain usable offline.

Both lists use primary executable names before aliases, ignoring case and
an optional `.exe` suffix. xHaptics resolves aliases across the full Engine
list before filtering games for Auto. This keeps one Uncharted game from
claiming the other's executable when only one has Auto enabled. CLI lookup,
stream selection and game exit checks use the same aliases.
Each xHaptics editor operation reads the catalog once and uses that snapshot
for profile edits, title selection and readback. The next operation picks
up a replacement catalog.

The [shared curl transport](../../flydigi/downloads.py) handles catalogs,
mod archives, xHaptics packages, shared presets and stock LCD images.
It accepts direct HTTPS responses from known Flydigi hosts and ignores
user curl configuration. Each timeout applies separately to connection
setup and sustained speeds below one byte per second. Transfers have no
overall deadline. Only the Space Station installer prefix uses a range
request and requires HTTP 206. All other downloads require HTTP 200.
Each catalog is limited to 4 MiB before and after gzip decoding. A successful
response must have status zero, a nonempty list and valid game metadata.
Each client checks its own routes or publications before an atomic file
replacement. A later archive failure leaves that archive's prior file intact.
The CLI prints the Flydigi download warning once per online command on
standard error. Reading cached files and importing an installer from disk
do not contact Flydigi.

## Route inventory

The Apex 5 game-list snapshot checked on August 23, 2026 contains 94 games.

| Route | Games | Mechanism |
|---|---:|---|
| `vibration` | 33 | Command 82 binds each pad's own rumble to its adaptive triggers. |
| `monitor` | 31 | `flydigi-monitor` reads game memory using a downloaded JSON config. |
| `telemetry` | 4 | `flydigi-forza` turns local Forza Data Out datagrams into effects. |
| `bespoke` | 11 | `flydigi-dsx` accepts DSX-compatible mod commands. |
| `unknown` | 15 | No daemon route. These are DualSense-aware entries with no Flydigi route. |

The list marks 23 titles as DualSense-aware. Enable the relay for each
participating pad before the game enumerates controllers. Compatible games
can use it even if they are absent from the list.

`tools/fetch-configs` refreshes `gamelist.json` from Flydigi before fetching
rules or archives. Counts and routes can change. [Game data lookup](../../flydigi/games.py)
checks `$XDG_DATA_HOME/openflydigi` (normally `~/.local/share/openflydigi`)
first, then the checkout for the requested file or directory.

Only Fallout 4 offers two routes in this snapshot, a bespoke mod and a
vibration preset. A stored route that is no longer offered by a
refreshed game list is ignored.

In the December 18 desktop list, Monster Hunter World was absent and
Onimusha and Phantom Blade Zero added vibration routes. All 93 returning
game IDs kept their routes. The list offered 30 monitor configs and four
telemetry downloads.

### Apex 6 xHaptics catalog

The December 10, 2026 [query without client headers](https://api.flydigi.com/pc/adapter_trigger/list?version=5.0.2.12)
returned 95 games. The comparisons below cover the 39 enabled audio games
in that snapshot. All 39 entries with `isRealtimeAudio=1` had two audio
packages. The remaining 56 had neither. The catalog also records process names,
platform IDs and supported integrations. Forza Horizon 4–6 had racing
telemetry and Phantom Blade Zero had native support.

All 78 archive SHA-256 hashes matched the catalog. Comparing parsed JSON
across the 39 games gave the following results.

| Catalog field | Contents | Differences across games |
|---|---|---|
| `profilePackagesV1` | One schema 3 `config.json` per game, revision 5 | Only `id` differed from the packaged default. |
| `profilePackages` | A StyleSpec manifest, five grip styles and two trigger styles | Only manifest `gameId` and `revision` varied. Each style matched its counterpart in every game. |

[OpenFlydigi's downloader](../../flydigi/xhaptics_games.py) uses the single-config
format for audio. The 5.0.2.12 executable explicitly retires the real-time
audio StyleSpec endpoint with HTTP 410. Its replacement selects HPSS and
Fusion modules separately for each motor pair. All 39 games enable Fusion
in both mixes. [Executable evidence and playback comparison](../research/xhaptics.md#release-evidence)

The renderer can process an unlisted game's audio with the same
[shared default](xhaptics.md#load-a-game-profile). The catalog does not
establish why Flydigi publishes identical settings separately.

For Horizon 4, 5 and 6 the `profilePackages` field has one
`racing-telemetry` backend. All three SHA-256 checks passed for revision
`2026082001`. The two profile files matched across titles. Flydigi uses
`balanced` as the default and `enhanced` as the custom base. The English
manifest labels are Popular mode and Advanced mode. None of the three games
has a dedicated audio package. Forza Motorsport had no xHaptics package.
See [Data Out setup](xhaptics.md#check-forza-horizon-data-out).

On November 30, 2026 the Flydigi production catalog returned 81 games for
both requested versions, 5.0.1.4 and 5.0.2.12. Only Phantom Blade Zero
carried `isNative=1`. Its entry had no downloadable profile or weapon
packets. The three Forza Horizon titles carried `isRacingTelemetry=1`.
The Helldivers 2 and Cyberpunk 2077 entries pointed to real-time audio
packages. All 81 entries had `isMod=0`, and Deathloop was absent.
The Helldivers 2 package matched the published SHA-256. Its default trigger
profile detects gunfire transients in the audio and maps audio envelopes
to motor frequencies.
[Versioned Flydigi catalog](https://api.flydigi.com/pc/adapter_trigger/list?version=5.0.2.12) · [Helldivers 2 package](https://api-web.cdn.flydigi.com/realtime-audio/3216/e4942364c6d740948cf6e22ecdec77cdbec0d5f09d451d329934ffde909bf9b4/helldivers2_3216_2026092002.zip)

## Automatic daemon

`tools/flydigid` supervises one foreground process per selected engine.
The Apex 5 engine owns its game list, preferences, process scanner, trigger
bindings and per-game helpers.

On Apex 5, [the Forza engine](../../flydigi/forza.py) evaluates the downloaded
rules only while `IsRaceOn` is set. The first menu packet after driving or
500 ms without a recognized packet resets both triggers to Normal once.
The engine cancels delayed effects and clears its previous packet and
per-side effect cache. The next drive starts with the same rule state as
a fresh listener. Unknown packet sizes do not extend the timeout.

The [Apex 6 engine](../../flydigi/auto_apex6.py) reads the [xHaptics Auto preferences](xhaptics.md#automatic-playback).
With no games enabled it skips process, device and audio scans. A failed
catalog reload retains the last readable list, while the engine still checks
current permissions and running processes on each poll. For audio it matches running
executables, including Proton command lines, to running PipeWire playback nodes by
process ID or executable name. A short targeted capture checks for audible audio.
A silent stream cannot start playback. During a quiet scene the current stream
stays selected unless another matching stream is audible.

For Horizon UDP on the Apex 6 and Apex 6 Pro, Auto starts the selected Balanced or Enhanced
listener when it finds the game executable. Driving telemetry starts motor
output. Menus and telemetry timeouts pause it. Game exit, disabling Auto
or stopping detection closes the listener. One listener owns UDP port 5300.

When an established capture ends and its PipeWire serial disappears, the
launcher stops motor output and checks the game process every 250 ms for up
to three seconds. This gives games time to close after tearing down audio.
Diagnostics reports **Stopped** if the game exits and **Failed** if it stays
running. A Proton wrapper alone does not count as the game. Capture errors
with the stream still present remain failures.

The detector keeps looking for a matching audible replacement on the same
controller UUID. If the launcher fails with its original stream still active,
it waits five seconds before retrying. This delay also applies to a launch
failure or an unexpected clean exit with the same source. An unavailable
audio probe leaves other controllers and an active UDP listener alone. Disabling Auto, exiting the game or
stopping detection releases the controller.

```bash
tools/flydigid [--engine apex5] [--engine apex6] [--interval SECONDS] [--reassert SECONDS] [--device SELECTOR]
```

To plug in another engine, add a named `Engine` to the registry. Its command
factory returns the argument vector for its executable, which starts in the
runtime root. Each engine loads its own catalog and configuration, chooses its
devices, and releases its helpers and devices on SIGTERM. Helpers stay in the
engine's process group. [Engine registry](../../flydigi/runtime/engines.py)

The [supervisor](../../flydigi/runtime/supervisor.py) cleans up the process
group and retries an exited engine independently after five seconds. On
shutdown it signals all engines and allows up to 15 seconds for cleanup.
A [test engine](../../tests/test_auto_sessions.py) exercises registration,
restart and per-controller ownership using a simulated clock.

All registered engines start by default. Repeat `--engine` to select a subset.
The following options belong to the Apex 5 engine.

| Option | Default | Meaning |
|---|---:|---|
| `--interval` | `1.0` | Process-scan interval in seconds. |
| `--reassert` | `0` | Periodically reapply a vibration preset while the pad is present. Zero disables it. |
| `--device` | saved primary pad, then first compatible Apex 5 | Pad used by single-pad monitor, telemetry, and bespoke routes. A selector may be a node path, UID or UID prefix, MAC address, or nickname. |

The explicit selector overrides `primary_pad` in the [preferences file](#automatic-mode-policy).
When neither selector is set, the engine tries pads in node order until one
passes the `adaptive_triggers` check on its open handle. The engine passes
the full verified UID to the helper, including for a nickname or path.
An unavailable or incompatible selection leaves Auto waiting for that pad. The vibration route ignores `--device` and applies command 82
independently to every compatible pad. Each controller then drives its
triggers from its own rumble signal.

The [Apex 5 engine](../../flydigi/auto_apex5.py) runs one active game at a time.

| Route | Action |
|---|---|
| `vibration` | Apply the preset; start no helper process. |
| `monitor` | Start `flydigi-monitor <config> --quiet [--device ...]`. |
| `telemetry` | Start `flydigi-forza --quiet [--device ...]`. |
| `bespoke` | Start `flydigi-dsx --quiet [--device ...]`. |

Helpers receive SIGINT when the game exits and are killed only after a
five-second grace period so they can reset the triggers. On game exit,
helper failure or shutdown with a pending reset, the engine
clears triggers on **all attached adaptive-trigger pads**, even after a
single-pad route. A partially acknowledged preset has the same cleanup
obligation. The engine attempts both sides on each eligible pad and
reports missing acknowledgements by side. Disconnected or unconfirmed
attempted controllers remain visible in the cleanup log. Whether command 81 in Normal
mode cancels a command 82 vibration bind on hardware is still unmeasured.

### Automatic-mode policy

Only vibration defaults to on. Other supported routes start a helper and
monitor also reads game memory. An unknown route has no helper. For games
with multiple routes, both the original tier and the selected route must
qualify for the default. An explicit toggle overrides it.

[Preferences](../../flydigi/prefs.py) are written atomically to
`$XDG_CONFIG_HOME/flydigi/games.json` (normally `~/.config/flydigi/games.json`).

The version-1 file contains a `games` object keyed by game-list ID and may also
contain `primary_pad`. Per-game entries contain optional `auto` and `route`
fields. Unknown fields are preserved.

The CLI accepts the following subcommands after `tools/flydigi-auto`.

```text
list [--on|--off]
on GAME
off GAME
reset GAME
route GAME ROUTE
```

`reset` clears the Auto and route overrides while preserving unknown fields.
The daemon notices an atomic preference-file replacement and resets its scan so
enabling Auto for an already running game takes effect on the next poll.
Disabling Auto during play stops the helper or preset on that poll, before
any more bindings or reassertions. A route change stops the old helper and
attempts cleanup before the new route starts. Changing only the primary pad
takes effect on the next single-pad route and leaves the running helper on
its original controller.

### Monitor configurations

Download the monitor configurations for the listed games from the checkout root.

```bash
tools/fetch-configs --monitor-configs
```

The engine looks for the first entry in the selected `configs/monitor/`
directory whose name begins with the singular `processGameName` plus a dot.
It strips a trailing `.exe` and ignores case. A missing match skips the
helper and logs the problem once until preferences reload.

The downloader and the local helpers use the same [XGameMonitor](../../flydigi/monitor.py)
and [Forza](../../flydigi/forza.py) rule parsers. For a monitor filter,
an omitted `vCondition.match_type` means `and`. Every item must match.
An explicit `or` requires one match. An unknown value fails validation
before a download can replace the existing config.

### Steam launch wrapper

`tools/flydigi-run "<game name>" -- %command%` is an immediate alternative to
process detection for vibration-tier games. It applies that game's command-82
preset, launches the command, and clears the triggers on exit. Other routes are
launched without a trigger configuration. DualSense mode is per pad.

The wrapper chooses the first available Apex 5 in node order and keeps its
handle through game exit. A controller that appears during play cannot
receive the original pad’s reset. With no compatible pad available, the
game launches without the preset.

### Helper restart policy

A helper that exits while its game remains active receives up to three restart
attempts after its initial start. Refusal occurs after the fourth death. A
helper that ran for at least 60 seconds is considered settled and receives a
fresh budget after its next failure. A later game launch also starts with a new
budget.

The monitor route waits for a process that has mapped the game executable before
starting. Its helper uses that mapping to find the game in memory.

## Process detection

All 94 entries provide at least one process name. The index claims singular
`processGameName` values first and adds plural aliases second, so a plural alias
cannot displace another title's authoritative executable name. This ordering
gives deterministic ownership to the overlapping Uncharted aliases and rejects
the unrelated aliases in OVERWATCH's plural list.

The Apex 5 engine checks the catalog file on each poll. A successful update
from **Games → Update list** or `tools/fetch-configs` rebuilds the index and
rescans processes, including PIDs seen before the update. A running process
that still matches the active game ID keeps its preset or helper. Removing
its last matching executable name ends the session. If the updated file is
unreadable or the index cannot be built, detection continues with the last
usable catalog.

Apex 5 Auto starts a preset or helper once a game process reaches confidence 1
or 2. The monitor helper requires confidence 2 to start. When the last game
process exits, Auto clears the active session on the next poll, even if a
Steam or Proton launcher is still running.

| Confidence | Evidence |
|---:|---|
| 2 | The process maps the named executable. |
| 1 | Its Linux process name (`comm`) matches the executable name or stem, allowing for the kernel's 15-byte truncation. |
| 0 | A command-line argument basename matches. |

The scanner rechecks matches below confidence 2 on each poll. This lets a
Wine process qualify when it adopts the game's name or maps its executable.
The [daemon integration tests](../../tests/test_auto_mode.py) cover preset
application, reset and relaunch while a wrapper stays alive, catalog updates
during detection, and all three helpers opening an Apex 5 on a mixed mock bus.

## Reconnection and reassertion

A vibration bind is live controller state and is lost when a pad leaves the USB
bus. The engine checks hidraw node metadata on each pass. Unchanged nodes
with acknowledged binds or incompatible models need no further HID queries.
A node recreated under the same name gets a fresh probe. Before applying or
clearing a bind, the engine claims the controller and reads its full UID.
It skips the pad if the UID is unavailable or if a UID or MAC observed during
discovery no longer matches. It tracks bindings by the verified UID even when
the receiver reports no MAC. Each newly connected or returning pad receives
the active bind independently. The daemon marks
a pad bound only after every configured side it attempted acknowledges command
82. It skips sides without vibration parameters. A pad with
no attempted sides is not marked bound. A no-ACK result remains unbound and is
retried on later polls.

A nonzero `--reassert` interval periodically reapplies the preset to every
compatible attached pad, including pads already marked bound. This counters
other software overwriting live controller state. A failed periodic reassertion
also leaves that pad eligible for the next ordinary poll.

Monitor, telemetry, and bespoke helpers have no internal pad-reconnect path. A
later write through a vanished controller handle makes a manually started helper
exit. When `flydigid` manages the helper, it clears the triggers and restarts the
helper subject to the restart policy above.

## DualSense mode

Enable the relay before starting the game and disable Steam Input for native
DualSense support. Apex 5 supports USB/IP and a HID-only uhid fallback. Both
Apex 6 models use USB/IP. The README has the manual commands and Steam launch
options for [Apex 5](../guides/gaming.md#apex-5-virtual-dualsense) and
[Apex 6 / Apex 6 Pro](../guides/gaming.md#apex-6-and-apex-6-pro-virtual-dualsense).

| Physical pad | Game and route | What was verified |
|---|---|---|
| Apex 5 | Deathloop, virtual DualSense | Native force-trigger playback. The USB/IP relay also played the game's grip audio. |
| Apex 5 | Death Stranding 2, Flydigi vibration bind | The pad used game rumble to drive its adaptive triggers through command 82. |
| Apex 6 Pro, firmware `9.0.8.6` | Deathloop, masked virtual USB DualSense | Independent presets kept the LT aim cue separate from RT feedback. The relay received raw travel and recovered six missed replies during the [observed session](../research/apex6.md#command-timing-and-live-results). |
| Apex 6 Pro, firmware `9.0.6.8` | Deathloop, virtual USB DualSense | The operator felt grip audio. The game sent feedback, weapon and vibration trigger blocks. The Pro received right-trigger waveform packets, and every recorded physical R2 release reached the virtual pad. The operator reported occasional double shots. |
| Apex 6 Pro, firmware `9.0.6.8` | Death Stranding 2, virtual USB DualSense | The operator felt vibration. Both USB actuator channels carried audio. The relay wrote 945 left and 968 right grip frames with signal during the observation. The active HID grip-rumble count stayed at zero. |
| Apex 6 Pro, firmware `9.0.6.8` | Forza Horizon 6 (build `26910878`), Steam Input through the virtual USB DualSense | The operator felt grip rumble. The relay counted 354 nonzero HID rumble reports and wrote 3,145 left and 2,043 right grip frames with signal. Grip audio playback was disabled. USB audio transfers and trigger effect reports both stayed at zero. |

A control test sent a one-second rumble pulse to each side of the virtual
Sony gamepad, left first. The operator felt vibration.
The relay counted two nonzero HID requests and 110 grip frames with signal per side.
The Forza run started with fresh counters.

The base Apex 6 rotary-grip path has automated coverage and still needs a
physical game test. [Deathloop trigger capture](apex6.md#deathloop-trigger-waveform-capture) · [Reading the relay counters](dualsense.md#reconnection-behavior-and-status-counters)

## Integration status

| Integration | Supported behavior or evidence | Required setup or limitation |
|---|---|---|
| Vibration bind | Automated for 33 entries. Compatible pads are tracked and rebound independently after reconnect. | Applies to every compatible attached pad. `--reassert` periodically refreshes live state that other software may overwrite. |
| Forza telemetry | 311-byte and 324-byte Data Out formats supported; four game entries use the same rule set. | Enable Data Out to `127.0.0.1:5300`. Other lengths require `--accept LEN:OFFSET`. |
| XGameMonitor | Dark Souls: Remastered is the validated configuration, using its downloaded config and Wine module base. | Requires permission to read game memory. Yama can restrict access even for the same user. Pointer chains are build-specific. |
| DSX listener | Accepts DSX-compatible local JSON commands. | Listener and external game mod are required; see [third-party mods](../reference/third-party-mods.md). |
| DualSense relay | Supports compatible games independently of the daemon catalog. See [game results by model](#dualsense-mode). | Start before the game and disable Steam Input for native DualSense support. |

### Monitor bring-up

Run `tools/fetch-configs --monitor-configs`, then start the game and check
its memory configuration in probe mode. This
example selects the downloaded Dark Souls Remastered file using the same
directory lookup as the engine. Probe mode opens no controller.

```bash
dir=$(python3 -c 'from flydigi.games import data_path; print(data_path("configs/monitor"))')
tools/flydigi-monitor --probe "$dir/DarkSoulsRemastered.default.json"
```

Use `--process NAME` if the executable name differs from the configuration.
Confirm that the values change during gameplay before removing `--probe`.
Use `--device SELECTOR` to choose the pad for live output.

The tool warns when `kernel.yama.ptrace_scope` is nonzero. A value of 0 or
`CAP_SYS_PTRACE` can permit access, subject to other host restrictions.

The parser accepts a UTF-8 BOM and trailing commas. Every pointer-chain hop is
read as eight bytes and the final result is truncated to `uint32`. The config's
declared type does not change that read size. Nonempty, nonzero `game_version`
entries are skipped. Game updates can invalidate offsets.

## Multi-controller behavior

- Vibration binds every adaptive-trigger pad independently.
- Monitor and telemetry data describe one player and drive one selected pad.
- DSX packets contain a controller-index field, but the listener ignores it and
  drives one selected pad.
- Each DualSense relay represents one physical pad. Haptic audio is also
  single-device per relay session.

**Devices → Game daemon controller** writes `primary_pad` for the Apex 5
engine’s next single-pad route. **Automatic** clears the setting. An explicit
`--device` takes precedence. The desktop picker stores its own last controller.
[xHaptics Auto](xhaptics.md#automatic-playback) reads enabled games by
controller UUID independently of either selection.

### Shared game preferences

The desktop and `flydigi-auto` update individual fields of
`$XDG_CONFIG_HOME/flydigi/games.json` under a sidecar lock. A game reset
clears its route and Auto override. Other fields, including unknown fields,
survive. A missing file uses the usual defaults. When an existing file
cannot be read or validated, Apex 5 Auto pauses and edits fail without
replacing the file. Check the reported error and repair or restore the
file. The daemon checks for a replacement on the next poll.
