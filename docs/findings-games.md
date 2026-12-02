# Game detection and adaptive-trigger routes

The daemon route inventory covers the Apex 5 game list. DualSense emulation
is a separate route available to compatible games on Apex 5, Apex 6 and
Apex 6 Pro. [Results by model](#dualsense-mode)

## Route inventory

The Apex 5 game-list snapshot checked on August 23, 2026 contains 94 games.

| Route | Games | Mechanism |
|---|---:|---|
| `vibration` | 33 | Command 82 binds each pad's own rumble to its adaptive triggers. |
| `monitor` | 31 | `flydigi-monitor` reads game memory using a downloaded JSON config. |
| `telemetry` | 4 | `flydigi-forza` turns local Forza Data Out datagrams into effects. |
| `bespoke` | 11 | `flydigi-dsx` accepts DSX-compatible mod commands. |
| `unknown` | 15 | No daemon route. These are DualSense-aware entries with no Flydigi route. |

The list also marks 23 titles as DualSense-aware. Enable DualSense mode for each participating pad before the game enumerates
controllers. It works with compatible titles whether or not
they appear in Flydigi's list.

`gamelist.json` is a gitignored snapshot fetched from Flydigi's public game-list
endpoint. `tools/fetch-configs` refreshes it before downloading configs or mod
archives, so counts and route availability may change with a later snapshot.

In this snapshot, only Fallout 4 exposes more than one daemon route: its bespoke
mod and a vibration preset. A stored route that is no longer offered by a
refreshed game list is ignored.

### Apex 6 xHaptics catalog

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
bindings and per-game helpers. It is the only engine currently registered.

```bash
tools/flydigid [--engine apex5] [--interval SECONDS] [--reassert SECONDS] [--device SELECTOR]
```

To plug in another engine, add a named `Engine` to the registry. Its command
factory returns the argument vector for its executable, which starts in the
runtime root. Each engine loads its own catalog and configuration, chooses its
devices, and releases its helpers and devices on SIGTERM. Helpers stay in the
engine's process group. [Engine registry](../flydigi/auto_engines.py)

The supervisor retries an exited engine independently after five seconds.
On shutdown it signals all engines and allows up to 15 seconds for cleanup.

All registered engines start by default. Repeat `--engine` to select a subset.
The following options belong to the Apex 5 engine.

| Option | Default | Meaning |
|---|---:|---|
| `--interval` | `1.0` | Process-scan interval in seconds. |
| `--reassert` | `0` | Periodically reapply a vibration preset while the pad is present. Zero disables it. |
| `--device` | saved primary pad, then first matching pad | Pad used by single-pad monitor, telemetry, and bespoke routes. A selector may be a node path, UID or UID prefix, MAC address, or nickname. |

The explicit selector overrides the daemon's saved primary pad.
The saved selector is stored as top-level `primary_pad` in
`$XDG_CONFIG_HOME/flydigi/games.json`, normally
`~/.config/flydigi/games.json`.

Monitor, telemetry, and bespoke helpers require the selected pad to advertise
`adaptive_triggers`; selection alone does not authorize a helper to drive an
incompatible pad. The vibration route applies the same capability gate to each
attached pad independently.

The vibration route deliberately ignores `--device`: command 82 is pad-local
and needs no host-side session, so the daemon writes it to every attached pad
that advertises `adaptive_triggers`. Other routes hold and update one pad for
the game session.

For a detected game, the daemon performs the following action:

| Route | Action |
|---|---|
| `vibration` | Apply the preset; start no helper process. |
| `monitor` | Start `flydigi-monitor <config> --quiet [--device ...]`. |
| `telemetry` | Start `flydigi-forza --quiet [--device ...]`. |
| `bespoke` | Start `flydigi-dsx --quiet [--device ...]`. |

Helpers receive SIGINT when the game exits and are killed only after a
five-second grace period so they can reset the triggers. The daemon also clears
triggers after a helper dies and on its own shutdown.

### Automatic-mode policy

Auto mode defaults to on only for the `vibration` route. Monitor, telemetry,
bespoke, and unknown routes default to off because they start a process or read
another process's memory. For a multi-route game, both its original tier and
selected route must permit the default; changing a route never silently enables
automatic execution. An explicit user toggle overrides the default.

Preferences are stored atomically in:

```text
$XDG_CONFIG_HOME/flydigi/games.json
```

The version-1 file contains a `games` object keyed by game-list ID and may also
contain `primary_pad`. Per-game entries contain optional `auto` and `route`
fields. Unknown fields are preserved.

Manage the same settings without the GUI through `tools/flydigi-auto`:

```text
list [--on|--off]
on GAME
off GAME
reset GAME
route GAME ROUTE
```

`reset` removes the whole game entry, including both auto and route overrides.
The daemon notices an atomic preference-file replacement and resets its scan so
enabling Auto for an already running game takes effect on the next poll.

### Monitor configurations

The 31 monitor configs are downloaded rather than committed:

```bash
tools/fetch-configs --monitor-configs
```

The daemon matches the singular executable name against the first file in
`configs/monitor/` beginning with `<process-name>.`. If no config is available,
the route is not started and the daemon logs the problem once.

### Steam launch wrapper

`tools/flydigi-run "<game name>" -- %command%` is an immediate alternative to
process detection for vibration-tier games. It applies that game's command-82
preset, launches the command, and clears the triggers on exit. Other routes are
launched without a trigger configuration; DualSense mode remains a separate
system switch.

The wrapper is intended for an adaptive-trigger Apex-class pad but has no
`--device` selector. It opens the first new-protocol Flydigi controller and
checks `adaptive_triggers` only afterward. If a non-adaptive-trigger model is
found first, it launches the game without the preset even when a compatible
Apex is also attached. It also cannot select between multiple Apex pads. There
is no selected-pad form of this wrapper; disconnect non-target pads when its
choice matters. The daemon is not a single-pad substitute for this route,
because daemon-managed vibration deliberately applies to every compatible pad.

### Helper restart policy

A helper that exits while its game remains active receives up to three restart
attempts after its initial start. Refusal occurs after the fourth death. A
helper that ran for at least 60 seconds is considered settled and receives a
fresh budget after its next failure. A later game launch also starts with a new
budget.

The monitor route waits for a process that has mapped the game executable before
starting. Its helper performs its own process lookup and would otherwise exit
during the launcher phase. Telemetry and bespoke routes may start from any
matching process because they do not require a game PID.

## Process detection

All 94 entries provide at least one process name. The index claims singular
`processGameName` values first and adds plural aliases second, so a plural alias
cannot displace another title's authoritative executable name. This ordering
gives deterministic ownership to the overlapping Uncharted aliases and rejects
the unrelated aliases in OVERWATCH's plural list.

A game remains active while any matching process in its Proton wrapper chain
remains alive. Candidates are ranked as:

| Confidence | Evidence |
|---:|---|
| 2 | The process maps the named executable. |
| 1 | Its truncated `comm` value matches the name. |
| 0 | A command-line argument basename matches. |

Low-confidence processes are reconsidered on each poll because a Wine process
may map the executable after it first appears.

### False-positive safety limitation

The daemon may act on a confidence-0 name. It indexes the basename of every
command-line argument, including very short executable aliases. Vibration is
automatic by default, so an unrelated argument named like one of these aliases
can write command 82 to every adaptive-trigger pad:

```text
bf6  ds2  nfs14  re9  tll  wrc  wrc7  wrc8  wrc9  wrc10  wwm  yysls
```

This policy gives vibration effects as soon as a Proton wrapper appears, before
the game executable is mapped, but permits false positives. Treat `wrc` and
similarly short path basenames with particular care. Disable Auto for an
affected game if such a name is used by an unrelated program.

## Reconnection and reassertion

A vibration bind is live controller state and is lost when a pad leaves the USB
bus. The daemon tracks each compatible pad independently by the MAC returned by
the shallow registry probe. A newly present or reconnected pad receives the
active bind even while another compatible pad remains present. The daemon marks
a pad bound only after every configured side it attempted acknowledges command
82; a side without configured vibration parameters is skipped, and a pad with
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
options for [Apex 5](../README.md#apex-5-virtual-dualsense) and
[Apex 6 / Apex 6 Pro](../README.md#apex-6-and-apex-6-pro-virtual-dualsense).

| Physical pad | Game and route | What was verified |
|---|---|---|
| Apex 5 | Deathloop, virtual DualSense | Native force-trigger playback. The USB/IP relay also played the game's grip audio. |
| Apex 5 | Death Stranding 2, Flydigi vibration bind | The pad used game rumble to drive its adaptive triggers through command 82. |
| Apex 6 Pro, firmware `9.0.6.8` | Deathloop, virtual USB DualSense | The operator felt grip audio. The game sent feedback, weapon and vibration trigger blocks. The Pro received right-trigger waveform packets, and every recorded physical R2 release reached the virtual pad. The operator reported occasional double shots. |
| Apex 6 Pro, firmware `9.0.6.8` | Death Stranding 2, virtual USB DualSense | The operator felt vibration. Both USB actuator channels carried audio. The relay wrote 945 left and 968 right grip frames with signal during the observation. The active HID grip-rumble count stayed at zero. |
| Apex 6 Pro, firmware `9.0.6.8` | Forza Horizon 6 (build `26910878`), Steam Input through the virtual USB DualSense | The operator felt grip rumble. The relay counted 354 nonzero HID rumble reports and wrote 3,145 left and 2,043 right grip frames with signal. Grip audio playback was disabled. USB audio transfers and trigger effect reports both stayed at zero. |

On December 1, 2026, a separate control test sent one one-second rumble pulse
to each side of the virtual Sony gamepad, left first. The operator felt vibration.
The relay counted two nonzero HID requests and 110 grip frames with signal per side.
The Forza run started with fresh counters.

The base Apex 6 rotary-grip path has automated coverage and still needs a
physical game test. [Deathloop trigger capture](findings-apex6.md#deathloop-trigger-waveform-capture) · [Reading the relay counters](findings-haptics.md#reconnection-behavior-and-status-counters)

## Integration status

| Integration | Supported behavior or evidence | Required setup or limitation |
|---|---|---|
| Vibration bind | Automated for 33 entries; compatible pads are tracked and rebound independently after reconnect. | May false-positive at confidence 0; affects every compatible attached pad. `--reassert` periodically refreshes live state that other software may overwrite. |
| Forza telemetry | 311-byte and 324-byte Data Out formats supported; four game entries use the same rule set. | Enable Data Out to `127.0.0.1:5300`. Other lengths require `--accept LEN:OFFSET`. |
| XGameMonitor | Dark Souls: Remastered is the validated configuration, using its downloaded config and Wine module base. | Requires `kernel.yama.ptrace_scope=0` or `CAP_SYS_PTRACE`; pointer chains are build-specific. |
| DSX listener | Accepts DSX-compatible local JSON commands. | Listener and external game mod are required; see [third-party mods](third-party-mods.md). |
| DualSense relay | Supports compatible games independently of the daemon catalog. See [game results by model](#dualsense-mode). | Start before the game and disable Steam Input for native DualSense support. |

### Monitor bring-up

Use probe mode before allowing a new memory config to drive the pad:

```bash
tools/fetch-configs --monitor-configs
tools/flydigi-monitor --probe configs/monitor/<name>.default.json \
    [--process NAME] [--device SELECTOR]
```

Confirm that the defined values change during gameplay, then remove `--probe`.
The parser accepts a UTF-8 BOM and trailing commas. Every pointer-chain hop is
read as eight bytes and the final result is truncated to `uint32`; the config's
declared type does not change that read size. Nonempty, nonzero `game_version`
entries are skipped. Game updates can invalidate offsets.

## Multi-controller behavior

- Vibration binds every adaptive-trigger pad independently.
- Monitor and telemetry data describe one player and drive one selected pad.
- DSX packets contain a controller-index field, but the listener ignores it and
  drives one selected pad.
- Each DualSense relay represents one physical pad. Haptic audio is also
  single-device per relay session.

Choosing an Apex 5 or Vader 5 Pro in the desktop picker sets the primary pad
for the daemon's next single-pad route. Choosing an Apex 6 changes only the
desktop selection. An explicit tool `--device` overrides the daemon preference.
