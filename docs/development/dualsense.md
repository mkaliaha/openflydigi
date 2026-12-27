# DualSense relay and haptic audio

## Relay selection

Start one relay per physical controller before opening the game. For
native DualSense effects, disable Steam Input for that game. If a pad
appears twice, see [per-pad masking](#per-pad-masking). If it appears
but gives no feedback, compare [the relay counters](#reconnection-behavior-and-status-counters).

The [desktop](../../gui/models/dsmode.py) and `flydigi-ds5` use USB/IP. Each pad gets a
virtual gamepad and a USB audio device. The desktop enables grip audio playback
by default and leaves audio metering off. The [CLI](#usbip-options) defaults both
options to off. See the [Apex 5 commands](../guides/gaming.md#apex-5-virtual-dualsense)
or [Apex 6 and Pro commands](../guides/gaming.md#apex-6-and-apex-6-pro-virtual-dualsense).

The relay plays the game's DualSense output. [xHaptics](xhaptics.md) can
generate feedback from game audio, rumble or Horizon telemetry. They share
an exclusive lock per Apex 6 controller. Both pages stay visible while the
pad is busy. Stop the active session before starting the other.

## Playback by model

| Feature | Apex 5 | Apex 6 (rotary grips) | Apex 6 Pro (linear grips) |
|---|---|---|---|
| Transport | USB/IP for input, effects and haptic audio. | USB/IP in XInput mode. | USB/IP in XInput mode. |
| Adaptive triggers | Independent native force-trigger commands. Flydigi's translation handles six playable wire IDs (`01`, `02`, `06`, `21`, `25`, `26`) and Off (`05`). The optional adjustable renderer handles eleven playable IDs. | Eleven playable wire IDs. Independent Mode 4 presets by default, shared Fusion waveform by choice. | Same trigger renderer and channel routing as Apex 6. |
| HID grip rumble | Sends motor levels through the Flydigi vendor interface. | Sends motor levels through evdev `FF_RUMBLE`. | Adds an 80 Hz tone on the left and a 160 Hz tone on the right. A full-strength request uses 45% peak waveform amplitude on either grip. |
| USB grip audio (`--motors`) | Converts the two actuator channels to low/high-band rotary motor levels. | Same conversion as Apex 5, delivered through evdev. | Filters and resamples each actuator channel separately for stereo grip playback. |
| Motion | Command 17 enables controller data and raw reports. Gyro and acceleration come from vendor report `0x04` with marker `0xef`. | Reads GPA6 `0xef` reports when the pad advertises an IMU. Reuses an existing raw stream or takeover, otherwise requests raw input only. | Same GPA6 route as Apex 6. Pitch, yaw and roll were verified on firmware `9.0.6.8`. |
| Virtual battery | Polls every 30 seconds with motion enabled, mapping physical levels 0–5 to 0–10. | Reports a fixed full charge. | Reports a fixed full charge. |
| Reconnect | Reapplies the last translated trigger command for each side. | Clears queued audio, trigger effects and rumble. Waits for new game output. | Same as Apex 6. |

**Vader 5 Pro is unsupported.** The [relay](../../flydigi/relay.py) refuses
this model. Its receiver can still be used for [configuration](../../PROGRESS.md#vader-5-boundaries).

All three Apex models map SELECT to touchpad click and SELECT+START to Create. They relay
physical sticks, buttons and trigger travel. Digital L2/R2 follow the
corresponding nonzero analog byte. Touch positions and gestures have no
physical source. The Apex 5's M1–M6 reach games through onboard remapping to
standard controls. [Apex 5 trigger translation](../../flydigi/relay.py) · [Apex 6 effect list and trigger modes](apex6.md#trigger-feedback)

The Apex 5 motion report stores gyro at offsets 18/20/22 and acceleration
at 24/26/28 with its report ID included. The Apex 6 and Pro decoder reads
six signed words starting at byte 17 of the unwrapped GPA6 report.
[Apex 6 motion input](apex6.md#motion-input)

### Apex 5 trigger scheduling

The [Apex 5 feedback worker](../../flydigi/runtime/legacy_feedback.py)
defaults to Space Station 4.2.3.1. This renderer checks both trigger blocks of each USB
output report, including blocks whose trigger flag is clear. It compares
the translated mode and all five parameters independently for each side.
An unsupported effect leaves that side's state unchanged.

Both renderers use command 81 in preview mode. Space Station schedules L2
immediately and each R2 change 100 ms after USB receipt, including Off. Time spent
in the controller socket counts toward that delay. For example,
Off followed by Weapon 0.2 ms later schedules two writes 0.2 ms apart.
The writer preserves order when deadlines coincide. USB transfer time
and host scheduling determine when writes actually complete. The delay
applies only to feedback. The input loop keeps forwarding both axes.

The [adjustable renderer](../../flydigi/runtime/adjustable_triggers.py)
uses the same queue and writer. Each trigger has an independent 0–100 ms
delay from USB receipt, including Off. Both default to zero. The renderer
passes enabled blocks from
`ds5.parse_output` to the [Apex 5 translator](../../flydigi/ds5_trigger_apex5.py).
For packed Weapon and companion Feedback, it waits up to 1 ms after Off
for a matching refresh. This check uses the original USB times and
overlaps the configured delay. With release after breakthrough enabled, the
writer checks travel when the program is due and on subsequent crossings.
It keeps the motor in Normal past the withdrawal point, remembers the
latest same-zone strength and rearms on return. [Gallop and Machine](../research/apex5-triggers.md#vibration-cutoff)
use the same travel checks to stop vibration beyond the requested end zone.
The queue preserves a changed zone pair even if the K5 preset is identical.
See [Weapon measurements and limitations](../research/apex5-triggers.md#held-weapon-updates).

Both renderers accept HID motor levels when the first flag byte equals
`01`, `02` or `03`. Space Station uses the left motor value cached on
`01` or `40` (hex) for trigger type `26`. With `--motors`, OpenFlydigi mixes the latest
HID levels with grip audio. The 60 Hz audio processing interval leaves
the trigger deadlines independent. Apex 6 and Pro use their own renderer.

## Live feedback

The [proxy](../../flydigi/runtime/usbip_relay.py) owns the virtual DualSense,
USB/IP stream, UUID lock and optional physical mask. A separate controller
process sends input and receives game output. The default launcher starts
both. You can also [start them separately](../guides/gaming.md#running-the-proxy-and-controller-separately).

The proxy accepts one connection at a time. On disconnect it releases held
inputs and continues serving USB with a neutral report. A client crash,
bad input packet or failed feedback worker leaves the virtual gamepad and
audio device available to the next client. Each client starts with fresh
game output. Stop the old client cleanly so it can reset physical effects.
An abrupt exit can leave the physical controller in its last mode.

### Connecting a new renderer

A new controller can be a standalone executable in any language. Connect to
the path printed by the proxy, normally
`/run/user/<uid>/flydigi-relays/<controller-uuid>.usb` without the `uid:`
prefix. The fallback directory is `~/.cache/flydigi-relays`. Use a local
`AF_UNIX` socket of type `SOCK_SEQPACKET`. Both ends check the user ID with
`SO_PEERCRED`. The [Python client](../../flydigi/runtime/relay_client.py)
also checks the proxy PID against the locked session record.

Each row below represents one packet. The letters are single ASCII bytes.
Receive with `recvmsg` and space for 15,369 bytes and four file descriptors.
The [wire format](../../flydigi/runtime/relay_protocol.py) needs no renderer
ID, registration, D-Bus service or application imports.

| Direction | Packet | Meaning |
|---|---|---|
| Proxy → client | `DS5/1` or `DS5/1 masked` | First packet. A second client receives `busy` and EOF. |
| Client → proxy | 64 bytes beginning with `01` hex | Raw [DualSense input report](../../flydigi/ds5.py) every 4 ms. The proxy supplies the sequence byte at offset 7 and preserves sensor clock deltas at offsets 28–31 across attachments. |
| Proxy → client | `H` followed by a little-endian uint64 and HID data | Monotonic nanoseconds at receipt, then one original USB output report including its report ID. |
| Proxy → client | `A` followed by a little-endian uint64 and PCM | Monotonic nanoseconds at receipt, then up to 40 ms of 48 kHz four-channel signed 16-bit little-endian audio. USB packet padding is removed. |
| Proxy → client | `M` with optional descriptors | Replace the masked handles on a physical disconnect or reconnect. |

Check the greeting before decoding reports. If the version differs, close
any received handles and the socket.

The proxy returns to neutral if it receives no input for 100 ms. Keep reading
the socket while rendering. The proxy may drop audio under backpressure.
Invalid input or failure to deliver HID or handle changes ends the output
stream. The proxy ignores further input and keeps the slot reserved while
the client cleans up. On EOF, stop physical output, close the handles and
then close the socket. Closing the socket or shutting down its write side
releases the slot. A stalled client must exit before a replacement can attach.
On shutdown the proxy allows up to three seconds for client cleanup before
releasing the mask.

The masked greeting and each `M` carry the complete current set of handles
via `SCM_RIGHTS`. An empty set means the physical pad is absent. Otherwise
the order is hidraw control, evdev input, a separate hidraw motion reader,
and optional writable evdev for rumble. All handles start in nonblocking
mode on each handoff. The [mask owner](../../flydigi/runtime/relay_nodes.py)
opens and verifies the selected pad as the logged-in user before hiding it.
Only the proxy holds the helper channel. Check the full identity on the
received handle before driving the pad. Close old copies at each change.
Masking prevents ordinary path opens. A local program running as the same
user can deliberately connect to an idle proxy and receive the handles.

The [integration test](../../tests/test_relay_runtime.py) uses a standalone
client with only standard library imports, kills it while it sends input,
then connects another client to the same virtual device.

### Reusing the Apex 5 input loop

The [shared runner](../../flydigi/runtime/controller_relay.py) handles startup,
worker shutdown, optional readback and status for both controller families.
An early input event leaves the 4 ms report deadline in place. After a
delay the runner sends the latest input once and skips missed reports.

Pass a renderer factory to [`legacy_relay.run`](../../flydigi/runtime/legacy_relay.py).
The factory receives the pad link, arguments and logger. Its writer supplies
an inbox, a worker, `connected(bool)` for link changes and `status()` for
diagnostics. An inbox can optionally receive `positions(left, right)` on
each complete evdev frame, including multiple frames in one read. See
[`space_station`](../../flydigi/runtime/legacy_feedback.py) and the
[adjustable inbox](../../flydigi/runtime/adjustable_triggers.py).

The inbox starts receiving game output before the pad opens. It handles
`on_output(data, received_at)` and `on_audio(pcm, received_at)`. The proxy
strips USB padding. Use the original monotonic time in seconds so socket
and writer delays share the same 40 ms audio budget.

Apex 5 uses separate hidraw queues for feedback and motion so draining
old command replies preserves motion samples and battery updates. During
cleanup the client rechecks the full UUID before resetting the pad.

### Bundled controller settings

The [desktop](../guides/gaming.md#changing-feedback-during-a-game) stages
grip audio and trigger mode until **Apply**. The host launcher checks the
selected UUID and controller PID, stops the desktop client, waits for its
cleanup and attaches a fresh process. Terminal and external clients manage
their own settings. The proxy keeps the same USB device and physical mask.

On Apex 5, `--adjustable-triggers` selects the adjustable renderer on the
controller client. The proxy stores no renderer selection or pending effects.
Only the adjustable renderer reads the [shared settings](../guides/gaming.md#fine-tune-apex-5-triggers)
at startup. **Apply** saves any edits before replacing the selected desktop
client. The new client waits for fresh game output. A physical reconnect
keeps the existing client and its tuning.

The [Apex 6 session](../../flydigi/ds5_apex6.py) selects its
[trigger renderer](../../flydigi/runtime/gpa6_triggers.py) at startup.
With `--no-motion`, independent triggers still need raw travel. Shared
Fusion uses XInput alone. Each session leaves pre-existing raw streams alone.

## USB/IP architecture and privilege boundary

The USB/IP relay serves the captured DualSense USB descriptors in userspace and
attaches them locally to `vhci-hcd`. `hid-playstation` binds the HID interface
and `snd-usb-audio` binds the sibling audio interfaces.

The desktop starts the **user relay** on the host. The relay checks its
arguments and resolves names or the default pad before requesting permission.
A saved full UUID already identifies the target. The relay verifies the
open controller again before using it. Polkit runs the [standalone helper](../../tools/privileged.py)
once, with host Python `-I -S -B`. Only the helper loads `vhci-hcd` if needed
and writes the attach request. It selects a free high-speed port, retrying
a contested port, and attaches one end of a new local Unix stream socketpair.
No network listener or USB/IP import service is involved.

The [user client](../../flydigi/host/privilege.py) passes one end of a private
Unix `SOCK_SEQPACKET` pair through standard input because
[pkexec](https://github.com/polkit-org/polkit/blob/master/src/programs/pkexec.c)
closes additional descriptors on exec. The helper checks the peer UID,
waits for the matching request and sends the port number and the other
stream endpoint with `SCM_RIGHTS`. The [vhci driver](https://github.com/torvalds/linux/blob/master/drivers/usb/usbip/vhci_sysfs.c)
holds its own socket reference. With masking off the helper closes both
copies and exits before the relay starts serving requests. With masking
on it retains only the control channel for that session.

Direct `sudo` launches use the same helper. A child waits for the request
while the original process sets the invoking user's groups, GID and UID,
then starts a fresh user interpreter before importing any application code.
An invalid command never requests a port. A root shell without an invoking
user cannot start a relay. The former debugging flag `--stay-root` is rejected.

Stopping the proxy closes the USB stream and releases the port. The
controller process owns input mapping, feedback and audio processing. The physical controller still needs udev access.

```bash
tools/apex5-setup install-rules
```

Both USB/IP routes need readable evdev input and a vendor interface for UUID
verification at startup. With masking off, Apex 5 input can continue if the
motor handle fails to open while the relay retries. On the base Apex 6 the relay
also needs a writable evdev gamepad with rumble support for grip output.
Trigger output can continue if rotary grip output is unavailable. The Pro
sends grip waveforms and trigger commands over its vendor interface.

Granting unattended permission to attach arbitrary USB devices would be a local
security risk because a process could emulate input devices such as a keyboard.
The game daemon therefore never enables DualSense mode automatically.

### Per-pad masking

For the launch sequence, Steam settings and commands for each model, see
[Masking the physical pad for games](../guides/gaming.md#masking-the-physical-pad-for-games).

The desktop switch **Hide this physical controller during emulation** remembers
its setting by UUID and defaults to off. The CLI accepts `--hide-physical`
with `--device`. The relay verifies the pad and opens its input and feedback
handles first. The relay passes an open evdev or hidraw descriptor to the same
helper that attached the virtual pad. The helper checks the character
device and physical Flydigi USB parent in sysfs and restricts new opens
of that device’s input, hidraw, hiddev and USB bus nodes. It keeps references to the
original inodes for restoration when the relay disconnects or exits, including
loss of the relay process. Reconnection verifies the selected UUID again.
The helper derives the paths from the kernel. UUID verification belongs to
the user relay. A lost helper stops the relay. Processes that opened the
device earlier can retain access.

The following hardware observations predate the isolated helper handoff.

A wired Apex 6 Pro on firmware `9.0.6.8` exposed 11
physical nodes. Fresh SDL2 and SDL3 clients listed only the virtual DualSense
during masking. Inside Steam’s Flatpak, the virtual gamepad and hidraw node
were readable and the corresponding physical nodes were inaccessible. The
relay read back virtual input, accepted one HID rumble request and wrote 26
active frames per grip. After stopping it, the physical gamepad appeared again
and all 11 original modes and POSIX access ACLs matched the baseline.

With an Apex 5 receiver attached alongside the Pro, hiding the Pro left the
Apex 5 accessible. With both hidden, SDL2 listed two virtual DualSense pads.
Each virtual pad received a one-second full-strength HID rumble request
in turn. The operator felt the Pro first and the Apex 5 second, and reported
stronger rumble on the Apex 5. The Apex 5 passes the requested levels to its
rotary motors. The Pro test used 35% peak amplitude. The [relay](../../flydigi/ds5_apex6.py)
uses 45%, so that comparison does not measure the present setting.
Stopping the Pro relay restored its 11 nodes while the Apex 5's nine nodes
stayed masked. After both stopped, the permission modes,
POSIX access ACLs and SDL2 device list matched the two-pad baseline.

## Game configuration

A game that opens the audio device at launch may need a restart
after the virtual controller is attached. Each virtual DualSense has Sony's ID
`054c:0ce6`. With per-pad masking off, SDL games can filter physical controllers
by their USB IDs. [SDL launch options by model](../guides/gaming.md#sdl-launch-options-when-masking-is-off)

On Apex 5, check the controller-data route if motion works but sticks and
buttons are silent. With motion enabled, the relay requests
`controller_data=1` and `raw=1`. With `--no-motion` it skips that write,
so a prior configuration that disabled controller data can leave evdev silent.
On Apex 6 and Pro, check that XInput mode exposes the gamepad axes. The relay
leaves the controller-data route alone when enabling raw motion.

`--verify` reads the relay's own virtual `054c:0ce6` evdev node and counts
reads that complete at least one input frame. A read can contain multiple
events and frames. Use the counter to check whether input reaches the OS.
It cannot measure individual event rates or packet loss. Readback starts
after 1.5 seconds while normal input and feedback run. An inaccessible or
lost readback node disables verification for the rest of the session.

## USB/IP options

| Option | Default | Meaning |
|---|---:|---|
| `--device SELECTOR` | Apex 5 route defaults to the first supported legacy pad. Required on both Apex 6 models. | Select by full UUID, UID prefix, hidraw path, MAC or Apex 5 nickname. Each session pins the resolved UUID. |
| `--proxy-only` | off | Serve USB/IP and the optional mask. Pass controller settings to `--attach` instead. |
| `--attach` | off | Connect a controller to an existing proxy by full UUID. |
| `--hide-physical` | off | Mask the selected physical controller while serving the virtual DualSense. Requires `--device`. |
| `--experimental-apex6` | off | Select the USB/IP route for an Apex 6 or Apex 6 Pro. |
| `--adjustable-triggers` | off | Apex 5 only. Use OpenFlydigi adjustable triggers (experimental). |
| `--fusion-triggers` | off | With `--experimental-apex6`, start with both effects mixed into a shared waveform. The default uses independent presets. |
| `--dump` | off | Apex 5 only. Decode output effects without driving the physical pad. The relay still reads physical input and verifies identity. |
| `--quiet` | off | Suppress per-effect output on the Apex 5 route. Both Apex 6 models already log periodic totals. |
| `--no-motion` | off | Disable gyro and accelerometer forwarding. Apex 6 Mode 4 still reads raw trigger travel. Shared Fusion uses XInput alone for travel. |
| `--gyro-scale` | `1.0` | Scale relayed gyro values. |
| `--accel-scale` | Apex 5 approximately `2.441`, Apex 6 and Pro approximately `2.0` | Override the raw accelerometer multiplier. Both Apex 6 models derive each axis's default from the virtual USB calibration. |
| `--haptics` | off | Report per-channel haptic-audio energy. |
| `--motors` | off | Enable USB haptic-audio playback through the grips as described in the model table. HID rumble and triggers work independently. |
| `--gain` | `1.5` | Audio playback gain for all three models. Both Apex 6 models accept 0 through 4. |
| `--crossover` | `250` Hz | Low/high band split for Apex 5 and base Apex 6 rotary grips. |
| `--gate` | `0.015` | Rotary grips only. Ignore signal below this level. |
| `--curve` | `0.7` | Rotary grips only. Output shaping exponent. |
| `--verify` | off | Count virtual input reads that complete a frame. |

## Haptic audio conversion

The relay decodes four USB playback channels.

| Channel | Function |
|---:|---|
| 0 | Headphone jack |
| 1 | Controller speaker |
| 2 | Left haptic actuator |
| 3 | Right haptic actuator |

At each 60 Hz motor update, the Apex 5 and base Apex 6 use the newest raw
48 kHz USB audio buffer. The shared converter averages groups of eight samples
per haptic channel, then sums the channels and measures low- and high-band
energy at 6 kHz. The USB relay defaults to a 250 Hz crossover. It gates and
rescales each band's level, applies gain and shaping, and combines it with HID
rumble by taking the stronger value for each motor. Low frequencies drive the
left motor and high frequencies drive the right. Apex 5 sends continuous motor
updates without waiting for a command ACK. Base Apex 6 sends an evdev
`FF_RUMBLE` effect that expires after 150 ms. The writer refreshes held
levels halfway through the effect. When reusing a masked handle, a new
client clears any previous effects owned by that handle.

The Pro preserves left/right separation. Its 350 Hz low-pass filter feeds
a 1 kHz stereo waveform stream. Each 8 ms packet has an independent sample
column for each grip. The relay mixes any HID rumble tones into those samples.

Use `tools/ds5-channel-probe` to send a tone with an explicit
`front-left,front-right,rear-left,rear-right` channel map. Use
`tools/haptics-inspect` to measure a real sink's monitor. When a sink name does
not contain the case-sensitive word `DualSense`, pass it explicitly with
`--sink`.

### Standalone bridge

[flydigi-haptics](../../tools/flydigi-haptics) captures the monitor of a
four-channel audio sink. It looks for a USB DualSense by default. Use
`--sink` to select a source explicitly. The standalone defaults are
`--gain 3.0` and `--crossover 150` Hz. Other options include `--gate`,
`--curve`, `--dump`, `--watch` and `--quiet`.

The bridge drives the first available Apex 5 in node order, skipping
incompatible controllers. With no available Apex 5 it reports audio levels
only. Use `--dump` to skip controller discovery entirely.

Use `tools/ds5-channel-probe` to test actuator channels 2 and 3.
`tools/haptics-simulate` targets the literal sink `dualsense_haptics`
and puts its scripted tones on channels 0 and 1, so that sequence cannot
verify the bridge's motor path.

Several older hardware probes open the first pad without a
`--device` selector. Some check a model or capability only after the first node
has been selected, and others use the project's broad supported-model gate.
Because stick, trigger, and gyro probes can change live controller state or the
active profile, leave only the intended pad attached unless the selected probe
explicitly accepts `--device`.

## Reconnection behavior and status counters

Across all three models the virtual pad stays attached while the physical pad
is away. The relay releases held inputs and looks for the same UUID. The
[model table](#playback-by-model) gives trigger behavior on return.

On Apex 5 the worker expires audio after 40 ms. The queue holds 128
commands plus one per millisecond of the shorter trigger delay. This
covers one change per side per millisecond throughout both delays.
On overload it retains the last release and final valid
state per side and the latest grip level. Disconnect discards queued
transitions. The verified replacement handle receives only the final
trigger state. A fatal feedback worker failure ends only the controller client.

The [synthetic relay benchmark](../../tests/bench_relay.py) exercises 240
input reports and 960 audio blocks per trial. Compare normal input gaps
with a burst of 4,096 alternating trigger changes on the same host.
See [test instructions](testing.md#architecture-checks).

The relay writes a per-run log to
`$XDG_STATE_HOME/openflydigi/ds5-relay-<uuid>.log` when the desktop starts it.
The default state directory is `~/.local/state`. Terminal launches write to
stdout. Every ten seconds the bundled client publishes the counters below
in its locked `.client` record. The [desktop](../../gui/models/dsmode.py)
only shows counters for the attached PID, including clients started in a
terminal. The log remains available for diagnostics.

| Counter | Meaning |
|---|---|
| `reports` | Input reports sent by the controller client to the proxy. |
| `evdev` | Physical evdev reads containing input. |
| `motion` | Motion updates accepted by the relay. |
| `out` | Host HID output reports received by this client. |
| `iso_urbs` | USB audio blocks received by this client, including digital silence. |
| `loopback` | Virtual input reads that complete a frame with `--verify`. |
| `pad` | `1` while physical input is connected, otherwise `0`. |
| `drops` | Physical-pad disconnections detected. |

To identify a feedback path, compare changes during the effect. Host traffic
counts alone cannot identify the application or the vibration source.

- On all three models, add `--haptics` at launch to log RMS and activity for
  channels 2 and 3. Nonzero RMS shows that the corresponding actuator channel
  carried signal during that window. Peak is the maximum since launch.
- On Apex 5, `--motors` logs the rotary levels calculated from USB audio as
  `motors`.
- On both Apex 6 models, `rumble_active_reports` counts host reports
  requesting nonzero HID grip rumble. `trigger_reports` counts flagged trigger
  blocks. `trigger_active_reports` counts recognized playable blocks, including
  repeats. Neither counts physical motor activations.
- In independent mode, `mode4_requested` tracks the last preset written for
  each side. The relay skips ACK waits and retries for these writes, so this
  status cannot confirm delivery or motor activation. `raw_travel=True`
  means fresh unmapped travel is available.
- In shared Fusion, `nonneutral_trigger_frames` counts writes by selector.
  Both held triggers can feel one signal even when the selector names one side.
- On the Pro, the writer logs `nonneutral_grip_frames` for each grip
  after mixing audio and HID rumble.
  To attribute those writes to audio, check for actuator-channel signal while
  HID grip rumble is inactive. The [game tests](game-detection.md#dualsense-mode)
  also record what the operator felt.

Hiding the desktop window in the tray keeps active relays running. Closing
without a tray or choosing **Stop everything and quit** stops game detection
and all listed relays. The DualSense switch stops just the selected relay.

## Multi-controller limitations

- HID input, compatibility rumble, and adaptive-trigger output are per virtual
  device.
- A game may choose only one of several DualSense audio sinks; the relay cannot
  force a title to distribute haptic audio across controllers.
- Each physical UUID supplies a stable local Bluetooth address in pairing reports
  0x09 and 0x0B. A two-device Linux USB/IP check with
  neutral inputs produced separate evdev gamepads and ALSA cards. Detaching one
  left the other gamepad and its USB parent present.
- The standalone audio bridge has no pad selector, as described above.

## Descriptor maintenance and tests

The USB/IP virtual device serves captured DualSense descriptors and feature reports
from `flydigi/ds5_usb.py`. Implemented feature reports are `0x05`, `0x09`,
`0x0B`, and `0x20`; the captured data contains no `0x0C` report.

Refresh the blobs from a real USB DualSense with `tools/gen_ds5_usb.py` and use
`tools/ds5-dump-features` for a read-only comparison. Bluetooth/pairing
addresses are expected to differ because committed data uses a placeholder.

Run the model, translation and feedback tests without root, a pad or a vhci port.

```bash
python3 tests/test_dsmode.py
python3 tests/test_host_helper.py
python3 tests/test_relay_runtime.py
python3 tests/test_privilege.py
python3 tests/test_pad_mask.py
python3 tests/test_relay.py
python3 tests/test_ds5_apex6.py
python3 tests/test_ds5_rotary.py
```

Project-wide validation and hardware-dependent open work are tracked in
[PROGRESS.md](../../PROGRESS.md).
