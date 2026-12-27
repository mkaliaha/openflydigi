# Architecture

The CLI and desktop use the same backend for controller operations.
For a profile change, start with the [controller family](controller-families.md),
then follow the request from selection through readback. For live output,
start with [session ownership](#live-sessions).

## Repository layout

| Code | Responsibility |
|---|---|
| [tools](../../tools/) and [flydigi/cli](../../flydigi/cli/) | Launchers, argument validation, consent and output |
| [gui](../../gui/README.md) | Qt models, QML pages, pending UI state and worker jobs |
| [domain](../../flydigi/domain/) and [codecs](../../flydigi/codecs/) | Device capabilities, firmware rules, wire formats and edit state |
| [application](../../flydigi/application/) | Operations shared by both front ends, including edit plans and restore reviews |
| [drivers](../../flydigi/drivers/) | Hardware claims, identity checks, packet sequences and recovery |
| [storage](../../flydigi/storage/) | Local profiles, backups, preferences and file publication |
| [runtime](../../flydigi/runtime/) | Connection lifetimes, desktop jobs, game detection, playback and relays |
| [xhaptics](../../xhaptics/) | Go audio renderer, mixer and motor routing |
| [host](../../flydigi/host/) and [packaging](../../packaging/) | Installation, service management, host checks and package layout |

The [dependency tests](../../tests/test_architecture.py) check imports,
including deferred imports. Domain and codec modules stay independent
of I/O. Application code can use those modules without importing a driver.
Drivers receive the data they need from callers. Only the
[bus](../../flydigi/drivers/bus.py) imports the mock transport in production
code. Keep Qt and command parsing out of the shared backend.

## Selection and settings

1. The [registry](../../flydigi/registry.py) discovers devices.
   [Inventory](../../flydigi/runtime/inventory.py) builds the display rows.
   A busy pad can have a name and a Stop control even when it cannot be opened.
2. Freeze the [observation](../../flydigi/drivers/access.py) and check
   [support for the requested operation](../../flydigi/domain/devices.py).
   Resolve a unique target with a full identity. Two rows with the same
   UUID make that choice ambiguous.
3. Check the original identity, model and required capabilities on the
   claimed handle. Keep the claim through readback and any recovery.
   A reconnect must verify the same controller even if the device path changed.
4. Honor cancellation before dispatch. Once a mutation has started, finish
   verification or rollback on the original device even if the user switches
   controllers. Never repeat an uncertain mutation automatically.

The CLI and desktop submit [settings](../../flydigi/application/settings.py)
in protocol units. The [driver](../../flydigi/drivers/settings.py) reads
back individual settings on legacy controllers. The [GPA6 desktop](gpa6-session.md)
checks global settings separately from the active profile. It verifies
routine edits and profile switches with controller checksums and creates
a recovery file before a restore or factory reset.

## Command adapters and legacy profiles

Each public command exposes `main(argv, context)`. Register its script,
installed name and runtime dependencies in the [command inventory](../../flydigi/host/commands.py).
Each parser leaf declares its handler and [effect](../../flydigi/cli/common.py).
Resolve effects before opening hardware. For example, an Apex query with
`--save` can persist data even when the edit is empty.

[Legacy operations](../../flydigi/application/legacy_profiles.py) distinguish
passive status, a read that selects a bank and browsing that restores the
previous bank. [LegacyPad](../../flydigi/drivers/legacy_family.py) owns Apply,
Save and reset under a [verified claim](../../flydigi/drivers/legacy_sessions.py).
The [codec](../../flydigi/codecs/legacy/) determines where macros live.
Packed backups include any separate macro transfer. The caller supplies
the separately licensed factory data for reset.

Switch copy normalizes the source one packet at a time. After a lost reply,
cleanup requires the original controller and bank, with either the previous
bytes or the expected result of that step. Verify the source separately
from acknowledgement of command 171. Recovery never saves a normalized
source to flash.

## GPA6 profiles

Both GPA6 tools bind a driver to the same [command parser](../../flydigi/cli/gpa6/parser.py)
and [invocation](../../flydigi/cli/gpa6/session.py). Single commands use the
desktop [mapping checks](../../flydigi/application/gpa6_draft.py) against the
reviewed profile. The [shared CLI commands](../../flydigi/cli/gpa6/profiles.py) and the
[desktop editors](gpa6-desktop.md) use [Gpa6Pad](../../flydigi/drivers/gpa6_pad.py).
The [transaction guide](gpa6-session.md) covers the four RAM blocks, the
changes each editor can submit and how readback resolves a draft.

| Task | Where the decision lives |
|---|---|
| Capture a slot | The [reader](../../flydigi/drivers/gpa6_capture.py) verifies the UUID and block fingerprints. [Snapshots](../../flydigi/domain/gpa6_profile.py) preserve original bytes separately from the mutable [configuration](../../flydigi/codecs/gpa6/profiles.py). |
| Decode or edit XMUL | [Layout](../../flydigi/codecs/gpa6/layout.py) records byte ranges. [Edits](../../flydigi/codecs/gpa6/edits.py) preserve reserved bytes with their actions when records move. [Migration](../../flydigi/codecs/gpa6/migration.py) converts layouts. |
| Add a mapping or build | The [target catalog](../../flydigi/codecs/gpa6/targets.py) defines fields and model restrictions. [Build rules](../../flydigi/codecs/gpa6/rules.py) and [inspection](../../flydigi/codecs/gpa6/inspection.py) distinguish loader acceptance from predicted playback. |
| Plan a change | The [profile planner](../../flydigi/application/gpa6_profiles.py) checks edits and full backups against the active slot. For portable profiles it checks Apex edition and format compatibility or [projects Vader trigger records](../../flydigi/domain/vader5_profile.py) onto the destination. The [block planner](../../flydigi/domain/gpa6_plan.py) orders reversible changes. |
| Write or recover | The [editor](../../flydigi/drivers/gpa6_editor.py) uses the qualified connection and verifies the active slot. The [journal](../../flydigi/drivers/journal.py) only rolls back multi-step changes from exact intermediate bytes. A7 is outside the journal. |

## Files, screens and CD2

- The [paths module](../../flydigi/storage/paths.py) resolves XDG directories and
  migrates settings and logs on first use. Importing the backend or looking
  up systemd and desktop installation paths leaves user files untouched.
- The [file layer](../../flydigi/storage/files.py) handles bounded regular files
  and portable JSON. The [package layer](../../flydigi/storage/packages.py)
  adds fingerprints and prevents overwrites. The [catalog](../../flydigi/storage/catalog.py)
  selects the decoder, scope and recovery location. A [restore review](../../flydigi/application/restore.py)
  binds the source, destination, conversion and warnings. [Legacy imports](../../flydigi/application/legacy_import.py)
  also check the destination macro layout.
- [Screen preparation](../../flydigi/application/screens.py) freezes all
  [frames](../../flydigi/codecs/panel.py) before entering upgrade mode.
  The [uploader](../../flydigi/drivers/screens.py) follows the wired HID
  to a bootloader at the same USB path. An explicit recovery port is a
  separate request. Never replay a partial upload. See [screen recovery](../guides/screen.md).
- [CD2](../../flydigi/domain/cd2.py) defines switches and effects.
  [Picture sampling](../../flydigi/codecs/dock_picture.py) and [frame generation](../../flydigi/codecs/cd2.py)
  run without a dock. [Dock operations](../../flydigi/application/dock.py)
  can verify a lighting header without proving every animation frame arrived.

## Desktop development

[App](../../gui/app.py) assembles the views and [coordinators](../../gui/coordinators/).
The [job queue](../../gui/jobs/) schedules work away from the GUI thread.
[Controller bindings](../../flydigi/runtime/controller.py) and [GPA6 sessions](../../flydigi/runtime/gpa6_sessions.py)
determine which operations are available on a connection.

[EditSession](../../flydigi/domain/sessions.py) tracks verified data, local
revisions, pending operations and recovery. The mapping is one domain
because conversion can move its variable-length sections. [DockSession](../../flydigi/domain/dock.py)
tracks switches and lighting separately. A [library operation](../../flydigi/runtime/library.py)
carries its original request through completion. Match the connection
generation and operation before updating the view. See [desktop behavior](desktop.md)
and [Qt setup and testing](../../gui/README.md).

## Host helper API

The session bus name is `org.openflydigi.HostHelper` at
`/org/openflydigi/HostHelper`. `GetInfo` on the interface of the same name
returns the API version and update instructions. Version 1 uses
`org.openflydigi.HostHelper1` for `GetGameDetection`, `SetGameDetection`,
`ListRelays` and `StopRelay`. The second `GetGameDetection` result reports
the old OpenFlydigi registration in `default.target.wants`. The v1
`SetStartAtLogin` method can still remove that link. Other targets and
aliases stay in place.

The desktop and CLI manage GUI startup through the per-user XDG Autostart
entry. Menu and login entries share launcher generation and validation.
On each fresh launch, a Setup worker passes the detection preference to
the [host backend](../../flydigi/host/install.py). Detection and migration
of the old login registration can each succeed if the other fails.
The desktop, tray and CLI use the same per-controller USB/IP sessions.

`ListRelays` exposes the same [public fields](../../flydigi/ds5_session.py)
as the [local fallback](../../flydigi/host_client.py). The desktop can
[restart its controller client](dualsense.md#bundled-controller-settings)
while the USB proxy and mask stay active. The host checks the client's PID
against the selected UUID before stopping it.

Each [USB attachment](dualsense.md#usbip-architecture-and-privilege-boundary)
and each explicit device-rule action goes through a separate
[host client](../../flydigi/host/privilege.py) and a private
[standard-library script](../../tools/privileged.py). Keep application
imports, USB request handling and game state in the user processes.

## Shared preferences

[Prefs](../../flydigi/prefs.py) batches changes. The [store](../../flydigi/storage/preferences.py)
locks a stable sidecar, reads the current document, merges pending edits
and publishes the complete file atomically. A failed publication discards
the batch. The caller gets the IDs changed by all writers, or a request to
refresh every row after recovering from an invalid document.

## Live sessions

- **Auto.** [Process matching](../../flydigi/runtime/processes.py) supplies
  observations. The [Apex 5 engine](../../flydigi/runtime/auto.py) tracks
  attempted outputs, including partial bindings. Its [adapter](../../flydigi/runtime/auto_output.py)
  verifies the controller again before cleanup. [Apex 6 playback](../../flydigi/runtime/auto_playback.py)
  tracks each UUID independently. Register engines in the [engine inventory](../../flydigi/runtime/engines.py).
  The [supervisor](../../flydigi/runtime/supervisor.py) owns one process group per engine.
- **DualSense and xHaptics.** [Session discovery](../../flydigi/ds5_session.py)
  matches an active owner to its full controller identity. While either
  session holds an Apex 6, the desktop keeps both pages available. The
  owner can stop its session. Starting competing output or writing a profile
  requires a fresh live observation after release. See [session tests](../../tests/test_apex6_xhaptics_gui.py).
- **Relay transport.** The [USB/IP relay](../../flydigi/runtime/usbip_relay.py)
  holds the session lock, virtual device and mask. Any controller process
  can use the [local socket protocol](dualsense.md#connecting-a-new-renderer).
  The [bundled client](../../flydigi/runtime/relay_client.py) owns physical
  input and rendering. Its workers can exit independently of the USB device.
- **Renderer.** [Versioned events](../../flydigi/codecs/renderer.py) travel
  separately from binary audio. The [control reader](../../flydigi/runtime/playback.py)
  handles diagnostics and exits. Keep JSON and log writes off the packet
  path. Fusion has an 8 ms schedule. Horizon acknowledges each complete record.
  See [xHaptics](xhaptics.md) for reproduction steps.

## Installation

[Environment](../../flydigi/host/environment.py) resolves package paths,
XDG directories and host bridges. [Templates](../../flydigi/host/templates.py)
render units, activation files and menu entries. [Probes](../../flydigi/host/probes.py)
collect the facts used by [readiness checks](../../flydigi/host/readiness.py).

[Installation](../../flydigi/host/install.py) manages files and registrations.
The [service adapter](../../flydigi/host/services.py) communicates with the user
service manager. For source installs, [runtime generations](../../flydigi/host/runtime.py)
keep the previous working version until activation succeeds. See
[distribution](distribution.md) for package and AppImage behavior.
